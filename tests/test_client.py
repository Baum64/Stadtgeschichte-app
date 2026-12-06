"""HTTP-Verhalten ohne Netz: User-Agent, Retry-After, ein Retry, Ausweichen auf den Spiegel."""

import re

import pytest
import requests

from stadtgeschichte import __version__
from stadtgeschichte.wikidata import QLEVER, WDQS, Config, WikidataClient, WikidataError, load_query

OK = {"head": {"vars": []}, "results": {"bindings": [{"x": {"type": "literal", "value": "1"}}]}}


class FakeResponse:
    def __init__(self, status=200, json_data=None, headers=None, text=""):
        self.status_code = status
        self._json = json_data
        self.headers = headers or {}
        self.text = text

    def json(self):
        if self._json is None:
            raise ValueError("kein JSON")
        return self._json


class FakeSession:
    """Gibt vorbereitete Antworten je URL der Reihe nach zurück und protokolliert Aufrufe."""

    def __init__(self, script: dict[str, list]):
        self.script = {k: list(v) for k, v in script.items()}
        self.headers = {}
        self.calls = []

    def request(self, method, url, timeout=None, **kw):
        self.calls.append((method, url, timeout))
        nxt = self.script[url].pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def client(script, **cfg):
    sleeps = []
    c = WikidataClient(Config(contact="https://example.org/kontakt", **cfg), FakeSession(script), sleep=sleeps.append)
    return c, sleeps


def test_user_agent_follows_wikimedia_policy():
    c, _ = client({})
    ua = c.session.headers["User-Agent"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)
    assert ua.startswith(f"StadtgeschichteApp/{__version__} (https://example.org/kontakt) python-requests/")


def test_placeholder_contact_is_logged(caplog):
    from stadtgeschichte.wikidata import PLACEHOLDER_CONTACT

    with caplog.at_level("WARNING", logger="stadtgeschichte.wikidata"):
        WikidataClient(Config(contact=PLACEHOLDER_CONTACT), FakeSession({}))
    assert "contact" in caplog.text
    caplog.clear()
    with caplog.at_level("WARNING", logger="stadtgeschichte.wikidata"):
        client({})  # echte Kontaktangabe: keine Warnung
        WikidataClient(Config(), FakeSession({}))  # Standard: GitHub-Repo
    assert not caplog.text
    assert "github.com/Baum64/Stadtgeschichte-app" in Config().user_agent


def test_timeout_is_60_seconds():
    c, _ = client({WDQS: [FakeResponse(json_data=OK)]})
    c.sparql("ASK {}")
    assert c.session.calls[0][2] == 60


def test_short_retry_after_is_respected_with_one_retry():
    c, sleeps = client({WDQS: [FakeResponse(429, headers={"Retry-After": "3"}), FakeResponse(json_data=OK)]})
    res = c.sparql("ASK {}")
    assert sleeps == [3.0]
    assert res.endpoint == WDQS and len(res.rows) == 1


def test_only_one_retry_then_fallback():
    c, sleeps = client({
        WDQS: [FakeResponse(503, headers={"Retry-After": "2"}), FakeResponse(503, headers={"Retry-After": "2"})],
        QLEVER: [FakeResponse(json_data=OK)],
    })
    res = c.sparql("ASK {}")
    assert sleeps == [2.0]
    assert res.endpoint == QLEVER
    assert [u for _, u, _ in c.session.calls] == [WDQS, WDQS, QLEVER]


def test_long_retry_after_blocks_endpoint_and_uses_mirror():
    """WDQS im Ausfall: 429 mit Retry-After 1000 -> nicht warten, nicht erneut fragen."""
    c, sleeps = client({
        WDQS: [FakeResponse(429, headers={"Retry-After": "1000"}, text="<html>rate limit</html>")],
        QLEVER: [FakeResponse(json_data=OK), FakeResponse(json_data=OK)],
    })
    assert c.sparql("ASK {}").endpoint == QLEVER
    assert c.sparql("ASK {}").endpoint == QLEVER  # zweite Abfrage fragt WDQS gar nicht erst
    assert sleeps == []
    assert [u for _, u, _ in c.session.calls] == [WDQS, QLEVER, QLEVER]


def test_missing_retry_after_uses_default_wait():
    c, sleeps = client({WDQS: [FakeResponse(429), FakeResponse(json_data=OK)]})
    c.sparql("ASK {}")
    assert sleeps == [5.0]


def test_timeout_falls_back():
    c, _ = client({WDQS: [requests.Timeout()], QLEVER: [FakeResponse(json_data=OK)]})
    assert c.sparql("ASK {}").endpoint == QLEVER


def test_all_endpoints_fail_gives_readable_error():
    c, _ = client({WDQS: [FakeResponse(500, text="Internal error")], QLEVER: [requests.ConnectionError()]})
    with pytest.raises(WikidataError) as err:
        c.sparql("ASK {}")
    msg = str(err.value)
    assert "Wikidata Query Service: HTTP 500" in msg
    assert "QLever" in msg and "Netzwerkfehler" in msg


def test_without_fallback():
    c, _ = client({WDQS: [FakeResponse(504, text="upstream request timeout")]}, sparql_endpoints=(WDQS,))
    with pytest.raises(WikidataError, match="HTTP 504"):
        c.sparql("ASK {}")


def test_config_from_secrets():
    cfg = Config.from_mapping({"contact": "mailto:x@example.org", "fallback_endpoints": []})
    assert cfg.sparql_endpoints == (WDQS,)
    assert "mailto:x@example.org" in cfg.user_agent
    assert Config.from_mapping({}).sparql_endpoints == (WDQS, QLEVER)


def test_load_query_validates_qid():
    q = load_query("bauwerke", qid="Q4122")
    assert "wd:Q4122" in q and "{qid}" not in q and q.startswith("# Wird jeder Abfrage")
    with pytest.raises(ValueError):
        load_query("bauwerke", qid="Q1 } ?x ?y ?z . {")
