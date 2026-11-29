"""Wikidata-Zugriff: SPARQL, Stadtsuche, HTTP und Parsing der Abfrageergebnisse.

Ohne Streamlit-Abhängigkeit. Die App cacht ``fetch_category`` und ``search_cities``
mit ``st.cache_data``; die Parser (``parse_*``) sind reine Funktionen und werden
offline gegen gespeicherte JSON-Antworten getestet.
"""

from __future__ import annotations

import email.utils
import logging
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urlparse

import requests

from . import __version__
from .timeline import (
    CategoryStats,
    CityInfo,
    DateValue,
    Entry,
    Timeline,
    iso_to_year,
    make_entry,
    merge_duplicates,
)

log = logging.getLogger(__name__)

QUERY_DIR = Path(__file__).parent / "queries"
WDQS = "https://query.wikidata.org/sparql"
QLEVER = "https://qlever.dev/api/wikidata"
API = "https://www.wikidata.org/w/api.php"
ENTITY = "http://www.wikidata.org/entity/"

GERMANY, AUSTRIA = "Q183", "Q40"
QID_RE = re.compile(r"^[Qq][1-9]\d*$")

# Abfragen (Dateiname ohne .rq) mit deutschem Titel, in Ladereihenfolge.
CATEGORIES: dict[str, str] = {
    "stammdaten": "Stammdaten",
    "zugehoerigkeit": "Zugehörigkeit",
    "buergermeister": "Bürgermeister",
    "ereignisse_an": "Ereignisse an der Stadt (P793)",
    "ereignisse_in": "Ereignisse in der Stadt",
    "bauwerke": "Bauwerke & Institutionen",
    "einwohner": "Einwohner",
}


class WikidataError(Exception):
    """Verständliche Fehlermeldung für die Oberfläche."""


class _Blocked(Exception):
    def __init__(self, status: int, retry_after: float):
        super().__init__(f"HTTP {status}, Retry-After {retry_after:.0f} s")
        self.status = status
        self.retry_after = retry_after


# --------------------------------------------------------------------------------------
# Konfiguration und HTTP
# --------------------------------------------------------------------------------------


@dataclass
class Config:
    """Einstellungen für den Zugriff. In der App aus ``st.secrets["wikidata"]``.

    ``contact`` ist laut Wikimedia-User-Agent-Richtlinie Pflicht (URL oder E-Mail).
    ``sparql_endpoints`` werden der Reihe nach versucht; der QLever-Spiegel springt ein,
    wenn WDQS drosselt (429 mit langem Retry-After), überlastet ist oder nicht antwortet.
    """

    app_name: str = "StadtgeschichteApp"
    version: str = __version__
    contact: str = "https://example.org/stadtgeschichte-kontakt"
    sparql_endpoints: tuple[str, ...] = (WDQS, QLEVER)
    api_url: str = API
    timeout: float = 60.0
    # Retry-After bis zu dieser Länge wird abgewartet und dann genau einmal wiederholt.
    # Längere Sperren: Endpunkt bis zum Ablauf meiden und den nächsten nehmen.
    max_retry_wait: float = 15.0
    default_retry_wait: float = 5.0

    @property
    def user_agent(self) -> str:
        return (
            f"{self.app_name}/{self.version} ({self.contact}) "
            f"python-requests/{requests.__version__}"
        )

    @classmethod
    def from_mapping(cls, data: dict | None) -> "Config":
        data = dict(data or {})
        cfg = cls()
        for key in ("app_name", "version", "contact", "api_url"):
            if data.get(key):
                setattr(cfg, key, str(data[key]))
        for key in ("timeout", "max_retry_wait"):
            if data.get(key) is not None:
                setattr(cfg, key, float(data[key]))
        endpoints = [data["sparql_endpoint"]] if data.get("sparql_endpoint") else [WDQS]
        fallbacks = data.get("fallback_endpoints", [QLEVER])
        if isinstance(fallbacks, str):
            fallbacks = [fallbacks]
        cfg.sparql_endpoints = tuple(dict.fromkeys([*endpoints, *[f for f in fallbacks if f]]))
        return cfg


def _parse_retry_after(value: str | None) -> float | None:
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


def endpoint_name(url: str) -> str:
    host = urlparse(url).netloc
    if host == "query.wikidata.org":
        return "Wikidata Query Service"
    if "qlever" in host:
        return "QLever-Spiegel von Wikidata (Uni Freiburg)"
    return host or url


