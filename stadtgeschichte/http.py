"""Gemeinsame HTTP-Schicht aller Quellen: Datei-Cache, Drosselung, Retry-After, Protokoll.

Ohne Streamlit-Abhängigkeit. Bausteine:

- ``FileCache``: JSON-Antworten in einer SQLite-Datei (nur Standardbibliothek), mit Ablaufzeit
  je Eintrag. Abgelaufene Einträge bleiben noch ``stale_grace`` Sekunden als Notreserve,
  falls die Quelle später nicht antwortet. Überlebt einen Neustart der App (auf Streamlit
  Cloud bis zum nächsten Neuaufbau des Containers).
- ``CachedClient``: eine ``requests.Session`` mit User-Agent, höchstens N gleichzeitigen
  Anfragen je Host, einem Retry bei 429/503 (``Retry-After`` wird respektiert), Sperre des
  Hosts bei langem ``Retry-After`` und einem Protokoll der letzten Anfragen für die Diagnose.

Geheimnisse (API-Keys) erscheinen nie in Log, Fehlermeldung oder Protokoll: Geloggt werden nur
Host und Pfad, nie Query-Parameter; Antwortausschnitte in Fehlermeldungen werden um alle
registrierten Geheimnisse bereinigt (``register_secret``).
"""

from __future__ import annotations

import email.utils
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
import zlib
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import requests

from .i18n import tr

log = logging.getLogger(__name__)

HOUR = 3600
DAY = 24 * HOUR
TTL_WIKIDATA = DAY  # SPARQL, Suche
TTL_IMAGES = 7 * DAY  # Bilder-Suchen, Bild-Metadaten
STALE_GRACE = 30 * DAY  # so lange nach Ablauf noch als Notreserve nutzbar

# Gleichzeitige Anfragen je Host. Der Wikidata Query Service erlaubt 5 je IP; die
# MediaWiki-APIs bitten um Zurückhaltung (möglichst nacheinander); QLever drosselt schnell.
HOST_LIMITS: dict[str, int] = {
    "query.wikidata.org": 5,
    "qlever.dev": 2,
    "www.wikidata.org": 2,
    "commons.wikimedia.org": 2,
}
DEFAULT_HOST_LIMIT = 3

# Cache-Status einer Antwort
NETWORK, FILE, STALE = "netz", "datei", "veraltet"


class SourceError(Exception):
    """Verständliche Fehlermeldung einer Quelle für die Oberfläche."""


class Blocked(SourceError):
    """429/503 mit einem Retry-After, das länger ist als wir warten wollen."""

    def __init__(self, status: int, retry_after: float):
        super().__init__(f"HTTP {status}, Retry-After {retry_after:.0f} s")
        self.status = status
        self.retry_after = retry_after


