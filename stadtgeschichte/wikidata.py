"""Wikidata-Zugriff: SPARQL, Stadtsuche, HTTP und Parsing der Abfrageergebnisse.

Ohne Streamlit-Abhängigkeit. Die App cacht ``fetch_category`` und ``search_cities``
mit ``st.cache_data``; die Parser (``parse_*``) sind reine Funktionen und werden
offline gegen gespeicherte JSON-Antworten getestet.
"""

from __future__ import annotations

import dataclasses
import email.utils
import logging
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import quote, unquote, urlparse

import requests

from . import __version__
from .felder import FIELD_GROUPS, OCCUPATION_ROOTS, TYPE_ROOTS, parse_fields
from .i18n import LANGUAGE_ORDER, capitalize, get_lang, tr
from .timeline import (
    CategoryStats,
    CityInfo,
    PRECISION_YEAR,
    DateValue,
    Entry,
    Timeline,
    iso_to_year,
    make_entry,
    merge_duplicates,
    year_label,
)

log = logging.getLogger(__name__)

QUERY_DIR = Path(__file__).parent / "queries"
WDQS = "https://query.wikidata.org/sparql"
QLEVER = "https://qlever.dev/api/wikidata"
API = "https://www.wikidata.org/w/api.php"
ENTITY = "http://www.wikidata.org/entity/"
# Platzhalter, solange in .streamlit/secrets.toml kein [wikidata] contact steht
PLACEHOLDER_CONTACT = "https://example.org/stadtgeschichte-kontakt"

# Erlaubte Länder (P17, bester Rang, ohne Enddatum) mit Namen für die Oberfläche.
# Mit Artikel, wo das Deutsche ihn verlangt ("in der Türkei").
COUNTRIES: dict[str, str] = {"Q183": "Deutschland", "Q40": "Österreich", "Q43": "der Türkei"}
# Die Deutsche Digitale Bibliothek lohnt als Suche nur für diese Länder; direkte DDB-Einträge
# (P13049/P13081) werden immer gezeigt.
DDB_COUNTRIES = {"Q183", "Q40"}


def countries_phrase(countries=None, conj: str = "oder") -> str:
    """"Deutschland, Österreich oder der Türkei" für Texte wie "… in {phrase}"."""
    names = [tr(COUNTRIES.get(q, q)) for q in (countries or COUNTRIES)]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" {tr(conj)} " + names[-1]
QID_RE = re.compile(r"^[Qq][1-9]\d*$")

