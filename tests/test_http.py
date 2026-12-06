"""Gemeinsame HTTP-Schicht: Datei-Cache, Notreserve, Drosselung je Host, keine Keys in Fehlern."""

import logging
import threading
import time

import pytest

from stadtgeschichte import http
from stadtgeschichte.http import FILE, NETWORK, STALE, CachedClient, FileCache, SourceError, cache_key, safe_url
from stadtgeschichte.wikidata import QLEVER, WDQS, Config, WikidataClient, WikidataError

OK = {"results": {"bindings": [{"x": {"type": "literal", "value": "1"}}]}}


class Response:
    def __init__(self, status=200, data=None, text="", headers=None):
        self.status_code, self._data, self.text, self.headers = status, data, text, headers or {}
        self.content = text.encode() or b"{}"

    def json(self):
        if self._data is None:
            raise ValueError
        return self._data


class Session:
    """Antworten je URL der Reihe nach; optional jede Anfrage eine Weile festhalten."""

    def __init__(self, script=None, hold=0.0):
        self.script = {k: list(v) for k, v in (script or {}).items()}
        self.headers, self.calls, self.hold = {}, [], hold
        self.active = self.peak = 0
        self._lock = threading.Lock()

    def request(self, method, url, timeout=None, **kw):
        with self._lock:
            self.calls.append((method, url, kw))
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            if self.hold:
                time.sleep(self.hold)
            nxt = self.script[url].pop(0) if url in self.script else Response(data={"ok": True})
            if isinstance(nxt, Exception):
                raise nxt
            return nxt
        finally:
            with self._lock:
                self.active -= 1


# --------------------------------------------------------------------------------------
# Datei-Cache
# --------------------------------------------------------------------------------------


def test_file_cache_survives_a_new_instance(tmp_path):
    path = tmp_path / "c.sqlite"
    FileCache(path).set("k", {"a": [1, "ü"]}, ttl=60)
    value, age = FileCache(path).get("k")
    assert value == {"a": [1, "ü"]} and 0 <= age < 5


def test_expired_entries_only_as_stale(tmp_path, monkeypatch):
    cache = FileCache(tmp_path / "c.sqlite", stale_grace=100)
    cache.set("k", 1, ttl=10)
    now = time.time()
    monkeypatch.setattr(http.time, "time", lambda: now + 50)
    assert cache.get("k") is None and cache.get("k", allow_stale=True)[0] == 1
    monkeypatch.setattr(http.time, "time", lambda: now + 200)
    assert cache.get("k", allow_stale=True) is None


def test_purge_keeps_size_limit(tmp_path):
    cache = FileCache(tmp_path / "c.sqlite", max_bytes=2000)
    for i in range(20):
        cache.set(f"k{i}", "x" * 1000 + str(i), ttl=60)  # komprimiert klein, aber nicht null
    cache.purge()
    count, size = cache.stats()
    assert size <= 2000 and cache.get("k19") is not None


def test_unusable_cache_path_degrades_to_no_cache(tmp_path, caplog):
    blocker = tmp_path / "datei"
    blocker.write_text("kein Verzeichnis")
    with caplog.at_level(logging.WARNING):
        cache = FileCache(blocker / "c.sqlite")
    assert not cache.enabled and cache.get("k") is None
    cache.set("k", 1, 60)  # kein Fehler


def test_default_path_from_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("STADTGESCHICHTE_CACHE", str(tmp_path / "x.sqlite"))
    assert http.default_cache_path() == tmp_path / "x.sqlite"


# --------------------------------------------------------------------------------------
# CachedClient
# --------------------------------------------------------------------------------------


def client(script=None, cache=None, **kw):
    session = Session(script, **kw)
    return CachedClient("Test/1 (test@example.org)", cache=cache, session=session, sleep=lambda s: None), session


def test_get_json_uses_file_cache(tmp_path):
    url = "https://api.example.org/w/api.php"
    c, session = client({url: [Response(data={"n": 1})]}, cache=FileCache(tmp_path / "c.sqlite"))
    first = c.get_json(url, params={"q": "a"}, ttl=60, source="test")
    second = c.get_json(url, params={"q": "a"}, ttl=60, source="test")
    assert (first.cache, second.cache) == (NETWORK, FILE) and second.data == {"n": 1}
    assert len(session.calls) == 1
    assert [e.cache for e in c.events] == [NETWORK, FILE]