def parse_retry_after(value: str | None) -> float | None:
    """Sekunden aus einem ``Retry-After``-Header (Zahl oder HTTP-Datum)."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, when.timestamp() - time.time())


def safe_url(url: str) -> str:
    """Host und Pfad ohne Query-String (dort könnten Keys stehen)."""
    p = urlparse(url)
    return f"{p.netloc}{p.path}"


def cache_key(*parts: Any) -> str:
    """Stabiler Schlüssel aus beliebigen JSON-fähigen Teilen (gehasht, enthält also keine Keys im Klartext)."""
    raw = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------------------
# Datei-Cache
# --------------------------------------------------------------------------------------


def default_cache_path() -> Path:
    """``$STADTGESCHICHTE_CACHE`` oder ``~/.cache/stadtgeschichte/http.sqlite``."""
    env = os.environ.get("STADTGESCHICHTE_CACHE")
    if env:
        return Path(env)
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "stadtgeschichte" / "http.sqlite"


class FileCache:
    """JSON-Werte mit Ablaufzeit in SQLite. Thread-sicher (eine Verbindung, ein Lock).

    Lässt sich die Datei nicht anlegen, arbeitet der Cache als leerer Cache weiter
    (``enabled`` ist dann False), damit die App trotzdem läuft.
    """

    def __init__(self, path: Path | str | None = None, *, max_bytes: int = 256 * 1024 * 1024,
                 stale_grace: float = STALE_GRACE):
        self.path = Path(path) if path else default_cache_path()
        self.max_bytes = max_bytes
        self.stale_grace = stale_grace
        self._lock = threading.Lock()
        self._writes = 0
        self._db: sqlite3.Connection | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, stored REAL NOT NULL,"
                       " expires REAL NOT NULL, size INTEGER NOT NULL, body BLOB NOT NULL)")
            db.commit()
            self._db = db
        except (OSError, sqlite3.Error) as e:
            log.warning("Datei-Cache %s nicht nutzbar (%s), arbeite ohne", self.path, e.__class__.__name__)

    @property
    def enabled(self) -> bool:
        return self._db is not None

    def get(self, key: str, *, allow_stale: bool = False) -> tuple[Any, float] | None:
        """(Wert, Alter in s) oder None. Abgelaufene Einträge nur mit ``allow_stale``."""
        if self._db is None:
            return None
        now = time.time()
        with self._lock:
            try:
                row = self._db.execute("SELECT stored, expires, body FROM cache WHERE key = ?", (key,)).fetchone()
            except sqlite3.Error as e:
                log.warning("Datei-Cache lesen: %s", e.__class__.__name__)
                return None
        if row is None:
            return None
        stored, expires, body = row
        if now >= expires and not (allow_stale and now < expires + self.stale_grace):
            return None
        try:
            return json.loads(zlib.decompress(body)), now - stored
        except (zlib.error, ValueError):
            return None

    def set(self, key: str, value: Any, ttl: float) -> None:
        if self._db is None or ttl <= 0:
            return
        body = zlib.compress(json.dumps(value, ensure_ascii=False).encode("utf-8"), 6)
        now = time.time()
        with self._lock:
            try:
                self._db.execute("INSERT OR REPLACE INTO cache VALUES (?, ?, ?, ?, ?)",
                                 (key, now, now + ttl, len(body), body))
                self._db.commit()
                self._writes += 1
                if self._writes % 50 == 0:
                    self._purge(now)
            except sqlite3.Error as e:
                log.warning("Datei-Cache schreiben: %s", e.__class__.__name__)

    def _purge(self, now: float) -> None:
        """Lange Abgelaufenes löschen, dann die ältesten Einträge, bis ``max_bytes`` passt."""
        assert self._db is not None
        self._db.execute("DELETE FROM cache WHERE expires + ? < ?", (self.stale_grace, now))
        total = self._db.execute("SELECT COALESCE(SUM(size), 0) FROM cache").fetchone()[0]
        if total > self.max_bytes:
            for key, size in self._db.execute("SELECT key, size FROM cache ORDER BY stored").fetchall():
                self._db.execute("DELETE FROM cache WHERE key = ?", (key,))
                total -= size
                if total <= self.max_bytes * 0.8:
                    break
        self._db.commit()

    def purge(self) -> None:
        if self._db is None:
            return
        with self._lock:
            self._purge(time.time())

    def clear(self) -> None:
        if self._db is None:
            return
        with self._lock:
            self._db.execute("DELETE FROM cache")
            self._db.commit()

    def export(self) -> list[tuple[str, float, float, Any]]:
        """Alle Einträge als (Schlüssel, gespeichert, läuft ab, Wert), z. B. für Snapshots."""
        if self._db is None:
            return []
        with self._lock:
            rows = self._db.execute("SELECT key, stored, expires, body FROM cache ORDER BY key").fetchall()
        return [(k, stored, expires, json.loads(zlib.decompress(body))) for k, stored, expires, body in rows]

    def seed(self, entries, *, now: float | None = None) -> int:
        """Einträge übernehmen (z. B. aus einem Snapshot), ohne neuere zu überschreiben.

        Abgelaufene Einträge gelten ab jetzt als gerade abgelaufen: Sie sind damit noch
        ``stale_grace`` lang als veraltete Daten nutzbar (sofort zeigen, im Hintergrund
        erneuern), auch wenn der Snapshot selbst älter ist. Rückgabe: Zahl übernommener Einträge.
        """
        if self._db is None:
            return 0
        now = time.time() if now is None else now
        taken = 0
        with self._lock:
            for key, stored, expires, value in entries:
                body = zlib.compress(json.dumps(value, ensure_ascii=False).encode("utf-8"), 6)
                cur = self._db.execute(
                    "INSERT INTO cache VALUES (?, ?, ?, ?, ?) ON CONFLICT(key) DO UPDATE SET"
                    " stored = excluded.stored, expires = excluded.expires, size = excluded.size,"
                    " body = excluded.body WHERE excluded.stored > cache.stored",
                    (key, stored, max(expires, now), len(body), body))
                taken += cur.rowcount
            self._db.commit()
        return taken

    def stats(self) -> tuple[int, int]:
        """(Einträge, Bytes)."""
        if self._db is None:
            return 0, 0
        with self._lock:
            return tuple(self._db.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM cache").fetchone())


# --------------------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------------------


@dataclass
class Fetched:
    """Eine JSON-Antwort mit Herkunft (Netz, Datei-Cache, veralteter Cache) und Dauer."""

    data: Any
    cache: str
    seconds: float
    url: str = ""


@dataclass(frozen=True)
class Event:
    """Ein Eintrag im Protokoll der letzten Anfragen (für die Diagnose)."""

    at: float
    source: str
    target: str  # Host + Pfad, ohne Query
    status: str  # HTTP-Status oder Fehlerklasse
    seconds: float
    kbytes: float
    cache: str


class CachedClient:
    """HTTP für alle Quellen: User-Agent, Datei-Cache, Drosselung je Host, Retry-After."""

    def __init__(self, user_agent: str, *, cache: FileCache | None = None,
                 session: requests.Session | None = None, timeout: float = 60.0,
                 max_retry_wait: float = 15.0, default_retry_wait: float = 5.0,
                 sleep: Callable[[float], None] = time.sleep, host_limits: dict[str, int] | None = None):
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = user_agent
        self.cache = cache
        self.timeout = timeout
        self.max_retry_wait = max_retry_wait
        self.default_retry_wait = default_retry_wait
        self._sleep = sleep
        self._limits = dict(HOST_LIMITS if host_limits is None else host_limits)
        self._slots: dict[str, threading.BoundedSemaphore] = {}
        self._blocked_until: dict[str, float] = {}
        self._secrets: set[str] = set()
        self._lock = threading.Lock()
        self.events: deque[Event] = deque(maxlen=200)

    # -- Geheimnisse ---------------------------------------------------------------------

    def register_secret(self, value: str) -> None:
        """Dieser Wert wird aus Fehlermeldungen entfernt (z. B. ein API-Key)."""
        if value and len(value) >= 4:
            self._secrets.add(value)

    def redact(self, text: str) -> str:
        for s in self._secrets:
            text = text.replace(s, "***")
        return text

    # -- Drosselung ----------------------------------------------------------------------

    def _slot(self, host: str) -> threading.BoundedSemaphore:
        with self._lock:
            slot = self._slots.get(host)
            if slot is None:
                slot = self._slots[host] = threading.BoundedSemaphore(self._limits.get(host, DEFAULT_HOST_LIMIT))
            return slot

    def blocked_for(self, url: str) -> float:
        """Sekunden, die der Host von ``url`` noch gesperrt ist (0 = frei)."""
        return max(0.0, self._blocked_until.get(urlparse(url).netloc, 0.0) - time.time())

    # -- Anfragen ------------------------------------------------------------------------

    def request_json(self, method: str, url: str, *, source: str = "", **kwargs) -> Fetched:
        """Eine Anfrage über das Netz (ohne Cache), höchstens ein Retry bei 429/503.

        Wirft ``Blocked`` bei zu langem Retry-After (der Host wird bis dahin gemieden) und
        ``SourceError`` bei Netzwerk-, HTTP- und JSON-Fehlern.
        """
        host, target = urlparse(url).netloc, safe_url(url)
        remaining = self.blocked_for(url)
        if remaining > 0:
            raise Blocked(429, remaining)
        for attempt in (1, 2):
            started = time.monotonic()
            with self._slot(host):
                try:
                    r = self.session.request(method, url, timeout=self.timeout, **kwargs)
                except requests.Timeout:
                    self._note(source, target, "Timeout", started, 0, NETWORK)
                    log.warning("%s %s: Zeitüberschreitung", method, target)
                    raise SourceError(tr("Zeitüberschreitung nach {seconds} s",
                                         seconds=f"{self.timeout:.0f}")) from None
                except requests.RequestException as e:
                    # Nur die Klasse: die Meldung von requests enthält die ganze URL samt Query.
                    self._note(source, target, e.__class__.__name__, started, 0, NETWORK)
                    log.warning("%s %s: %s", method, target, e.__class__.__name__)
                    raise SourceError(tr("Netzwerkfehler: {error}", error=e.__class__.__name__)) from None
            size = _size(r)
            self._note(source, target, str(r.status_code), started, size, NETWORK)
            log.info("%s %s -> HTTP %s in %.1f s (%.0f KiB)", method, target, r.status_code,
                     time.monotonic() - started, size / 1024)
            if r.status_code in (429, 503):
                wait = parse_retry_after(r.headers.get("Retry-After"))
                wait_or_default = wait if wait is not None else self.default_retry_wait
                if attempt == 1 and wait_or_default <= self.max_retry_wait:
                    self._sleep(wait_or_default)
                    continue
                blocked = Blocked(r.status_code, wait if wait is not None else 60.0)
                self._blocked_until[host] = time.time() + blocked.retry_after
                raise blocked
            if r.status_code >= 400:
                snippet = re.sub(r"\s+", " ", self.redact(r.text[:300]))
                raise SourceError(f"HTTP {r.status_code}: {snippet}")
            try:
                data = r.json()
            except ValueError:
                raise SourceError(tr("Antwort ist kein gültiges JSON")) from None
            return Fetched(data, NETWORK, time.monotonic() - started, url)
        raise SourceError(tr("Zu viele Anfragen"))  # pragma: no cover

    def cached(self, key: str) -> Fetched | None:
        """Gültiger Eintrag aus dem Datei-Cache oder None."""
        hit = self.cache.get(key) if self.cache else None
        return Fetched(hit[0], FILE, 0.0) if hit else None

    def stale(self, key: str) -> Fetched | None:
        """Abgelaufener (aber noch nicht gelöschter) Eintrag als Notreserve."""
        hit = self.cache.get(key, allow_stale=True) if self.cache else None
        return Fetched(hit[0], STALE, 0.0) if hit else None

    def store(self, key: str, data: Any, ttl: float) -> None:
        if self.cache:
            self.cache.set(key, data, ttl)

    def get_json(self, url: str, *, params: dict | None = None, headers: dict | None = None,
                 ttl: float = TTL_WIKIDATA, source: str = "") -> Fetched:
        """GET mit Datei-Cache: gültiger Eintrag, sonst Netz (und speichern), sonst veralteter
        Eintrag als Notreserve, sonst der Fehler."""
        key = cache_key("GET", url, params or {})
        hit = self.cached(key)
        if hit:
            self._note(source, safe_url(url), "-", time.monotonic(), 0, FILE)
            return hit
        try:
            fetched = self.request_json("GET", url, params=params, headers=headers, source=source)
        except SourceError:
            old = self.stale(key)
            if old:
                log.warning("GET %s: Quelle gestört, nutze veralteten Cache", safe_url(url))
                return old
            raise
        self.store(key, fetched.data, ttl)
        return fetched

    def _note(self, source: str, target: str, status: str, started: float, size: int, cache: str) -> None:
        self.events.append(Event(time.time(), source, target, status, time.monotonic() - started,
                                 size / 1024, cache))


def _size(r) -> int:
    content = getattr(r, "content", None)
    if isinstance(content, (bytes, bytearray)):
        return len(content)
    return len(getattr(r, "text", "") or "")