# Abfragen (Dateiname ohne .rq) mit deutschem Titel, in Ladereihenfolge.
CATEGORIES: dict[str, str] = {
    "stammdaten": "Stammdaten",
    "zugehoerigkeit": "Zugehörigkeit",
    "buergermeister": "Bürgermeister",
    "personen": "Personen",
    "ereignisse_an": "Ereignisse an der Stadt (P793)",
    "ereignisse_in": "Ereignisse in der Stadt",
    "sport": "Sportereignisse",
    "bauwerke": "Bauwerke & Institutionen",
    "einwohner": "Einwohner",
}
# Nur auf Anfrage geladen (in der App per Sidebar), um die normale Ladezeit zu senken.
OPTIONAL_CATEGORIES = ("buergermeister", "sport")
# Kategorien, die eine gemeinsame Abfragedatei mit Zusatz-Platzhaltern nutzen
_QUERY_FILES = {
    "ereignisse_in": ("ereignisse_in", {"sportfilter": "MINUS { ?item wdt:P641 ?anySport . }"}),
    "sport": ("ereignisse_in", {"sportfilter": "?item wdt:P641 ?anySport ."}),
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
    contact: str = PLACEHOLDER_CONTACT
    sparql_endpoints: tuple[str, ...] = (WDQS, QLEVER)
    countries: tuple[str, ...] = tuple(COUNTRIES)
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
        if data.get("countries"):
            cfg.countries = tuple(str(q).upper() for q in data["countries"] if QID_RE.match(str(q)))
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
        return tr("QLever-Spiegel von Wikidata (Uni Freiburg)")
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
        if self.config.contact == PLACEHOLDER_CONTACT:
            # Wikimedia verlangt eine echte Kontaktangabe im User-Agent
            # (https://meta.wikimedia.org/wiki/User-Agent_policy); sonst drohen Sperren.
            log.warning("User-Agent ohne Kontakt: in .streamlit/secrets.toml unter [wikidata] "
                        "'contact' eine URL oder E-Mail eintragen (auf Streamlit Cloud: Secrets).")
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
                raise WikidataError(
                    tr("Zeitüberschreitung nach {seconds} s", seconds=f"{self.config.timeout:.0f}")) from None
            except requests.RequestException as e:
                log.warning("%s %s: %s", method, url, e.__class__.__name__)
                raise WikidataError(tr("Netzwerkfehler: {error}", error=e.__class__.__name__)) from None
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
                raise WikidataError(tr("Antwort ist kein gültiges JSON")) from None
        raise WikidataError(tr("Zu viele Anfragen"))  # pragma: no cover

    def sparql(self, query: str, prefer: str = "") -> SparqlResult:
        """Führt eine Abfrage aus; probiert die konfigurierten Endpunkte der Reihe nach.

        ``prefer``: dieser Endpunkt kommt zuerst, sofern er konfiguriert ist.
        """
        problems = []
        for endpoint in sorted(self.config.sparql_endpoints, key=lambda e: e != prefer):
            name = endpoint_name(endpoint)
            remaining = self._blocked_until.get(endpoint, 0.0) - time.time()
            if remaining > 0:
                problems.append(tr("{name}: drosselt, nächster Versuch in {seconds} s",
                                   name=name, seconds=f"{remaining:.0f}"))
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
        raise WikidataError("; ".join(problems) or tr("Kein SPARQL-Endpunkt konfiguriert"))

    def search_entities(self, text: str, limit: int = 20) -> list[dict]:
        params = {
            "action": "wbsearchentities", "search": text, "language": get_lang(), "uselang": get_lang(),
            "type": "item", "limit": limit, "format": "json",
        }
        try:
            data = self._request_json("GET", self.config.api_url, params=params)
        except _Blocked as b:
            raise WikidataError(tr("Wikidata-Suche: {error}", error=b)) from None
        if "error" in data:
            raise WikidataError(tr("Wikidata-Suche: {error}", error=data["error"].get("info", tr("Fehler"))))
        return data.get("search", [])


# --------------------------------------------------------------------------------------
# Abfragen laden
# --------------------------------------------------------------------------------------


_COALESCE_RE = re.compile(r"COALESCE\(([^()]*)\)")
_LANG_VAR_RE = re.compile(r"\?\w+_(de|mul|en|tr)")


def localize_query(text: str) -> str:
    """Ordnet in ``COALESCE(?l_de, ?l_mul, …)`` die Sprachen nach der aktuellen Sprache.

    Die Abfragen sind für Deutsch geschrieben. Sonst steht die gewählte Sprache vorn,
    gefolgt von "mul" (sprachübergreifender Name) und den übrigen. Andere Argumente
    (z. B. ``""``) bleiben am Ende.
    """
    if get_lang() == "de":
        return text
    first, *rest = LANGUAGE_ORDER[get_lang()]
    order = (first, "mul", *rest)

    def reorder(match: re.Match) -> str:
        args = [a.strip() for a in match.group(1).split(",")]

        def rank(arg: str) -> int:
            var = _LANG_VAR_RE.fullmatch(arg)
            return order.index(var.group(1)) if var else len(order)

        return f"COALESCE({', '.join(sorted(args, key=rank))})"

    return _COALESCE_RE.sub(reorder, text)


def load_query(name: str, **params: str) -> str:
    """Lädt ``queries/<name>.rq``, setzt Platzhalter wie ``{qid}`` ein, stellt Präfixe voran."""
    for key, value in params.items():
        if key == "qid" and not QID_RE.match(value):
            raise ValueError(f"Ungültige QID: {value!r}")
    text = localize_query((QUERY_DIR / f"{name}.rq").read_text(encoding="utf-8"))
    for key, value in params.items():
        text = text.replace("{" + key + "}", value)
    return (QUERY_DIR / "_prefixes.rq").read_text(encoding="utf-8") + text


def fetch_category(qid: str, name: str, client: WikidataClient | None = None) -> SparqlResult:
    """Rohdaten einer Kategorie (eine SPARQL-Abfrage) für die Stadt ``qid``."""
    if name not in CATEGORIES:
        raise ValueError(f"Unbekannte Kategorie: {name}")
    client = client or WikidataClient()
    file, params = _QUERY_FILES.get(name, (name, {}))
    return client.sparql(load_query(file, qid=qid.upper(), **params))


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


def pick_article(dewiki: str, enwiki: str, trwiki: str = "") -> str:
    """Wikipedia-Artikel in der aktuellen Sprache, sonst in der nächsten vorhandenen, sonst ""."""
    urls = {"de": dewiki, "en": enwiki, "tr": trwiki}
    return next((urls[lang] for lang in LANGUAGE_ORDER[get_lang()] if urls[lang]), "")


def wiki_url(dewiki: str, enwiki: str, qid: str, trwiki: str = "") -> str:
    """Wikipedia-Artikel (Deutsch: de, en, tr), sonst die Wikidata-Seite."""
    return pick_article(dewiki, enwiki, trwiki) or f"https://www.wikidata.org/wiki/{qid}"


EUROPEANA_ENTITY = "https://data.europeana.eu/"  # Formatter-URL von P7704
EUROPEANA_SEARCH = "https://www.europeana.eu/{lang}/search?query="  # kein Türkisch bei Europeana
DDB = "https://www.deutsche-digitale-bibliothek.de"
DDB_SEARCH = DDB + "/searchresults?query="


def archive_links(
    label: str,
    *,
    context: str = "",
    europeana: str = "",
    ddb_person: str = "",
    ddb_org: str = "",
    search: bool = True,
) -> tuple[tuple[str, str], ...]:
    """Links zu Europeana und Deutscher Digitaler Bibliothek.

    Direkte Links nur, wenn Wikidata die ID kennt (Formatter-URLs der Properties):
    P7704 -> ``data.europeana.eu/<id>``, P13049 -> ``/person/gnd/<id>``,
    P13081 -> ``/organization/<id>``. Sonst (mit ``search``) eine Volltextsuche nach dem
    Namen in Anführungszeichen, bei Bauwerken ergänzt um den Ortsnamen (``context``).
    Namen sind "Europeana"/"DDB" für direkte Links und "Europeana-Suche"/"DDB-Suche".
    """
    links: list[tuple[str, str]] = []
    query = f'"{label}"' + (f" {context}" if context and context not in label else "")
    searchable = search and label and not QID_RE.match(label)
    if europeana and re.fullmatch(r"[a-z]+(/[A-Za-z0-9_-]+)+", europeana):
        links.append(("Europeana", EUROPEANA_ENTITY + europeana))
    elif searchable:
        search_url = EUROPEANA_SEARCH.format(lang="de" if get_lang() == "de" else "en")
        links.append(("Europeana-Suche", search_url + quote(query)))
    if ddb_org and re.fullmatch(r"[A-Z0-9]+", ddb_org):
        links.append(("DDB", f"{DDB}/organization/{ddb_org}"))
    elif ddb_person and re.fullmatch(r"[0-9X-]+", ddb_person, re.I):
        links.append(("DDB", f"{DDB}/person/gnd/{ddb_person}"))
    elif searchable:
        links.append(("DDB-Suche", DDB_SEARCH + quote(query)))
    return tuple(links)


@dataclass
class _Item:
    """Gesammelte Zeilen eines Items bzw. Statements (SPARQL liefert Kreuzprodukte)."""

    qid: str
    label: str = ""
    description: str = ""
    dewiki: str = ""
    enwiki: str = ""
    trwiki: str = ""
    types: list[str] = field(default_factory=list)
    dates: dict[str, set] = field(default_factory=lambda: defaultdict(set))
    extra: dict[str, str] = field(default_factory=dict)

    def add_row(self, row: dict, date_cols: list[str], label_key: str = "itemLabel",
                desc_key: str = "itemDescription") -> None:
        self.label = self.label or _v(row, label_key)
        self.description = self.description or _v(row, desc_key)
        self.dewiki = self.dewiki or _v(row, "dewiki")
        self.enwiki = self.enwiki or _v(row, "enwiki")
        self.trwiki = self.trwiki or _v(row, "trwiki")
        t = _v(row, "typeLabel")
        if t and t not in self.types:
            self.types.append(t)
        for col in date_cols:
            d = _date(row, col, col + "p")
            if d:
                self.dates[col].add(d)
        for col in ("europeana", "ddbPerson", "ddbOrg"):
            if _v(row, col):
                self.extra.setdefault(col, _v(row, col))

    def archive_links(self, context: str = "") -> tuple[tuple[str, str], ...]:
        return archive_links(
            self.label or self.qid, context=context, europeana=self.extra.get("europeana", ""),
            ddb_person=self.extra.get("ddbPerson", ""), ddb_org=self.extra.get("ddbOrg", ""),
        )

    def entry_kwargs(self) -> dict:
        return dict(
            qid=self.qid,
            label=self.label or self.qid,
            description=self.description,
            wiki_url=wiki_url(self.dewiki, self.enwiki, self.qid, self.trwiki),
            wikidata_url=f"https://www.wikidata.org/wiki/{self.qid}",
            type_label=", ".join(self.types[:3]),
            has_wikipedia=bool(self.dewiki or self.enwiki or self.trwiki),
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


_HISTORY_ANCHORS = {"de": "Geschichte", "en": "History", "tr": "Tarihçe"}


def parse_stammdaten(rows: list[dict], qid: str) -> tuple[CityInfo, list[Entry], CategoryStats]:
    city = CityInfo(qid=qid, label=qid)
    entries: list[Entry] = []
    admin: list[str] = []
    dates: dict[str, list[DateValue]] = defaultdict(list)
    history_rank = 3
    self_ids: dict[str, str] = {}
    for row in rows:
        f = _v(row, "field")
        value = _v(row, "value")
        if f == "self":
            city.label = _v(row, "valueLabel") or qid
            city.description = _v(row, "valueDescription")
            city.wiki_url = pick_article(_v(row, "dewiki"), _v(row, "enwiki"), _v(row, "trwiki"))
            for col in ("europeana", "ddbPerson", "ddbOrg"):
                if _v(row, col):
                    self_ids.setdefault(col, _v(row, col))
        elif f == "P17":
            if not city.country_qid or _qid(value) in COUNTRIES:
                city.country_qid = _qid(value)
                city.country_label = _v(row, "valueLabel")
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
            # Artikel in der aktuellen Sprache zuerst.
            for rank, lang in enumerate(LANGUAGE_ORDER[get_lang()]):
                url = _v(row, f"{lang}wiki")
                if url and rank < history_rank:
                    history_rank = rank
                    city.history_url = url
                    city.history_label = _v(row, "valueLabel") or tr("Geschichte von {city}", city=city.label)
                    break
        elif f in ("P571", "P1249"):
            d = _date(row, "time", "prec")
            if d:
                dates[f].append(d)
    city.admin_labels = admin
    if city.label != qid:
        city.links = archive_links(
            city.label, europeana=self_ids.get("europeana", ""),
            ddb_person=self_ids.get("ddbPerson", ""), ddb_org=self_ids.get("ddbOrg", ""),
        )
    if not city.history_url and city.wiki_url.startswith(f"https://{get_lang()}.wikipedia.org/"):
        # Kein Item "Geschichte von X" (P2184): Abschnitt "Geschichte" im Stadtartikel.
        city.history_url = city.wiki_url + "#" + quote(_HISTORY_ANCHORS[get_lang()])
        city.history_label = tr("Geschichte (Abschnitt im Wikipedia-Artikel „{city}“)", city=city.label)
    names = {"P571": tr("Gründung"), "P1249": tr("Ersterwähnung")}
    for prop, values in dates.items():
        d = _earliest(values)
        e = make_entry(
            id=f"stadt:{prop}:{qid}", label=tr("{event} von {city}", event=names[prop], city=city.label),
            description=tr("{event} ({prop}) laut Wikidata", event=names[prop], prop=prop),
            kind="stadt", group="ereignisse",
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


_YEAR_RE = re.compile(r"\b(1[0-9]{3}|20[0-9]{2})\b")


def series_stem(label: str) -> str:
    """Serienname aus dem Namen einer Ausgabe: der Text vor der Jahreszahl.

    "Braunschweig Women’s Open 2009" -> "Braunschweig Women’s Open",
    "Deutsche Badmintonmeisterschaft 1980 – Herreneinzel" -> "Deutsche Badmintonmeisterschaft",
    "2009 Braunschweig Open" -> "Braunschweig Open". Ohne Jahreszahl: "".
    """
    m = _YEAR_RE.search(label or "")
    if not m:
        return ""
    before = label[:m.start()].strip(" ,–-:(")
    if before:
        return before
    return re.split(r"\s[–-]\s", label[m.end():].strip(" ,–-:)"))[0].strip()


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("’", "'").replace("`", "'")).casefold().strip()


def series_candidates(rows: list[dict], limit: int = 200) -> list[str]:
    """QIDs, die als Serie von Sportereignissen in Frage kommen (P31-Typen, P179/P3450)."""
    out: dict[str, None] = {}
    for row in rows:
        if not _v(row, "sport"):
            continue
        for col in ("series", "type"):
            q = _qid(_v(row, col))
            if QID_RE.match(q):
                out.setdefault(q.upper())
    return list(out)[:limit]


def fetch_series(qids: list[str], client: WikidataClient | None = None) -> SparqlResult:
    qids = [q for q in qids if QID_RE.match(q)]
    if not qids:
        return SparqlResult(rows=[], endpoint="")
    client = client or WikidataClient()
    return client.sparql(load_query("serien", values=" ".join(f"wd:{q}" for q in qids)))


def person_candidates(results: dict[str, SparqlResult]) -> list[str]:
    """QIDs aller geladenen Personen (Stadt und Vorgängersiedlungen)."""
    return sorted({
        _qid(_v(row, "item"))
        for name, res in results.items() if name.split("@", 1)[0] == "personen"
        for row in res.rows if _v(row, "item")
    })


def fetch_athletes(qids: list[str], client: WikidataClient | None = None) -> SparqlResult:
    """Berufe der Personen unter ``qids``, die (auch) Sportler sind."""
    qids = [q for q in qids if QID_RE.match(q)]
    if not qids:
        return SparqlResult(rows=[], endpoint="")
    client = client or WikidataClient()
    return client.sparql(load_query("sportler", values=" ".join(f"wd:{q}" for q in qids)))


def athlete_qids(rows: list[dict]) -> set[str]:
    """Wer gilt als Sportler: ein Sportler-Beruf, und mindestens die Hälfte der Berufe
    gehört zum Sport (auch Trainer, Funktionäre).

    So bleibt z. B. ein Herzog, den Wikidata nebenbei als Schachspieler führt, bei den
    Personen, ein Fußballer, der später Trainer und Politiker war, zählt als Sportler.
    """
    jobs: dict[str, dict[str, bool]] = defaultdict(dict)
    athletes: set[str] = set()
    for row in rows:
        person = _qid(_v(row, "item"))
        jobs[person][_v(row, "occ")] = _v(row, "sport") in ("true", "1")
        if _v(row, "athlet") in ("true", "1"):
            athletes.add(person)
    return {q for q in athletes if 2 * sum(jobs[q].values()) >= len(jobs[q])}


# Kategorien, deren Items ein Fachgebiet bekommen (auch für Vorgängersiedlungen, "…@Q1")
FIELD_CATEGORIES = ("personen", "ereignisse_an", "ereignisse_in", "bauwerke", "bauwerke_bezirke")


def field_candidates(results: dict[str, SparqlResult]) -> list[str]:
    """QIDs aller geladenen Personen, Ereignisse und Bauwerke (ohne Sport, der steht fest)."""
    found = {
        _qid(_v(row, "item"))
        for name, res in results.items() if name.split("@", 1)[0] in FIELD_CATEGORIES
        for row in res.rows if _v(row, "item")
    }
    return sorted(q for q in found if QID_RE.match(q))


def fetch_fields(qids: list[str], client: WikidataClient | None = None) -> SparqlResult:
    """Berufe und Typen der Items, die zu einem Fachgebiet gehören (siehe ``felder.py``)."""
    qids = [q for q in qids if QID_RE.match(q)]
    if not qids:
        return SparqlResult(rows=[], endpoint="")
    client = client or WikidataClient()

    def pairs(roots: dict[str, str]) -> str:
        return " ".join(f'(wd:{q} "{tag}")' for q, tag in roots.items())

    query = load_query("felder", values=" ".join(f"wd:{q}" for q in qids),
                       berufe=pairs(OCCUPATION_ROOTS), typen=pairs(TYPE_ROOTS))
    # wie die Bezirke zuerst an QLever: viele Items mal P279* über viele Wurzelklassen
    return client.sparql(query, prefer=QLEVER)


MIN_SERIES_EDITIONS = 2


def parse_ereignisse_in(rows: list[dict], series_rows: list[dict] | None = None,
                        group: str = "ereignisse") -> tuple[list[Entry], CategoryStats]:
    """Ereignisse in der Stadt.

    Wiederkehrende Sportereignisse (Item mit Sport P641, mehrere Ausgaben mit gleichem
    Seriennamen vor der Jahreszahl) werden zu einem Balken von der ersten bis zur letzten
    Ausgabe zusammengefasst, statt jede Ausgabe einzeln einzutragen.
    """
    items = _collect(rows, "item", ["p585", "p580", "p582"])
    sporty = {_v(r, "item") for r in rows if _v(r, "sport")}
    entries = []
    series: dict[str, list[tuple[_Item, Entry]]] = defaultdict(list)
    for key, it in items.items():
        d = it.dates
        point, start, end = _earliest(d["p585"]), _earliest(d["p580"]), _latest(d["p582"])
        if point and not (start and end):
            start = end = None
        e = make_entry(
            id=f"ereignis_in:{it.qid}", kind="ereignis_in", group=group,
            point=point, start=start, end=end, **it.entry_kwargs(),
        )
        if not e:
            continue
        stem = series_stem(it.label) if key in sporty else ""
        if stem:
            series[_norm(stem)].append((it, e))
        else:
            entries.append(e)
    known = _series_info(series_rows or [])
    for norm, members in series.items():
        if len(members) < MIN_SERIES_EDITIONS:
            entries.extend(e for _, e in members)
            continue
        entries.append(_series_entry(members, known.get(norm), group))
    return entries, _stats(rows, items)


def _series_info(rows: list[dict]) -> dict[str, dict]:
    """Serien-Items nach normalisiertem Namen: qid, Label, Wikipedia."""
    out: dict[str, dict] = {}
    for row in rows:
        label = _v(row, "seriesLabel")
        if not label:
            continue
        info = out.setdefault(_norm(label), {"qid": _qid(_v(row, "series")), "label": label,
                                              "dewiki": "", "enwiki": "", "trwiki": ""})
        info["dewiki"] = info["dewiki"] or _v(row, "dewiki")
        info["enwiki"] = info["enwiki"] or _v(row, "enwiki")
        info["trwiki"] = info["trwiki"] or _v(row, "trwiki")
    return out


def _series_entry(members: list[tuple[_Item, Entry]], info: dict | None, group: str = "ereignisse") -> Entry:
    members = sorted(members, key=lambda m: m[1].start_year)
    first, last = members[0][1], max((m[1] for m in members), key=lambda e: e.end_year)
    years = sorted({int(e.start_year) for _, e in members})
    label = info["label"] if info else series_stem(members[0][0].label)
    if info:
        qid = info["qid"]
        url = wiki_url(info["dewiki"], info["enwiki"], qid, info["trwiki"])
        has_wp = bool(info["dewiki"] or info["enwiki"] or info["trwiki"])
    else:  # kein Serien-Item gefunden: Link zur jüngsten Ausgabe
        qid = last.qid
        url, has_wp = last.wiki_url, last.has_wikipedia
    # Ausgaben = verschiedene Jahre (Disziplinen wie "… 1980 – Herreneinzel" sind eigene Items)
    shown = ", ".join(year_label(y) for y in years[:15]) + (" …" if len(years) > 15 else "")
    items_note = tr("; {count} Einträge in Wikidata", count=len(members)) if len(members) != len(years) else ""
    if len(years) == 1:
        label = f"{label} {year_label(years[0])}"
    e = make_entry(
        id=f"serie:{qid}", kind="serie", group=group, qid=qid,
        label=label, description=tr("{count} Ausgabe(n): {years}", count=len(years), years=shown) + items_note,
        start=DateValue(first.start, PRECISION_YEAR), end=DateValue(last.end or last.start, PRECISION_YEAR),
        open_end=False, wiki_url=url, wikidata_url=f"https://www.wikidata.org/wiki/{qid}",
        type_label=tr("wiederkehrende Sportveranstaltung ({count} Ausgaben)", count=len(years)),
        has_wikipedia=has_wp,
    )
    assert e is not None
    return e


def parse_bauwerke(rows: list[dict], city_label: str = "") -> tuple[list[Entry], CategoryStats]:
    """Bauwerke/Institutionen als Intervall P571 bis P576 bzw. bis heute.

    ``city_label`` ergänzt die Europeana-/DDB-Suche (z. B. "Große Schule" Wolfenbüttel).
    """
    items = _collect(rows, "item", ["p571", "p576"])
    entries = []
    for key, it in items.items():
        start, end = _earliest(it.dates["p571"]), _latest(it.dates["p576"])
        e = make_entry(
            id=f"bauwerk:{it.qid}", kind="bauwerk", group="bauwerke",
            start=start, end=end, open_end=True, links=it.archive_links(city_label), **it.entry_kwargs(),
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
        kw["label"] = tr(_ZUGEHOERIGKEIT_PREFIX.get(it.extra.get("prop", ""), "")) + kw["label"]
        e = make_entry(
            id=f"zugehoerigkeit:{_stmt_id(stmt)}", kind="zugehoerigkeit", group="zugehoerigkeit",
            start=start, end=end, open_end=True, **kw,
        )
        if e:
            entries.append(e)
    return entries, _stats(rows, items)


def _pick(values: list[DateValue], latest: bool) -> DateValue:
    """Frühestes (bzw. spätestes) Datum; liegen mehrere innerhalb eines Jahres, das genaueste."""
    edge = max(v.year for v in values) if latest else min(v.year for v in values)
    near = [v for v in values if abs(v.year - edge) <= 1.0]
    return max(near, key=lambda v: (v.precision, v.year if latest else -v.year))


def parse_buergermeister(rows: list[dict]) -> tuple[list[Entry], CategoryStats]:
    """Bürgermeister mit Amtszeit, je Person zusammengeführt.

    Viele Städte (z. B. Izmir) pflegen dasselbe Amt doppelt: an der Stadt (P6) und an der
    Person (P39), oft mit leicht abweichenden Daten (April 1989 vs. 26. März 1989) oder als
    mehrere Teilabschnitte. Überlappende oder bis zu einem Jahr auseinanderliegende
    Amtszeiten derselben Person werden zu einer zusammengefasst; je Rand gilt das genaueste
    Datum. Getrennte Amtszeiten (1984–1989 und 1994–1999) bleiben getrennt.
    """
    items = _collect(rows, "stmt", ["start", "end"])
    by_person: dict[str, list[tuple[_Item, DateValue | None, DateValue | None]]] = defaultdict(list)
    for stmt, it in items.items():
        start, end = _earliest(it.dates["start"]), _latest(it.dates["end"])
        if start or end:
            by_person[it.qid].append((it, start, end))
    entries = []
    for person, terms in by_person.items():
        inf = float("inf")
        terms.sort(key=lambda t: (t[1] or t[2]).year)
        clusters: list[list] = []
        for term in terms:
            begin = (term[1] or term[2]).year
            if clusters:
                cur_end = max((t[2].year + 1.0 if t[2] else (inf if t[1] else 0)) for t in clusters[-1])
                if begin <= cur_end + 1.0:
                    clusters[-1].append(term)
                    continue
            clusters.append([term])
        for n, cluster in enumerate(clusters):
            starts = [t[1] for t in cluster if t[1]]
            ends = [t[2] for t in cluster if t[2]]
            ongoing = any(t[1] and not t[2] for t in cluster)
            start = _pick(starts, latest=False) if starts else None
            end = None if ongoing or not ends else _pick(ends, latest=True)
            it = cluster[0][0]
            e = make_entry(
                id=f"buergermeister:{person}:{n}", kind="buergermeister", group="buergermeister",
                start=start, end=end, open_end=True, links=it.archive_links(), **it.entry_kwargs(),
            )
            if e:
                entries.append(e)
    return entries, _stats(rows, items)


_PERSON_RELATIONS = {"born": "geboren hier", "died": "gestorben hier", "lived": "Wohnort", "worked": "Wirkungsort"}
LIVING_MAX_AGE = 110  # ohne Sterbedatum und jünger: lebt vermutlich noch -> "geb. …"


def parse_personen(rows: list[dict]) -> tuple[list[Entry], CategoryStats]:
    """Personen mit Bezug zur Stadt.

    Balken = Zeit in der Stadt, wenn Wohnsitz/Wirkungsort einen Zeitraum hat (P580/P582),
    sonst die Lebensdaten (P569–P570). Ohne Sterbedatum: bei Geburt vor höchstens
    ``LIVING_MAX_AGE`` Jahren bis heute ("geb. …"), sonst nur der Geburtszeitpunkt.
    Der Bezug (geboren hier, Wirkungsort …) steht im Typ.
    """
    import datetime as _dt

    items = _collect(rows, "item", ["birth", "death", "rstart", "rend", "wstart", "wend"])
    flags: dict[str, set[str]] = defaultdict(set)
    sitelinks: dict[str, int] = {}
    for row in rows:
        try:
            sitelinks[_v(row, "item")] = int(float(_v(row, "sitelinks") or 0))
        except ValueError:
            pass
        for f in _PERSON_RELATIONS:
            if _v(row, f):
                flags[_v(row, "item")].add(f)
    now = _dt.date.today().year
    entries = []
    for key, it in items.items():
        d = it.dates
        birth, death = _earliest(d["birth"]), _latest(d["death"])
        rel = [tr(_PERSON_RELATIONS[f]) for f in _PERSON_RELATIONS if f in flags[key]]
        kw = it.entry_kwargs()
        kw["type_label"] = ", ".join(rel)
        life = ""
        if birth or death:
            b = birth.interval()[2] if birth else "?"
            life = f"{b} – {death.interval()[2]}" if death else tr("geb. {date}", date=b)
        period_start = _earliest(d["wstart"] | d["rstart"])
        period_end = _latest(d["wend"] | d["rend"])
        if period_start or period_end:
            e = make_entry(id=f"person:{it.qid}", kind="person", group="personen",
                           start=period_start, end=period_end or death, open_end=not death,
                           links=it.archive_links(), **kw)
            if e and life:
                where = " / ".join(tr(_PERSON_RELATIONS[f]) for f in ("lived", "worked") if f in flags[key])
                period = (tr("{where} {date}", where=capitalize(where), date=e.date_label)
                          if where else e.date_label)
                e = dataclasses.replace(
                    e, date_label=tr("{period} (Lebensdaten {life})", period=period, life=life),
                )
        else:
            alive = birth is not None and death is None and birth.year > now - LIVING_MAX_AGE
            e = make_entry(id=f"person:{it.qid}", kind="person", group="personen",
                           start=birth, end=death, open_end=alive, links=it.archive_links(), **kw)
            if e and life:
                e = dataclasses.replace(e, date_label=life)
        if e:
            entries.append(dataclasses.replace(e, weight=sitelinks.get(key, 0)))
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
    """Sucht Städte/Siedlungen in den erlaubten Ländern (``Config.countries``).

    Freitext geht an ``wbsearchentities`` (de, 20 Treffer), die Treffer werden per SPARQL
    auf P17 ∈ erlaubte Länder (Standard: Deutschland, Österreich, Türkei) und P31/P279*
    menschliche Siedlung gefiltert.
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
    countries = " ".join(f"wd:{q}" for q in client.config.countries if QID_RE.match(q))
    result = client.sparql(load_query("suche", values=values, countries=countries))
    return parse_search(result.rows, order, hits)


# --------------------------------------------------------------------------------------
# Zeitstrahl zusammenbauen
# --------------------------------------------------------------------------------------


# --------------------------------------------------------------------------------------
# Stadtbezirke
# --------------------------------------------------------------------------------------
# Beide Abfragen gehen zuerst an QLever: Der Query Service brauchte für die Bezirksliste
# großer Städte 35–40 s und lief bei den Bauwerken in die Zeitüberschreitung (QLever: Sekunden).
#
# Die Bauwerke-Abfrage der Bezirke kostet auch auf QLever 10–20 s. Sie lohnt nur, wenn an der
# Stadt selbst (P131 = Stadt) wenige Bauwerke hängen, weil sie dort den Bezirken zugeordnet sind
# (Izmir 79, Göttingen 151, Ankara 181 -> jeweils 100–250 aus den Bezirken). Städte mit vielen
# eigenen Bauwerken gewinnen kaum etwas (Braunschweig 270 -> 5) oder haben den Zeitstrahl
# ohnehin voll (Berlin, München, Istanbul: Limit von 300 erreicht).
DISTRICT_SEARCH_BELOW = 200


def needs_district_search(bauwerke: SparqlResult | None) -> bool:
    """Bezirkssuche nur, wenn die Bauwerke der Stadt geladen sind und es wenige sind."""
    if bauwerke is None:
        return False
    return len({_v(r, "item") for r in bauwerke.rows}) < DISTRICT_SEARCH_BELOW


def fetch_districts(qid: str, client: WikidataClient | None = None) -> SparqlResult:
    """Stadtbezirke und Ortsteile von ``qid`` (siehe ``bezirke.rq``)."""
    client = client or WikidataClient()
    res = client.sparql(load_query("bezirke", qid=qid.upper()), prefer=QLEVER)
    city = qid.upper()
    rows = [{k: v for k, v in r.items() if _qid(v.get("value", "")).upper() != city} for r in res.rows]
    return SparqlResult(rows=rows, endpoint=res.endpoint)


def district_qids(rows: list[dict]) -> list[str]:
    """Sortierte QIDs der Bezirke und ihrer Teile (feste Reihenfolge, damit der Cache greift)."""
    found = {_qid(_v(r, key)).upper() for r in rows for key in ("top", "part")}
    return sorted((q for q in found if QID_RE.match(q)), key=lambda q: int(q[1:]))


def fetch_district_buildings(districts: list[str], client: WikidataClient | None = None) -> SparqlResult:
    """Bauwerke/Institutionen mit P131 = einer der Bezirke. Ohne Bezirke keine Abfrage."""
    districts = [q for q in districts if QID_RE.match(q)]
    if not districts:
        return SparqlResult(rows=[], endpoint="")
    client = client or WikidataClient()
    query = load_query("bauwerke_bezirke", values=" ".join(f"wd:{q}" for q in districts))
    return client.sparql(query, prefer=QLEVER)


# --------------------------------------------------------------------------------------
# Vorgängersiedlungen (antike Städte, Römerlager …)
# --------------------------------------------------------------------------------------

PREDECESSOR_CATEGORIES = ("ereignisse_an", "ereignisse_in", "bauwerke", "personen")
MAX_PREDECESSORS = 4
MAX_PREDECESSOR_DEPTH = 3


def fetch_predecessors(qid: str, client: WikidataClient | None = None) -> SparqlResult:
    """Vorgängersiedlungen von ``qid``, der Kette folgend (Istanbul -> Konstantinopel -> Byzantion).

    Höchstens ``MAX_PREDECESSOR_DEPTH`` Stufen und ``MAX_PREDECESSORS`` Vorgänger; Zyklen
    (A ersetzt B, B ersetzt A) werden über die Menge bereits gesehener Orte abgefangen.
    """
    client = client or WikidataClient()
    seen = {qid.upper()}
    frontier = [qid.upper()]
    rows: list[dict] = []
    endpoint = ""
    for _ in range(MAX_PREDECESSOR_DEPTH):
        if not frontier or len(seen) > MAX_PREDECESSORS:
            break
        res = client.sparql(load_query("vorgaenger", values=" ".join(f"wd:{q}" for q in frontier)))
        endpoint = res.endpoint
        level: dict[str, None] = {}
        for row in res.rows:
            pre = _qid(_v(row, "pre")).upper()
            if QID_RE.match(pre) and pre not in seen and len(seen) + len(level) <= MAX_PREDECESSORS:
                level.setdefault(pre)
        rows.extend(r for r in res.rows if _qid(_v(r, "pre")).upper() in level)
        seen.update(level)
        frontier = list(level)
    return SparqlResult(rows=rows, endpoint=endpoint)


def predecessor_qids(rows: list[dict]) -> list[str]:
    return list(dict.fromkeys(_qid(_v(r, "pre")).upper() for r in rows if _v(r, "pre")))


def parse_vorgaenger(rows: list[dict], city_label: str = ""):
    """Balken je Vorgängersiedlung (Gründung P571 bis Auflösung P576) und Kopfdaten.

    Rückgabe: (Einträge, [(qid, Label, Wikipedia-URL, Datumstext)], Statistik). Ohne Datum
    gibt es keinen Balken, der Vorgänger erscheint aber im Kopf, und seine Ereignisse,
    Bauwerke und Personen werden trotzdem geladen. Ohne Auflösungsdatum nur der Beginn
    (ein Vorgänger besteht nicht "bis heute").
    """
    rows = [{**r, "itemLabel": r.get("preLabel", {}), "itemDescription": r.get("preDescription", {})} for r in rows]
    items = _collect(rows, "pre", ["inc", "dis"], item_key="pre")
    entries, infos = [], []
    for key, it in items.items():
        start, end = _earliest(it.dates["inc"]), _latest(it.dates["dis"])
        kw = it.entry_kwargs()
        kw["type_label"] = (tr("Vorgängersiedlung von {city}", city=city_label) if city_label
                            else tr("Vorgängersiedlung"))
        e = make_entry(id=f"vorgaenger:{it.qid}", kind="vorgaenger", group="vorgaenger",
                       start=start, end=end, open_end=False, source=it.qid, **kw)
        if e:
            entries.append(e)
        infos.append((it.qid, kw["label"], kw["wiki_url"], e.date_label if e else ""))
    return entries, infos, _stats(rows, items)


def build_timeline(qid: str, results: dict[str, SparqlResult], errors: dict[str, str] | None = None) -> Timeline:
    """Setzt den Zeitstrahl aus den Rohdaten der Kategorien zusammen (offline testbar)."""
    errors = dict(errors or {})
    rows = {name: res.rows for name, res in results.items()}
    city, city_entries, st_stats = parse_stammdaten(rows.get("stammdaten", []), qid)
    stats = {"stammdaten": st_stats} if "stammdaten" in rows else {}
    entries: list[Entry] = list(city_entries)
    if "bauwerke_bezirke" in rows:
        # Zusammen mit den Bauwerken der Stadt auswerten (je Item ein Eintrag). Bezirke, die
        # selbst ein Gründungsdatum haben, sind keine Bauwerke.
        districts = set(district_qids(rows.get("bezirke", [])))
        rows["bauwerke"] = rows.get("bauwerke", []) + [
            r for r in rows["bauwerke_bezirke"] if _qid(_v(r, "item")) not in districts]
    parsers = {
        "ereignisse_an": parse_ereignisse_an,
        "ereignisse_in": parse_ereignisse_in,
        "sport": parse_ereignisse_in,
        "bauwerke": parse_bauwerke,
        "zugehoerigkeit": parse_zugehoerigkeit,
        "buergermeister": parse_buergermeister,
        "personen": parse_personen,
    }
    for name, parser in parsers.items():
        if name not in rows:
            continue
        try:
            if name == "bauwerke":
                found, stats[name] = parser(rows[name], city_label=city.label if city.label != qid else "")
            elif name == "ereignisse_in":
                found, stats[name] = parser(rows[name], rows.get("serien"))
            elif name == "sport":
                found, stats[name] = parser(rows[name], rows.get("serien"), group="sport")
            else:
                found, stats[name] = parser(rows[name])
        except Exception as e:  # Parsing-Fehler einer Kategorie darf nicht alles stoppen
            errors[name] = tr("Antwort nicht auswertbar ({error})", error=f"{e.__class__.__name__}: {e}")
            continue
        entries.extend(found)
    # Vorgängersiedlungen: eigener Balken je Vorgänger, dazu dessen Ereignisse, Bauwerke und
    # Personen. Einträge der Stadt selbst stehen vorn und gewinnen beim Zusammenführen.
    if "vorgaenger" in rows:
        pre_entries, pre_infos, stats["vorgaenger"] = parse_vorgaenger(rows["vorgaenger"], city.label)
        entries.extend(pre_entries)
        city.predecessors = [(q, label, url, dates) for q, label, url, dates in pre_infos]
        for pre_qid, pre_label, _url, _dates in pre_infos:
            for name in PREDECESSOR_CATEGORIES:
                key = f"{name}@{pre_qid}"
                if key not in rows:
                    continue
                try:
                    if name == "bauwerke":
                        found, _ = parse_bauwerke(rows[key], city_label=pre_label)
                    else:
                        found, _ = parsers[name](rows[key])
                except Exception as e:
                    errors[key] = tr("Antwort nicht auswertbar ({error})", error=f"{e.__class__.__name__}: {e}")
                    continue
                note = tr("Vorgänger: {name}", name=pre_label)
                entries.extend(
                    dataclasses.replace(e, source=pre_qid,
                                        type_label=f"{e.type_label} · {note}" if e.type_label else note)
                    for e in found
                )
    if "sportler" in rows:
        # Sportler stehen nicht bei den Personen, sondern mit den Sportereignissen in "sport".
        athletes = athlete_qids(rows["sportler"])
        entries = [
            dataclasses.replace(e, group="sport", type_label=" · ".join(x for x in (tr("Sportler"), e.type_label) if x))
            if e.kind == "person" and e.qid in athletes else e
            for e in entries
        ]
    # Fachgebiete: nach der Sportler-Zuordnung, denn die Sport-Spur hat ein festes Gebiet.
    # Der Stadt-Eintrag (Gründung) trägt die QID der Stadt und bleibt ohne.
    if "felder" in rows:
        fields = parse_fields(rows["felder"])

        def with_field(e: Entry) -> Entry:
            if e.group not in FIELD_GROUPS or e.kind == "stadt":
                return e
            best, everything = fields.get(e.qid, ("", ()))
            if e.group == "sport":
                best, everything = "kunstsport", ("kunstsport", *(f for f in everything if f != "kunstsport"))
            return dataclasses.replace(e, field=best, fields=everything)

        entries = [with_field(e) for e in entries]
    population: list = []
    if "einwohner" in rows:
        population, stats["einwohner"] = parse_einwohner(rows["einwohner"])
    if city.country_qid and city.country_qid not in DDB_COUNTRIES:
        # Außerhalb DE/AT findet die DDB-Volltextsuche kaum etwas; direkte Einträge bleiben.
        def no_ddb_search(links):
            return tuple(link for link in links if link[0] != "DDB-Suche")
        city.links = no_ddb_search(city.links)
        entries = [dataclasses.replace(e, links=no_ddb_search(e.links)) if e.links else e for e in entries]
    return Timeline(
        city=city,
        entries=merge_duplicates(entries),
        population=population,
        has_fields="felder" in rows,
        errors=errors,
        stats=stats,
        sources={name: res.endpoint for name, res in results.items()},
    )


def get_timeline(
    qid: str,
    client: WikidataClient | None = None,
    fetch: Callable[[str, str], SparqlResult] | None = None,
    optional: tuple[str, ...] = OPTIONAL_CATEGORIES,
) -> Timeline:
    """Lädt alle Kategorien für ``qid`` und baut den Zeitstrahl.

    ``fetch(qid, name)`` kann ersetzt werden (die App übergibt eine gecachte Variante).
    ``optional``: welche der ``OPTIONAL_CATEGORIES`` mitgeladen werden (Standard: alle).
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
        if name in OPTIONAL_CATEGORIES and name not in optional:
            continue
        try:
            results[name] = fetch(qid, name)
        except WikidataError as e:
            errors[name] = str(e)
    if "sport" in results:
        try:  # Folgeabfrage: Namen/Artikel der Serien wiederkehrender Sportereignisse
            results["serien"] = fetch_series(series_candidates(results["sport"].rows), client)
        except WikidataError:
            pass  # ohne Serien-Infos werden Serien trotzdem zusammengefasst, nur ohne Serienartikel
    if needs_district_search(results.get("bauwerke")):
        try:
            results["bezirke"] = fetch_districts(qid, client)
            results["bauwerke_bezirke"] = fetch_district_buildings(district_qids(results["bezirke"].rows), client)
        except WikidataError as e:
            errors["bauwerke_bezirke"] = str(e)
    try:
        results["vorgaenger"] = fetch_predecessors(qid, client)
    except WikidataError as e:
        errors["vorgaenger"] = str(e)
    else:
        for pre in predecessor_qids(results["vorgaenger"].rows):
            for name in PREDECESSOR_CATEGORIES:
                try:
                    results[f"{name}@{pre}"] = fetch(pre, name)
                except WikidataError as e:
                    errors[f"{name}@{pre}"] = str(e)
    try:  # Folgeabfrage: wer unter den Personen ist Sportler?
        results["sportler"] = fetch_athletes(person_candidates(results), client)
    except WikidataError as e:
        errors["sportler"] = str(e)
    try:
        results["felder"] = fetch_fields(field_candidates(results), client)
    except WikidataError as e:
        errors["felder"] = str(e)
    return build_timeline(qid, results, errors)