def test_errors_are_not_cached_but_stale_entries_help(tmp_path, monkeypatch):
    url = "https://api.example.org/x"
    cache = FileCache(tmp_path / "c.sqlite")
    c, session = client({url: [Response(data={"n": 1}), Response(500, text="kaputt"), Response(500, text="kaputt")]},
                        cache=cache)
    c.get_json(url, ttl=10)
    now = time.time()
    monkeypatch.setattr(http.time, "time", lambda: now + 20)  # abgelaufen
    old = c.get_json(url, ttl=10)
    assert old.cache == STALE and old.data == {"n": 1}
    cache.clear()
    with pytest.raises(SourceError, match="HTTP 500"):
        c.get_json(url, ttl=10)


def test_secrets_never_appear_in_errors_or_logs(caplog):
    key = "geheimer-key-123"
    url = "https://api.europeana.eu/record/v2/search.json"
    c, _ = client({url: [Response(401, text=f'{{"apikey":"{key}","error":"invalid"}}')]})
    c.register_secret(key)
    with caplog.at_level(logging.INFO), pytest.raises(SourceError) as err:
        c.get_json(url, params={"wskey": key, "query": "x"})
    assert key not in str(err.value) and "***" in str(err.value)
    assert key not in caplog.text and "wskey" not in caplog.text
    assert all(key not in e.target for e in c.events)


def test_safe_url_drops_query():
    assert safe_url("https://h.org/p/a?wskey=geheim&q=1") == "h.org/p/a"


def test_concurrency_is_limited_per_host():
    c, session = client(hold=0.05)
    c._limits["slow.example.org"] = 2
    threads = [threading.Thread(target=c.request_json, args=("GET", "https://slow.example.org/a"))
               for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(session.calls) == 6 and session.peak == 2


def test_long_retry_after_blocks_host():
    url = "https://busy.example.org/a"
    c, session = client({url: [Response(429, headers={"Retry-After": "120"})]})
    with pytest.raises(http.Blocked):
        c.request_json("GET", url)
    assert 100 < c.blocked_for(url) <= 120
    with pytest.raises(http.Blocked):
        c.request_json("GET", url + "?b")  # gleicher Host: gar nicht erst fragen
    assert len(session.calls) == 1


def test_cache_key_is_stable_and_hashed():
    assert cache_key("GET", "u", {"b": 1, "a": 2}) == cache_key("GET", "u", {"a": 2, "b": 1})
    assert "geheim" not in cache_key("GET", "u", {"wskey": "geheim"})


# --------------------------------------------------------------------------------------
# SPARQL über den Datei-Cache
# --------------------------------------------------------------------------------------


def wd(script, cache, **cfg):
    session = Session(script)
    return WikidataClient(Config(contact="test@example.org", **cfg), session=session, sleep=lambda s: None,
                          cache=cache), session


def test_sparql_cache_is_independent_of_the_endpoint(tmp_path):
    cache = FileCache(tmp_path / "c.sqlite")
    c, _ = wd({WDQS: [Response(data=OK)]}, cache)
    assert c.sparql("ASK {}").cache == NETWORK
    # Neuer Prozess, WDQS gesperrt: die gespeicherte WDQS-Antwort gilt trotzdem
    c2, session2 = wd({WDQS: [Response(429, headers={"Retry-After": "999"})]}, FileCache(tmp_path / "c.sqlite"))
    res = c2.sparql("ASK {}")
    assert res.cache == FILE and res.endpoint == WDQS and len(res.rows) == 1 and session2.calls == []


def test_sparql_uses_stale_answer_if_all_endpoints_fail(tmp_path, monkeypatch):
    cache = FileCache(tmp_path / "c.sqlite")
    c, _ = wd({WDQS: [Response(data=OK), Response(500, text="x")], QLEVER: [Response(500, text="y")]}, cache)
    c.sparql("ASK {}", ttl=10)
    now = time.time()
    monkeypatch.setattr(http.time, "time", lambda: now + 20)
    res = c.sparql("ASK {}", ttl=10)
    assert res.cache == STALE and len(res.rows) == 1


def test_sparql_without_cache_still_raises(tmp_path):
    c, _ = wd({WDQS: [Response(500, text="x")]}, None, sparql_endpoints=(WDQS,))
    with pytest.raises(WikidataError, match="HTTP 500"):
        c.sparql("ASK {}")
