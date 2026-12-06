"""Bildquellen für das Bildraster: Europeana, Deutsche Digitale Bibliothek, Wikimedia Commons.

Jede Quelle liefert eine ``Page`` mit ``Picture``-Objekten in derselben Form. Regeln für alle:

- **Nur nachnutzbare Bilder** (Entscheidung 4): Public Domain, CC0, CC BY, CC BY-SA. Ein Bild
  ohne erkennbare Lizenz erscheint nicht (``license_label`` gibt dann "").
- **Lizenz, Datengeber und Link zum Objekt** gehören zu jedem Bild.
- **Nur Vorschaubilder** (Thumbnail-APIs bzw. IIIF mit Größenangabe), nie Originale.
- **Keys** gehen nur als Header an die Quelle. Antworten werden vor dem Speichern im
  Datei-Cache auf die benötigten Felder reduziert (Europeana schreibt den Key sonst in
  Tracking-Parameter der Objekt-URLs).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from ..http import TTL_IMAGES, CachedClient, SourceError, cache_key
from ..segments import canonical, normalize

log = logging.getLogger(__name__)

PAGE_SIZE = 24  # Bilder je Seite im Raster


@dataclass(frozen=True)
class Picture:
    source: str  # "europeana", "ddb", "commons"
    id: str
    title: str
    thumb_url: str
    page_url: str  # Objekt beim Datengeber bzw. im Portal
    license: str  # Kurzform für das Badge: "PD", "CC0", "CC BY 4.0", "CC BY-SA 3.0 DE"
    license_url: str = ""
    provider: str = ""  # Datengeber (Institution)
    creator: str = ""
    year: str = ""  # Anzeige, z. B. "1759" oder "1826–1875"
    segments: tuple[str, ...] = ()  # Themen (segments.py); leer = Sonstiges
    portal_url: str = ""  # zusätzlich: Seite im Portal (Europeana, DDB), wenn page_url beim Datengeber liegt


@dataclass(frozen=True)
class Page:
    pictures: tuple[Picture, ...] = ()
    total: int = 0  # Treffer insgesamt (mit den gewählten Filtern)
    next: Any = None  # Fortsetzung (Cursor bzw. Offset), None = keine weiteren
    counts: dict[str, int] = field(default_factory=dict)  # Treffer je Thema (ohne Themenfilter)


@dataclass(frozen=True)
class ImageQuery:
    """Was gesucht wird: Phrasen (alle müssen vorkommen), optional Zeitraum und Themen.

    Stadt: ("Wolfenbüttel",); Bauwerk: ("Trinitatiskirche", "Wolfenbüttel"); Person: nur der Name.
    """

    terms: tuple[str, ...]
    years: tuple[int, int] | None = None  # einschließlich
    themes: frozenset[str] = frozenset()  # gewählte Themen; leer = alle
    only_images: bool = True  # ohne Texte (Drucke, Akten), nur Bilder


# --------------------------------------------------------------------------------------
# Lizenzen
# --------------------------------------------------------------------------------------
_CC_RE = re.compile(r"creativecommons\.org/(licenses|publicdomain)/([a-z-]+)/([0-9.]+)(?:/([a-z]{2}))?", re.I)
OPEN_LICENSES = ("by", "by-sa")


def license_label(url: str) -> str:
    """Kurzform einer Lizenz-URL, nur für nachnutzbare Lizenzen; sonst "".

    >>> license_label("http://creativecommons.org/licenses/by-sa/3.0/de/")
    'CC BY-SA 3.0 DE'
    """
    m = _CC_RE.search(url or "")
    if not m:
        return ""
    kind, code, version, port = m.group(1).lower(), m.group(2).lower(), m.group(3), m.group(4)
    if kind == "publicdomain":
        return {"mark": "PD", "zero": "CC0"}.get(code, "")
    if code not in OPEN_LICENSES:
        return ""  # NC, ND: nicht frei nachnutzbar
    return f"CC {code.upper()} {version}" + (f" {port.upper()}" if port else "")


def https(url: str) -> str:
    return url.replace("http://", "https://", 1) if url.startswith("http://") else url


def year_label(start: int | None, end: int | None) -> str:
    if start is None and end is None:
        return ""
    if start is None or end is None or start == end:
        return str(start if start is not None else end)
    return f"{start}–{end}"


# --------------------------------------------------------------------------------------
# Abruf mit Cache (bereinigte Antworten)
# --------------------------------------------------------------------------------------


def fetch_cached(http: CachedClient, key_parts: tuple, url: str, params: dict, parse: Callable[[dict], Any], *,
                 headers: dict | None = None, source: str = "", ttl: float = TTL_IMAGES) -> Any:
    """GET, Antwort mit ``parse`` auf das Nötige reduzieren und so im Datei-Cache ablegen.

    ``key_parts`` bestimmt den Cache-Schlüssel und darf keine Keys enthalten. Bei einer
    Störung der Quelle dient ein abgelaufener Eintrag als Notreserve.
    """
    key = cache_key("quelle", *key_parts)
    hit = http.cached(key)
    if hit:
        return hit.data
    try:
        fetched = http.request_json("GET", url, params=params, headers=headers, source=source)
    except SourceError:
        old = http.stale(key)
        if old:
            log.warning("%s: Quelle gestört, nutze veralteten Cache", source)
            return old.data
        raise
    data = parse(fetched.data)
    http.store(key, data, ttl)
    return data


def to_page(data: dict) -> Page:
    """Gecachte, bereinigte Form (JSON) -> Page."""
    pictures = tuple(Picture(**{**p, "segments": normalize(p.get("segments", ()))}) for p in data.get("pictures", []))
    counts: dict[str, int] = {}
    for key, n in data.get("counts", {}).items():  # Cache von vor 0.3.1: Archive, Medien -> Museen
        counts[canonical(key)] = counts.get(canonical(key), 0) + int(n)
    return Page(pictures, int(data.get("total", 0)), data.get("next"), counts)


def quoted(text: str) -> str:
    """Freitext als Phrase für Lucene/Solr (Europeana, DDB)."""
    return '"' + re.sub(r'["\\]', " ", text).strip() + '"'


def phrases(query: ImageQuery) -> str:
    """Alle Phrasen der Anfrage, UND-verknüpft."""
    return " AND ".join(quoted(t) for t in query.terms if t.strip())
