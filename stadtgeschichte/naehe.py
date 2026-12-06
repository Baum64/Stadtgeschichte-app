"""„In der Nähe“: Wikipedia-Artikel um einen Punkt, mit Jahren aus Wikidata (nach Localpedia).

Idee von Localpedia (https://edjefferson.com/localwiki/): georeferenzierte Wikipedia-Artikel
im Fußweg-Umkreis, mindestens die 25 nächsten (bis 10 km), höchstens 500. Hier kommt die
Zeit dazu: Gründung/Bau und Abriss aus Wikidata, damit die Frage „Was stand hier um 1750?“
beantwortbar wird.

- Artikel: ``generator=geosearch`` (Radius 10 000 m, Limit 500) mit ``prop=coordinates``
  (``codistancefrompoint`` = Entfernung), ``pageprops`` (QID) und ``description``: ein Aufruf,
  Wolfenbüttel 264 Artikel in 1,7 s (Probeaufruf 06.12.2026). Gefragt wird immer der volle
  Radius; der Fußweg-Regler filtert danach, so bleibt es ein Aufruf je Mittelpunkt (7 Tage
  gecacht, Mittelpunkt auf ~10 m gerundet).
- Jahre: ``naehe_daten.rq`` per ``VALUES`` (P571, P576, P585, P580, P582).
- Datenschutz: kein Browser-Standort (Entscheidung 6). Mittelpunkt ist die Stadt oder ein
  eingegebener Ort; er steht nicht in der URL.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace

from .http import TTL_IMAGES, CachedClient, SourceError
from .i18n import get_lang, tr

log = logging.getLogger(__name__)

MAX_RADIUS = 10_000  # Meter, Höchstwert der Geosuche
LIMIT = 500
MIN_RESULTS = 25
# Fußweg in Minuten -> Radius in Metern (≈ 5 km/h)
WALK_RADII: dict[int, int] = {10: 800, 30: 2500, 60: 5000}

# Epochen für die Farben (nach Beginn), Grenzen einschließlich bis
EPOCHS: list[tuple[str, int | None, str]] = [
    ("Mittelalter (bis 1499)", 1499, "#8c564b"),
    ("Frühe Neuzeit (1500–1799)", 1799, "#d4a017"),
    ("19. Jahrhundert", 1899, "#2ca02c"),
    ("1900–1945", 1945, "#d62728"),
    ("seit 1946", None, "#2f7ab9"),
]
NO_DATE = ("ohne Jahr", "#9e9e9e")


@dataclass(frozen=True)
class Place:
    title: str
    url: str
    lat: float
    lon: float
    dist: float  # Meter vom Mittelpunkt
    qid: str = ""
    description: str = ""
    start: int | None = None
    end: int | None = None

    @property
    def epoch(self) -> tuple[str, str]:
        """(Titel, Farbe) der Epoche nach dem Beginn."""
        if self.start is None:
            return NO_DATE
        for title, until, color in EPOCHS:
            if until is None or self.start <= until:
                return title, color
        return NO_DATE  # pragma: no cover

    @property
    def years(self) -> str:
        if self.start is None:
            return tr("bis {end}", end=self.end) if self.end is not None else ""
        if self.end is None:
            return tr("seit {start}", start=self.start)
        return str(self.start) if self.end == self.start else f"{self.start}–{self.end}"

    def standing(self, year: int) -> bool:
        """Stand bzw. bestand der Ort im Jahr ``year``? Ohne bekannten Beginn: nein."""
        return self.start is not None and self.start <= year and (self.end is None or self.end >= year)


def distance_label(meters: float) -> str:
    if meters < 1000:
        return f"{round(meters / 10) * 10:.0f} m"
    text = f"{meters / 1000:.1f} km"
    return text if get_lang() == "en" else text.replace(".", ",")


def wiki_api(lang: str) -> str:
    return f"https://{lang}.wikipedia.org/w/api.php"


def fetch_nearby(lat: float, lon: float, lang: str, http: CachedClient) -> list[Place]:
    """Artikel im Umkreis von 10 km, nach Entfernung sortiert. Wirft SourceError."""
    point = f"{lat:.4f}|{lon:.4f}"
    params = {
        "action": "query", "format": "json", "formatversion": 2, "generator": "geosearch",
        "ggscoord": point, "ggsradius": MAX_RADIUS, "ggslimit": LIMIT,
        "prop": "coordinates|pageprops|description", "ppprop": "wikibase_item",
        "colimit": "max", "codistancefrompoint": point,
    }
    data = http.get_json(wiki_api(lang), params=params, ttl=TTL_IMAGES, source="geosuche").data
    if "error" in data:
        raise SourceError(str(data["error"].get("info", "Geosuche fehlgeschlagen")))
    places = []
    for page in data.get("query", {}).get("pages", []):
        coord = (page.get("coordinates") or [{}])[0]
        if "lat" not in coord or "dist" not in coord:
            continue
        title = page.get("title", "")
        places.append(Place(
            title=title, url=f"https://{lang}.wikipedia.org/wiki/{title.replace(' ', '_')}",
            lat=float(coord["lat"]), lon=float(coord["lon"]), dist=float(coord["dist"]),
            qid=page.get("pageprops", {}).get("wikibase_item", ""), description=page.get("description", ""),
        ))
    return sorted(places, key=lambda p: p.dist)


def parse_dates(rows: list[dict]) -> dict[str, tuple[int | None, int | None]]:
    """Zeilen aus naehe_daten.rq -> QID: (Beginn, Ende). Beginn = frühestes von P571/P580/P585,
    Ende = spätestes von P576/P582; ein reiner Zeitpunkt (P585) ist Beginn und Ende."""
    starts: dict[str, list[int]] = {}
    ends: dict[str, list[int]] = {}
    points: dict[str, list[int]] = {}
    for row in rows:
        qid = row.get("item", {}).get("value", "").rsplit("/", 1)[-1]
        prop = row.get("prop", {}).get("value", "").rsplit("/", 1)[-1]
        try:
            year = int(float(row.get("jahr", {}).get("value", "")))
        except ValueError:
            continue
        target = {"P571": starts, "P580": starts, "P585": points, "P576": ends, "P582": ends}.get(prop)
        if target is not None:
            target.setdefault(qid, []).append(year)
    out = {}
    for qid in set(starts) | set(ends) | set(points):
        start = min(starts.get(qid, []) + points.get(qid, []), default=None)
        end = max(ends.get(qid, []), default=None)
        if end is None and qid in points and qid not in starts:
            end = max(points[qid])
        out[qid] = (start, end)
    return out


def with_dates(places: list[Place], dates: dict[str, tuple[int | None, int | None]]) -> list[Place]:
    return [replace(p, start=dates[p.qid][0], end=dates[p.qid][1]) if p.qid in dates else p for p in places]


def within(places: list[Place], radius: float, minimum: int = MIN_RESULTS) -> list[Place]:
    """Alle im Radius, mindestens aber die ``minimum`` nächsten (Regel von Localpedia)."""
    inside = [p for p in places if p.dist <= radius]
    return inside if len(inside) >= minimum else places[:minimum]


def search_places(text: str, lang: str, http: CachedClient, limit: int = 8) -> list[Place]:
    """Orte mit Koordinaten für einen eingegebenen Namen (Volltextsuche im Wiki der Sprache)."""
    params = {"action": "query", "format": "json", "formatversion": 2, "generator": "search",
              "gsrsearch": text, "gsrlimit": limit, "prop": "coordinates|description"}
    data = http.get_json(wiki_api(lang), params=params, ttl=TTL_IMAGES, source="ortssuche").data
    pages = sorted(data.get("query", {}).get("pages", []), key=lambda p: p.get("index", 0))
    out = []
    for page in pages:
        coord = (page.get("coordinates") or [{}])[0]
        if "lat" in coord:
            title = page.get("title", "")
            out.append(Place(title, f"https://{lang}.wikipedia.org/wiki/{title.replace(' ', '_')}",
                             float(coord["lat"]), float(coord["lon"]), 0.0, description=page.get("description", "")))
    return out
