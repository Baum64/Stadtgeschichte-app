"""Europeana Search API (https://api.europeana.eu/record/v2/search.json), Key nötig.

Probeaufrufe 06.12.2026 (mit Key, Header ``X-Api-Key``):

- ``reusability=open`` = PD, CC0, CC BY, CC BY-SA (Entscheidung 4); ``media=true`` und
  ``thumbnail=true`` = nur Objekte mit Vorschaubild. „Wolfenbüttel“: 1444 Treffer.
- ``qf=YEAR:[1700 TO 1799]`` filtert nach Jahr (Wolfenbüttel: 135).
- Mehrere ``qf`` desselben Felds werden ODER-verknüpft; Feldsuche in ``query`` geht auch:
  ``(…) AND (DATA_PROVIDER:("A" OR "B") OR TYPE:(SOUND OR VIDEO))``.
- Facette ``DATA_PROVIDER`` mit ``f.DATA_PROVIDER.facet.limit=300``: alle Datengeber (78).
- ``guid`` enthält den Key als ``utm_campaign``: wird nie übernommen; der Link wird aus der
  ``id`` gebaut.
- Paginierung per ``cursor`` (``*`` = Anfang, ``nextCursor`` in der Antwort).
"""

from __future__ import annotations

from ..http import CachedClient
from ..segments import OTHER, SEGMENTS, europeana_counts, europeana_segment
from . import PAGE_SIZE, ImageQuery, Page, fetch_cached, https, license_label, phrases, quoted, to_page

API = "https://api.europeana.eu/record/v2/search.json"
ITEM = "https://www.europeana.eu/item"
FACET_LIMIT = 300


def _base(query: ImageQuery) -> dict:
    params = {"reusability": "open", "media": "true", "thumbnail": "true"}
    qf = []
    if query.years:
        lo, hi = query.years
        qf.append(f"YEAR:[{max(lo, 0)} TO {max(hi, 0)}]")
    if query.only_images:
        qf.append("TYPE:IMAGE")
    if qf:
        params["qf"] = qf
    return params


def theme_filter(themes: frozenset[str], providers: list[str]) -> str:
    """Feldsuche für die gewählten Themen; "" = keine Einschränkung, "-" = nichts passt."""
    if not themes:
        return ""
    names = [p for p in providers if europeana_segment(p) in themes]
    types = sorted({t for k in themes if k in SEGMENTS for t in SEGMENTS[k].europeana_types})
    parts = []
    if names:
        parts.append("DATA_PROVIDER:(" + " OR ".join(quoted(n) for n in names) + ")")
    if types and OTHER not in themes:
        parts.append("TYPE:(" + " OR ".join(types) + ")")
    return " OR ".join(parts) if parts else "-"


def _parse_facets(data: dict) -> dict:
    facets = data.get("facets", [])
    providers = [f.get("label", "") for facet in facets if facet.get("name") == "DATA_PROVIDER"
                 for f in facet.get("fields", [])]
    return {"total": int(data.get("totalResults", 0)), "providers": providers,
            "counts": dict(europeana_counts(facets))}


def _first(value) -> str:
    if isinstance(value, list):
        return str(value[0]) if value else ""
    return str(value or "")


def _parse_items(data: dict) -> dict:
    pictures = []
    for it in data.get("items", []):
        lic = license_label(_first(it.get("rights")))
        thumb = _first(it.get("edmPreview"))
        item_id = str(it.get("id", ""))
        if not lic or not thumb or not item_id.startswith("/"):
            continue
        provider = _first(it.get("dataProvider"))
        portal = ITEM + item_id
        years = sorted({int(y) for y in it.get("year") or [] if str(y).lstrip("-").isdigit()})
        pictures.append({
            "source": "europeana", "id": item_id, "title": _first(it.get("title"))[:200],
            "thumb_url": https(thumb), "page_url": https(_first(it.get("edmIsShownAt"))) or portal,
            "license": lic, "license_url": https(_first(it.get("rights"))), "provider": provider,
            "creator": next((c for c in it.get("dcCreator") or [] if not str(c).startswith("http")), "")[:120],
            "year": (f"{years[0]}–{years[-1]}" if len(years) > 1 else str(years[0])) if years else "",
            "segments": [k for k in [europeana_segment(provider, _first(it.get("provider")), str(it.get("type", "")))]
                         if k != OTHER],
            "portal_url": portal,
        })
    return {"total": int(data.get("totalResults", 0)), "next": data.get("nextCursor"), "pictures": pictures}


def search(query: ImageQuery, key: str, http: CachedClient, cursor: str = "*", rows: int = PAGE_SIZE) -> Page:
    """Eine Seite Treffer; ``counts`` = Treffer je Thema (über die Datengeber, ohne Themenfilter)."""
    headers = {"X-Api-Key": key}
    text = phrases(query)
    base = _base(query)
    facet_params = {**base, "query": text, "rows": 0, "profile": "facets", "facet": "DATA_PROVIDER",
                    "f.DATA_PROVIDER.facet.limit": FACET_LIMIT}
    facets = fetch_cached(http, ("europeana-facetten", facet_params), API, facet_params, _parse_facets,
                          headers=headers, source="europeana")
    themes = theme_filter(query.themes, facets["providers"])
    if themes == "-":
        return to_page({"counts": facets["counts"]})
    params = {**base, "query": f"({text}) AND ({themes})" if themes else text, "rows": rows, "cursor": cursor,
              "profile": "minimal"}
    data = fetch_cached(http, ("europeana", params), API, params, _parse_items, headers=headers, source="europeana")
    return to_page({**data, "counts": facets["counts"]})
