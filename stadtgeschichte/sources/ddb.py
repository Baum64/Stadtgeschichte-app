"""Deutsche Digitale Bibliothek: Suchindex der API 2.0, ohne Key.

Laut OpenAPI-Beschreibung (https://api.deutsche-digitale-bibliothek.de/2/q/openapi, gelesen
06.12.2026) braucht ``GET /2/search/index/{collection}/{requestHandler}`` keine Anmeldung;
Metadaten stehen unter CC0, die Lizenz jedes Digitalisats steht im Datensatz. Probeaufrufe
06.12.2026 (``/2/search/index/search/select``, Solr-Syntax):

- Sparten (Facette ``sector_fct``, an den Datengebern geprüft): sec_01 Archiv (Bundesarchiv),
  sec_02 Bibliothek (Herzog August Bibliothek), sec_03 Denkmalpflege (Landesämter),
  sec_04 Forschung (Bildarchiv Foto Marburg), sec_05 Mediathek (Deutsche Fotothek),
  sec_06 Museum (Deutsches Historisches Museum), sec_07 Sonstige.
- Lizenz-URL im Feld ``license``; nachnutzbar sind PD-Mark, CC0, CC BY, CC BY-SA (wie bei
  Europeana). Gefiltert wird mit der Liste der URLs; ``license_group`` mischt NC/ND hinein.
- ``type_fct``: mediatype_002 = Bild (Fotos, Druckgrafik), mediatype_003 = Text.
- Zeit: ``begin_time``/``end_time`` in Tagen, ``date.toordinal() + 1`` (1826-01-01 = 666569).
- Vorschaubild: ``preview_store`` enthält ``<thumbnail href="UUID"/>``; IIIF-Bilddienst
  ``https://iiif.deutsche-digitale-bibliothek.de/image/2/UUID/full/!320,320/0/default.jpg``.
- Objektseite: ``https://www.deutsche-digitale-bibliothek.de/item/ID``.
"""

from __future__ import annotations

import datetime as _dt
import re

from ..http import CachedClient
from ..segments import OTHER
from . import PAGE_SIZE, ImageQuery, Page, fetch_cached, https, license_label, phrases, quoted, to_page, year_label

API = "https://api.deutsche-digitale-bibliothek.de/2/search/index/search/select"
ITEM = "https://www.deutsche-digitale-bibliothek.de/item/"
IIIF = "https://iiif.deutsche-digitale-bibliothek.de/image/2/{uuid}/full/!{size},{size}/0/default.jpg"
SECTORS: dict[str, str] = {
    "sec_01": "museen", "sec_02": "bibliotheken", "sec_03": "architektur", "sec_04": "bildung",
    "sec_05": "museen", "sec_06": "museen", "sec_07": OTHER,  # Archiv, Mediathek, Museum: ein Thema
}
OPEN_LICENSE_URLS = (
    "http://creativecommons.org/publicdomain/mark/1.0/",
    "http://creativecommons.org/publicdomain/zero/1.0/",
    "http://creativecommons.org/licenses/by/3.0/de/",
    "http://creativecommons.org/licenses/by/4.0/",
    "http://creativecommons.org/licenses/by-sa/3.0/de/",
    "http://creativecommons.org/licenses/by-sa/4.0/",
)
IMAGE_TYPE = "mediatype_002"
FIELDS = "id,label,title,preview_store,license,dataprovider_fct,begin_time,end_time,sector_fct,caption_2"
ITEM_ID_RE = re.compile(r"[0-9A-Z]{32}")
ID_BATCH = 100  # IDs je Anfrage (GET, rund 4 KB URL)
_THUMB_RE = re.compile(r'<thumbnail href="([0-9a-fA-F-]{20,})"')
_CREATOR_RE = re.compile(r"Urheber\*in:\s*([^/;]+)")


def day(year: int, end: bool = False) -> int:
    year = min(max(year, 1), 9999)
    return (_dt.date(year, 12, 31) if end else _dt.date(year, 1, 1)).toordinal() + 1


def year_of(days: int) -> int:
    return _dt.date.fromordinal(max(int(days) - 1, 1)).year