@dataclass
class SparqlResult:
    rows: list[dict]
    endpoint: str


class WikidataClient:
    def __init__(self, config: Config | None = None, session: requests.Session | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.config = config or Config()
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = self.config.user_agent
        self._sleep = sleep
        self._blocked_until: dict[str, float] = {}

    # -- HTTP --------------------------------------------------------------------------

    def _request_json(self, method: str, url: str, **kwargs) -> dict:
        """Ein Request mit höchstens einem Retry bei 429/503 (Retry-After wird respektiert)."""
        for attempt in (1, 2):
            started = time.monotonic()
            try:
                r = self.session.request(method, url, timeout=self.config.timeout, **kwargs)
            except requests.Timeout:
                log.warning("%s %s: Zeitüberschreitung", method, url)
                raise WikidataError(f"Zeitüberschreitung nach {self.config.timeout:.0f} s") from None
            except requests.RequestException as e:
                log.warning("%s %s: %s", method, url, e.__class__.__name__)
                raise WikidataError(f"Netzwerkfehler: {e.__class__.__name__}") from None
            log.info("%s %s -> HTTP %s in %.1f s", method, url, r.status_code, time.monotonic() - started)
            if r.status_code in (429, 503):
                wait = _parse_retry_after(r.headers.get("Retry-After"))
                if attempt == 1 and (wait if wait is not None else self.config.default_retry_wait) <= self.config.max_retry_wait:
                    self._sleep(wait if wait is not None else self.config.default_retry_wait)
                    continue
                raise _Blocked(r.status_code, wait if wait is not None else 60.0)
            if r.status_code >= 400:
                snippet = re.sub(r"\s+", " ", r.text[:300])
                raise WikidataError(f"HTTP {r.status_code}: {snippet}")
            try:
                return r.json()
            except ValueError:
                raise WikidataError("Antwort ist kein gültiges JSON") from None
        raise WikidataError("Zu viele Anfragen")  # pragma: no cover

    def sparql(self, query: str) -> SparqlResult:
        """Führt eine Abfrage aus; probiert die konfigurierten Endpunkte der Reihe nach."""
        problems = []
        for endpoint in self.config.sparql_endpoints:
            name = endpoint_name(endpoint)
            remaining = self._blocked_until.get(endpoint, 0.0) - time.time()
            if remaining > 0:
                problems.append(f"{name}: drosselt, nächster Versuch in {remaining:.0f} s")
                continue
            try:
                data = self._request_json(
                    "POST", endpoint, data={"query": query},
                    headers={"Accept": "application/sparql-results+json"},
                )
                return SparqlResult(rows=data["results"]["bindings"], endpoint=endpoint)
            except _Blocked as b:
                self._blocked_until[endpoint] = time.time() + b.retry_after
                problems.append(f"{name}: {b}")
            except (WikidataError, KeyError, TypeError) as e:
                problems.append(f"{name}: {e}")
        raise WikidataError("; ".join(problems) or "Kein SPARQL-Endpunkt konfiguriert")

    def search_entities(self, text: str, limit: int = 20) -> list[dict]:
        params = {
            "action": "wbsearchentities", "search": text, "language": "de", "uselang": "de",
            "type": "item", "limit": limit, "format": "json",
        }
        try:
            data = self._request_json("GET", self.config.api_url, params=params)
        except _Blocked as b:
            raise WikidataError(f"Wikidata-Suche: {b}") from None
        if "error" in data:
            raise WikidataError(f"Wikidata-Suche: {data['error'].get('info', 'Fehler')}")
        return data.get("search", [])


# --------------------------------------------------------------------------------------
# Abfragen laden
# --------------------------------------------------------------------------------------


def load_query(name: str, **params: str) -> str:
    """Lädt ``queries/<name>.rq``, setzt Platzhalter wie ``{qid}`` ein, stellt Präfixe voran."""
    for key, value in params.items():
        if key == "qid" and not QID_RE.match(value):
            raise ValueError(f"Ungültige QID: {value!r}")
    text = (QUERY_DIR / f"{name}.rq").read_text(encoding="utf-8")
    for key, value in params.items():
        text = text.replace("{" + key + "}", value)
    return (QUERY_DIR / "_prefixes.rq").read_text(encoding="utf-8") + text


def fetch_category(qid: str, name: str, client: WikidataClient | None = None) -> SparqlResult:
    """Rohdaten einer Kategorie (eine SPARQL-Abfrage) für die Stadt ``qid``."""
    if name not in CATEGORIES:
        raise ValueError(f"Unbekannte Kategorie: {name}")
    client = client or WikidataClient()
    return client.sparql(load_query(name, qid=qid.upper()))


# --------------------------------------------------------------------------------------
# Hilfen fürs Parsing
# --------------------------------------------------------------------------------------


def _v(row: dict, key: str) -> str:
    return row.get(key, {}).get("value", "")


def _qid(uri: str) -> str:
    return uri[len(ENTITY):] if uri.startswith(ENTITY) else uri.rsplit("/", 1)[-1]


def _date(row: dict, tkey: str, pkey: str) -> DateValue | None:
    t, p = _v(row, tkey), _v(row, pkey)
    if not t or not p:
        return None
    try:
        return DateValue(t, int(float(p)))
    except ValueError:
        return None


def _earliest(values) -> DateValue | None:
    values = [v for v in values if v is not None]
    return min(values, key=lambda d: (d.year, -d.precision)) if values else None


def _latest(values) -> DateValue | None:
    values = [v for v in values if v is not None]
    return max(values, key=lambda d: (d.year, d.precision)) if values else None


def wiki_url(dewiki: str, enwiki: str, qid: str) -> str:
    """Wikipedia deutsch, sonst englisch, sonst die Wikidata-Seite."""
    return dewiki or enwiki or f"https://www.wikidata.org/wiki/{qid}"


@dataclass
class _Item:
    """Gesammelte Zeilen eines Items bzw. Statements (SPARQL liefert Kreuzprodukte)."""

    qid: str
    label: str = ""
    description: str = ""
    dewiki: str = ""
    enwiki: str = ""
    types: list[str] = field(default_factory=list)
    dates: dict[str, set] = field(default_factory=lambda: defaultdict(set))
    extra: dict[str, str] = field(default_factory=dict)

    def add_row(self, row: dict, date_cols: list[str], label_key: str = "itemLabel",
                desc_key: str = "itemDescription") -> None:
        self.label = self.label or _v(row, label_key)
        self.description = self.description or _v(row, desc_key)
        self.dewiki = self.dewiki or _v(row, "dewiki")
        self.enwiki = self.enwiki or _v(row, "enwiki")
        t = _v(row, "typeLabel")
        if t and t not in self.types:
            self.types.append(t)
        for col in date_cols:
            d = _date(row, col, col + "p")
            if d:
                self.dates[col].add(d)

    def entry_kwargs(self) -> dict:
        return dict(
            qid=self.qid,
            label=self.label or self.qid,
            description=self.description,
            wiki_url=wiki_url(self.dewiki, self.enwiki, self.qid),
            wikidata_url=f"https://www.wikidata.org/wiki/{self.qid}",
            type_label=", ".join(self.types[:3]),
            has_wikipedia=bool(self.dewiki or self.enwiki),
        )


def _collect(rows: list[dict], key: str, date_cols: list[str], item_key: str = "item") -> dict[str, _Item]:
    items: dict[str, _Item] = {}
    for row in rows:
        k = _v(row, key)
        if not k:
            continue
        it = items.get(k)
        if it is None:
            it = items[k] = _Item(qid=_qid(_v(row, item_key)))
        it.add_row(row, date_cols)
        for extra in ("prop", "source"):
            if _v(row, extra):
                it.extra.setdefault(extra, _v(row, extra))
    return items


def _stats(rows: list[dict], units: dict[str, _Item]) -> CategoryStats:
    prec: dict[int, int] = defaultdict(int)
    dated = 0
    for it in units.values():
        values = [d for ds in it.dates.values() for d in ds]
        if values:
            dated += 1
        for d in values:
            prec[d.precision] += 1
    return CategoryStats(rows=len(rows), found=len(units), dated=dated, precisions=dict(sorted(prec.items())))


# --------------------------------------------------------------------------------------
# Parser je Kategorie
# --------------------------------------------------------------------------------------


def parse_stammdaten(rows: list[dict], qid: str) -> tuple[CityInfo, list[Entry], CategoryStats]:
    city = CityInfo(qid=qid, label=qid)
    entries: list[Entry] = []
    admin: list[str] = []
    dates: dict[str, list[DateValue]] = defaultdict(list)
    history_rank = 2
    for row in rows:
        f = _v(row, "field")
        value = _v(row, "value")
        if f == "self":
            city.label = _v(row, "valueLabel") or qid
            city.description = _v(row, "valueDescription")
            city.wiki_url = _v(row, "dewiki") or _v(row, "enwiki")
        elif f == "P17":
            city.country_label = city.country_label or _v(row, "valueLabel")
        elif f == "P131":
            label = _v(row, "valueLabel")
            if label and label not in admin:
                admin.append(label)
        elif f == "P18" and not city.image_file:
            city.image_file = unquote(value.rsplit("Special:FilePath/", 1)[-1])
        elif f == "P373":
            city.commons_category = city.commons_category or value
        elif f == "P625" and city.coord is None:
            m = re.search(r"Point\(\s*([-\d.]+)\s+([-\d.]+)\s*\)", value, re.I)
            if m:
                city.coord = (float(m.group(2)), float(m.group(1)))
        elif f == "P2184":
            # Mehrere Werte möglich (Mainz: "Geschichte der Stadt Mainz", "timeline of Mainz"):
            # deutscher Artikel vor englischem.
            for rank, url in ((0, _v(row, "dewiki")), (1, _v(row, "enwiki"))):
                if url and rank < history_rank:
                    history_rank = rank
                    city.history_url = url
                    city.history_label = _v(row, "valueLabel") or f"Geschichte von {city.label}"
                    break
        elif f in ("P571", "P1249"):
            d = _date(row, "time", "prec")
            if d:
                dates[f].append(d)
    city.admin_labels = admin
    if not city.history_url and city.wiki_url.startswith("https://de.wikipedia.org/"):
        # Kein Item "Geschichte von X" (P2184): Abschnitt "Geschichte" im Stadtartikel.
        city.history_url = city.wiki_url + "#Geschichte"
        city.history_label = f"Geschichte (Abschnitt im Wikipedia-Artikel „{city.label}“)"
    names = {"P571": "Gründung", "P1249": "Ersterwähnung"}
    for prop, values in dates.items():
        d = _earliest(values)
        e = make_entry(
            id=f"stadt:{prop}:{qid}", label=f"{names[prop]} von {city.label}",
            description=f"{names[prop]} ({prop}) laut Wikidata", kind="stadt", group="ereignisse",
            point=d, qid=qid, wiki_url=city.wiki_url or city.wikidata_url,
            wikidata_url=city.wikidata_url, has_wikipedia=bool(city.wiki_url),
        )
        if e:
            entries.append(e)
    stats = CategoryStats(
        rows=len(rows), found=len({_v(r, "field") for r in rows}),
        dated=len(dates), precisions={},
    )
    for values in dates.values():
        for d in values:
            stats.precisions[d.precision] = stats.precisions.get(d.precision, 0) + 1
    return city, entries, stats


def parse_ereignisse_an(rows: list[dict]) -> tuple[list[Entry], CategoryStats]:
    """P793 an der Stadt. Qualifikator-Daten haben Vorrang vor Daten am Ereignis-Item."""
    cols = ["q585", "q580", "q582", "i585", "i580", "i582", "i571"]
    items = _collect(rows, "stmt", cols)
    entries = []
    for stmt, it in items.items():
        d = it.dates
        if d["q585"] or d["q580"] or d["q582"]:
            point, start, end = _earliest(d["q585"]), _earliest(d["q580"]), _latest(d["q582"])
        else:
            point = _earliest(d["i585"]) or (None if d["i580"] else _earliest(d["i571"]))
            start, end = _earliest(d["i580"]), _latest(d["i582"])
        if point and not (start and end):
            start = end = None  # Zeitpunkt bevorzugen, wenn kein vollständiges Intervall
        e = make_entry(
            id=f"ereignis_an:{_stmt_id(stmt)}", kind="ereignis_an", group="ereignisse",
            point=point, start=start, end=end, **it.entry_kwargs(),
        )
        if e:
            entries.append(e)
    return entries, _stats(rows, items)


def parse_ereignisse_in(rows: list[dict]) -> tuple[list[Entry], CategoryStats]:
    items = _collect(rows, "item", ["p585", "p580", "p582"])
    entries = []
    for key, it in items.items():
        d = it.dates
        point, start, end = _earliest(d["p585"]), _earliest(d["p580"]), _latest(d["p582"])
        if point and not (start and end):
            start = end = None
        e = make_entry(
            id=f"ereignis_in:{it.qid}", kind="ereignis_in", group="ereignisse",
            point=point, start=start, end=end, **it.entry_kwargs(),
        )
        if e:
            entries.append(e)
    return entries, _stats(rows, items)


def parse_bauwerke(rows: list[dict]) -> tuple[list[Entry], CategoryStats]:
    """Bauwerke/Institutionen als Intervall P571 bis P576 bzw. bis heute."""
    items = _collect(rows, "item", ["p571", "p576"])
    entries = []
    for key, it in items.items():
        start, end = _earliest(it.dates["p571"]), _latest(it.dates["p576"])
        e = make_entry(
            id=f"bauwerk:{it.qid}", kind="bauwerk", group="bauwerke",
            start=start, end=end, open_end=True, **it.entry_kwargs(),
        )
        if e:
            entries.append(e)
    return entries, _stats(rows, items)


_ZUGEHOERIGKEIT_PREFIX = {"P131": "", "P17": "Staat: ", "P1376": "Hauptstadt von ", "P36": "Hauptstadt von "}


def parse_zugehoerigkeit(rows: list[dict]) -> tuple[list[Entry], CategoryStats]:
    """Zugehörigkeit nur mit mindestens einem Datum; ohne Ende bis heute."""
    items = _collect(rows, "stmt", ["start", "end"])
    entries = []
    for stmt, it in items.items():
        start, end = _earliest(it.dates["start"]), _latest(it.dates["end"])
        if not start and not end:
            continue
        kw = it.entry_kwargs()
        kw["label"] = _ZUGEHOERIGKEIT_PREFIX.get(it.extra.get("prop", ""), "") + kw["label"]
        e = make_entry(
            id=f"zugehoerigkeit:{_stmt_id(stmt)}", kind="zugehoerigkeit", group="zugehoerigkeit",
            start=start, end=end, open_end=True, **kw,
        )
        if e:
            entries.append(e)
    return entries, _stats(rows, items)


def parse_buergermeister(rows: list[dict]) -> tuple[list[Entry], CategoryStats]:
    items = _collect(rows, "stmt", ["start", "end"])
    entries = []
    for stmt, it in items.items():
        start, end = _earliest(it.dates["start"]), _latest(it.dates["end"])
        if not start and not end:
            continue
        e = make_entry(
            id=f"buergermeister:{_stmt_id(stmt)}", kind="buergermeister", group="buergermeister",
            start=start, end=end, open_end=True, **it.entry_kwargs(),
        )
        if e:
            entries.append(e)
    return entries, _stats(rows, items)


def parse_einwohner(rows: list[dict]) -> tuple[list[tuple[float, int, str]], CategoryStats]:
    """Einwohnerzahlen als (Jahr mit Bruchteil, Wert, Datumsanzeige), je Stichtag einmal."""
    by_date: dict[str, tuple[float, int, str]] = {}
    prec: dict[int, int] = defaultdict(int)
    for row in rows:
        d = _date(row, "time", "prec")
        raw = _v(row, "value")
        if not d or not raw:
            continue
        try:
            value = int(round(float(raw)))
        except ValueError:
            continue
        start, _end, label = d.interval()
        prec[d.precision] += 1
        by_date.setdefault(start, (iso_to_year(start), value, label))
    stats = CategoryStats(rows=len(rows), found=len({_v(r, "stmt") for r in rows}),
                          dated=len(by_date), precisions=dict(sorted(prec.items())))
    return sorted(by_date.values()), stats


def _stmt_id(uri: str) -> str:
    return uri.rsplit("/", 1)[-1]


# --------------------------------------------------------------------------------------
# Stadtsuche
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class City:
    qid: str
    label: str
    description: str
    country_qid: str
    country_label: str
    admin_label: str

    @property
    def display(self) -> str:
        parts = [self.label]
        if self.description:
            parts.append(f"– {self.description}")
        where = ", ".join(p for p in (self.admin_label, self.country_label) if p)
        if where:
            parts.append(f"({where})")
        parts.append(f"[{self.qid}]")
        return " ".join(parts)


def parse_search(rows: list[dict], order: list[str], hits: dict[str, dict] | None = None) -> list[City]:
    """Treffer der Filterabfrage in der Reihenfolge von ``order`` (wbsearchentities)."""
    hits = hits or {}
    found: dict[str, dict] = {}
    for row in rows:
        q = _qid(_v(row, "item"))
        f = found.setdefault(q, {"admin": [], "row": row})
        a = _v(row, "adminLabel")
        if a and a not in f["admin"]:
            f["admin"].append(a)
    cities = []
    for q in order:
        if q not in found:
            continue
        row = found[q]["row"]
        hit = hits.get(q, {})
        cities.append(City(
            qid=q,
            label=_v(row, "itemLabel") or hit.get("label") or q,
            description=_v(row, "itemDescription") or hit.get("description", ""),
            country_qid=_qid(_v(row, "country")),
            country_label=_v(row, "countryLabel"),
            admin_label=", ".join(found[q]["admin"]),
        ))
    return cities


def search_cities(text: str, client: WikidataClient | None = None) -> list[City]:
    """Sucht Städte/Siedlungen in Deutschland oder Österreich.

    Freitext geht an ``wbsearchentities`` (de, 20 Treffer), die Treffer werden per SPARQL
    auf P17 ∈ {Deutschland, Österreich} und P31/P279* menschliche Siedlung gefiltert.
    Eine QID (z. B. ``Q4122``) wird direkt geprüft.
    """
    text = (text or "").strip()
    if not text:
        return []
    client = client or WikidataClient()
    hits: dict[str, dict] = {}
    if QID_RE.match(text):
        order = [text.upper()]
    else:
        for hit in client.search_entities(text, limit=20):
            if QID_RE.match(hit.get("id", "")):
                hits.setdefault(hit["id"], hit)
        order = list(hits)
    if not order:
        return []
    values = " ".join(f"wd:{q}" for q in order)
    result = client.sparql(load_query("suche", values=values))
    return parse_search(result.rows, order, hits)


# --------------------------------------------------------------------------------------
# Zeitstrahl zusammenbauen
# --------------------------------------------------------------------------------------


def build_timeline(qid: str, results: dict[str, SparqlResult], errors: dict[str, str] | None = None) -> Timeline:
    """Setzt den Zeitstrahl aus den Rohdaten der Kategorien zusammen (offline testbar)."""
    errors = dict(errors or {})
    rows = {name: res.rows for name, res in results.items()}
    city, city_entries, st_stats = parse_stammdaten(rows.get("stammdaten", []), qid)
    stats = {"stammdaten": st_stats} if "stammdaten" in rows else {}
    entries: list[Entry] = list(city_entries)
    parsers = {
        "ereignisse_an": parse_ereignisse_an,
        "ereignisse_in": parse_ereignisse_in,
        "bauwerke": parse_bauwerke,
        "zugehoerigkeit": parse_zugehoerigkeit,
        "buergermeister": parse_buergermeister,
    }
    for name, parser in parsers.items():
        if name not in rows:
            continue
        try:
            found, stats[name] = parser(rows[name])
        except Exception as e:  # Parsing-Fehler einer Kategorie darf nicht alles stoppen
            errors[name] = f"Antwort nicht auswertbar ({e.__class__.__name__}: {e})"
            continue
        entries.extend(found)
    population: list = []
    if "einwohner" in rows:
        population, stats["einwohner"] = parse_einwohner(rows["einwohner"])
    return Timeline(
        city=city,
        entries=merge_duplicates(entries),
        population=population,
        errors=errors,
        stats=stats,
        sources={name: res.endpoint for name, res in results.items()},
    )


def get_timeline(
    qid: str,
    client: WikidataClient | None = None,
    fetch: Callable[[str, str], SparqlResult] | None = None,
) -> Timeline:
    """Lädt alle Kategorien für ``qid`` und baut den Zeitstrahl.

    ``fetch(qid, name)`` kann ersetzt werden (die App übergibt eine gecachte Variante).
    Fehler einer Kategorie landen in ``Timeline.errors``, die übrigen werden trotzdem geladen.
    """
    if not QID_RE.match(qid or ""):
        raise ValueError(f"Ungültige QID: {qid!r}")
    qid = qid.upper()
    if fetch is None:
        client = client or WikidataClient()

        def fetch(q: str, name: str) -> SparqlResult:
            return fetch_category(q, name, client)

    results: dict[str, SparqlResult] = {}
    errors: dict[str, str] = {}
    for name in CATEGORIES:
        try:
            results[name] = fetch(qid, name)
        except WikidataError as e:
            errors[name] = str(e)
    return build_timeline(qid, results, errors)