def filters(query: ImageQuery) -> list[str]:
    fq = ["digitalisat:true", "license:(" + " OR ".join(quoted(u) for u in OPEN_LICENSE_URLS) + ")"]
    if query.only_images:
        fq.append(f"type_fct:{IMAGE_TYPE}")
    if query.years:
        lo, hi = query.years
        fq.append(f"begin_time:[* TO {day(hi, end=True)}] AND end_time:[{day(lo)} TO *]")
    return fq


def theme_filter(themes: frozenset[str]) -> str:
    """Sparten der gewählten Themen; "" = alle, "-" = keine Sparte passt."""
    if not themes:
        return ""
    codes = [code for code, key in SECTORS.items() if key in themes]
    return "sector_fct:(" + " OR ".join(codes) + ")" if codes else "-"


def _first(value) -> str:
    if isinstance(value, list):
        return str(value[0]) if value else ""
    return str(value or "")


def _parse(data: dict) -> dict:
    response = data.get("response", {})
    pictures = []
    for doc in response.get("docs", []):
        lic_url = _first(doc.get("license"))
        lic = license_label(lic_url)
        m = _THUMB_RE.search(doc.get("preview_store", "") or "")
        if not lic or not m or not doc.get("id"):
            continue
        begin, end = doc.get("begin_time") or [], doc.get("end_time") or []
        sector = SECTORS.get(_first(doc.get("sector_fct")), OTHER)
        creator = _CREATOR_RE.search(_first(doc.get("caption_2")))
        pictures.append({
            "source": "ddb", "id": doc["id"], "title": (_first(doc.get("label")) or _first(doc.get("title")))[:200],
            "thumb_url": IIIF.format(uuid=m.group(1), size=320), "page_url": ITEM + doc["id"],
            "license": lic, "license_url": https(lic_url), "provider": _first(doc.get("dataprovider_fct")),
            "creator": creator.group(1).strip()[:120] if creator else "",
            "year": year_label(year_of(min(begin)) if begin else None, year_of(max(end)) if end else None),
            "segments": [sector] if sector != OTHER else [],
        })
    counts: dict[str, int] = {}
    raw = data.get("facet_counts", {}).get("facet_fields", {}).get("sector_fct", [])
    for code, n in zip(raw[::2], raw[1::2]):
        key = SECTORS.get(code, OTHER)
        counts[key] = counts.get(key, 0) + int(n)
    return {"total": int(response.get("numFound", 0)), "pictures": pictures, "counts": counts}


def existing_items(ids: list[str], http: CachedClient) -> set[str]:
    """Welche Objekt-IDs die DDB noch kennt (in Häppchen, gecacht).

    IDs aus Wikidata (P4948) können tot sein: Liefert ein Datengeber neu, vergibt die DDB
    mitunter neue IDs, die alte Objektseite antwortet dann mit 404.
    """
    ids = sorted({i for i in ids if ITEM_ID_RE.fullmatch(i)})
    found: set[str] = set()
    for i in range(0, len(ids), ID_BATCH):
        batch = ids[i:i + ID_BATCH]
        params = {"q": "id:(" + " OR ".join(batch) + ")", "fl": "id", "rows": len(batch), "wt": "json"}
        found.update(fetch_cached(http, ("ddb-ids", params), API, params,
                                  lambda data: [d["id"] for d in data["response"]["docs"]], source="ddb"))
    return found


def search(query: ImageQuery, http: CachedClient, offset: int = 0, rows: int = PAGE_SIZE) -> Page:
    """Eine Seite Treffer; ``counts`` = Treffer je Thema über die Sparten (ohne Themenfilter)."""
    base = {"q": phrases(query), "fq": filters(query), "wt": "json", "fl": FIELDS}
    facet_params = {**base, "rows": 0, "facet": "true", "facet.field": "sector_fct", "facet.limit": 20}
    counts = fetch_cached(http, ("ddb-facetten", facet_params), API, facet_params, _parse, source="ddb")["counts"]
    themes = theme_filter(query.themes)
    if themes == "-":
        return Page(counts=counts)
    params = {**base, "fq": base["fq"] + ([themes] if themes else []), "rows": rows, "start": offset}
    data = fetch_cached(http, ("ddb", params), API, params, _parse, source="ddb")
    following = offset + rows
    return to_page({**data, "counts": counts, "next": following if following < data["total"] else None})
