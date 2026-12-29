"""Wikidata-Zugriff: SPARQL, Stadtsuche, HTTP und Parsing der Abfrageergebnisse.

Ohne Streamlit-Abhängigkeit. Die App cacht ``fetch_category`` und ``search_cities``
mit ``st.cache_data``; die Parser (``parse_*``) sind reine Funktionen und werden
offline gegen gespeicherte JSON-Antworten getestet.
"""

from __future__ import annotations

import dataclasses
import logging
import re
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import quote, unquote, urlparse

import requests

from . import __version__
from .http import TTL_WIKIDATA, Blocked, CachedClient, FileCache, SourceError, cache_key
from .felder import FIELD_GROUPS, OCCUPATION_ROOTS, TYPE_ROOTS, parse_fields
from .segments import (
    HERITAGE_SEGMENT,
    OCCUPATION_SEGMENTS,
    SEGMENT_ROOTS,
    TYPE_SEGMENTS,
    entry_segments,
    parse_segments,
)
from .segments import tag as segment_tag
from .i18n import FALLBACK_LANGS, LANGUAGE_ORDER, capitalize, get_lang, tr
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
# Kontakt im User-Agent (Wikimedia-Richtlinie): das GitHub-Repo der App (Issues).
# Abweichend in .streamlit/secrets.toml unter [wikidata] contact.
DEFAULT_CONTACT = "https://github.com/Baum64/Stadtgeschichte-app"
# Platzhalter aus älteren Vorlagen: gilt nicht als Kontakt (Warnung im Log)
PLACEHOLDER_CONTACT = "https://example.org/stadtgeschichte-kontakt"

# Erlaubte Länder (P17, bester Rang, ohne Enddatum) mit Namen für die Oberfläche: Europa samt Südkaukasus, die Türkei und
# die Länder an der Mittelmeerküste Nordafrikas (jeweils das ganze Land), dazu Kanada, Indien, Korea, Japan. Mit Artikel, wo das Deutsche
# ihn verlangt ("in der Türkei", "in den Niederlanden"). Reihenfolge = Anzeige; QIDs per Probeaufruf
# geprüft (12/2026).
_EU: dict[str, str] = {
    "Q183": "Deutschland", "Q40": "Österreich", "Q31": "Belgien", "Q219": "Bulgarien", "Q35": "Dänemark",
    "Q191": "Estland", "Q33": "Finnland", "Q142": "Frankreich", "Q41": "Griechenland", "Q27": "Irland",
    "Q38": "Italien", "Q224": "Kroatien", "Q211": "Lettland", "Q37": "Litauen", "Q32": "Luxemburg",
    "Q233": "Malta", "Q55": "den Niederlanden", "Q36": "Polen", "Q45": "Portugal", "Q218": "Rumänien",
    "Q34": "Schweden", "Q214": "der Slowakei", "Q215": "Slowenien", "Q29": "Spanien", "Q213": "Tschechien",
    "Q28": "Ungarn", "Q229": "Zypern",
}
_EUROPE_NON_EU: dict[str, str] = {
    "Q222": "Albanien", "Q228": "Andorra", "Q399": "Armenien", "Q227": "Aserbaidschan", "Q184": "Belarus",
    "Q225": "Bosnien und Herzegowina", "Q230": "Georgien",
    "Q189": "Island", "Q1246": "dem Kosovo", "Q347": "Liechtenstein", "Q217": "der Republik Moldau",
    "Q235": "Monaco", "Q236": "Montenegro", "Q221": "Nordmazedonien", "Q20": "Norwegen", "Q159": "Russland",
    "Q238": "San Marino", "Q39": "der Schweiz", "Q403": "Serbien", "Q43": "der Türkei", "Q212": "der Ukraine",
    "Q237": "der Vatikanstadt", "Q145": "dem Vereinigten Königreich",
}
_NORTH_AFRICA: dict[str, str] = {
    "Q79": "Ägypten", "Q262": "Algerien", "Q1016": "Libyen", "Q1028": "Marokko", "Q948": "Tunesien",
}
_OVERSEAS: dict[str, str] = {
    "Q16": "Kanada", "Q668": "Indien", "Q884": "Südkorea", "Q423": "Nordkorea", "Q17": "Japan",
}
COUNTRIES: dict[str, str] = {**_EU, **_EUROPE_NON_EU, **_NORTH_AFRICA, **_OVERSEAS}
EU_COUNTRIES = frozenset(_EU)
# Landessprachen je Land für die Folgeabfrage "lokal", in dieser Reihenfolge. Deutsch, Englisch
# und Türkisch stehen in allen Grundabfragen (Österreich, Liechtenstein, Irland und das Vereinigte
# Königreich ohne eigene Sprache; Irisch und Walisisch bringen kaum Artikel). Mehrsprachige Länder: alle
# Amtssprachen mit nennenswerter Wikipedia. Im Maghreb Französisch vor Arabisch: verbreitet und für
# Leser der Oberfläche (de/en/tr) lesbar.
LOCAL_LANGS: dict[str, tuple[str, ...]] = {
    "Q31": ("nl", "fr"), "Q219": ("bg",), "Q35": ("da",), "Q191": ("et",), "Q33": ("fi", "sv"),
    "Q142": ("fr",), "Q41": ("el",), "Q38": ("it",), "Q224": ("hr",), "Q211": ("lv",), "Q37": ("lt",),
    "Q32": ("lb", "fr"), "Q233": ("mt",), "Q55": ("nl",), "Q36": ("pl",), "Q45": ("pt",), "Q218": ("ro",),
    "Q34": ("sv",), "Q214": ("sk",), "Q215": ("sl",), "Q29": ("es",), "Q213": ("cs",), "Q28": ("hu",),
    "Q229": ("el",),
    "Q222": ("sq",), "Q228": ("ca",), "Q184": ("be", "ru"), "Q225": ("bs", "hr", "sr"), "Q189": ("is",),
    "Q1246": ("sq", "sr"), "Q217": ("ro",), "Q235": ("fr",), "Q236": ("sr",), "Q221": ("mk",), "Q20": ("no",),
    "Q159": ("ru",), "Q238": ("it",), "Q39": ("fr", "it"), "Q403": ("sr",), "Q212": ("uk",), "Q237": ("it",),
    "Q399": ("hy",), "Q227": ("az",), "Q230": ("ka",),
    "Q79": ("ar",), "Q262": ("fr", "ar"), "Q1016": ("ar",), "Q1028": ("fr", "ar"), "Q948": ("fr", "ar"),
    "Q16": ("fr",), "Q668": ("hi",), "Q884": ("ko",), "Q423": ("ko",), "Q17": ("ja",),
}
# Sprachcode der Labels, wo er vom Namen der Wikipedia abweicht: no.wikipedia.org, Labels in "nb"
LABEL_LANGS = {"no": "nb"}
# Wikipedia-Spalten der Zeilen: ?dewiki, ?enwiki, ?trwiki aus den Grundabfragen,
# ?frwiki, ?plwiki usw. ergänzt "lokal" (siehe apply_local)
WIKI_LANGS: tuple[str, ...] = ("de", "en", "tr", *FALLBACK_LANGS)
# Die Deutsche Digitale Bibliothek lohnt als Suche nur für diese Länder; direkte DDB-Einträge
# (P13049/P13081) werden immer gezeigt.
DDB_COUNTRIES = {"Q183", "Q40"}


def countries_phrase(countries=None, conj: str = "oder") -> str:
    """"Europa, der Türkei, Nordafrika, Kanada, Indien, Korea oder Japan" bzw. "Deutschland, Österreich oder der Türkei" für "… in {phrase}"."""
    countries = tuple(countries or COUNTRIES)
    if set(countries) == set(COUNTRIES):  # über 50 Namen wären zu lang
        return tr("Europa, der Türkei, Nordafrika, Kanada, Indien, Korea und Japan" if conj == "und"
                  else "Europa, der Türkei, Nordafrika, Kanada, Indien, Korea oder Japan")
    names = [tr(COUNTRIES.get(q, q)) for q in countries]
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
OPTIONAL_CATEGORIES = ("sport",)
# Kategorien, die eine gemeinsame Abfragedatei mit Zusatz-Platzhaltern nutzen
_QUERY_FILES = {
    "ereignisse_in": ("ereignisse_in", {"sportfilter": "MINUS { ?item wdt:P641 ?anySport . }"}),
    "sport": ("ereignisse_in", {"sportfilter": "?item wdt:P641 ?anySport ."}),
}


# Gemeinsame Fehlerklasse aller Quellen (``http.SourceError``); der Name bleibt für den
# bestehenden Code und die Tests.
WikidataError = SourceError

# Gründe für Fehler, wie sie Besucher sehen (die Rohtexte stehen in der Diagnose, ?debug=1)
BUSY, SLOW, OFFLINE, OTHER = "ausgelastet", "langsam", "offline", "sonstiges"
_REASONS = {
    BUSY: "Wikidata ist gerade ausgelastet und bittet, etwas zu warten.",
    SLOW: "Wikidata hat nicht rechtzeitig geantwortet, meist wegen hoher Last.",
    OFFLINE: "Keine Verbindung zu Wikidata.",
    OTHER: "Die Antwort von Wikidata ließ sich nicht verarbeiten.",
}


def _marker(template: str) -> str:
    """Längstes festes Stück einer Meldung in der aktuellen Sprache ("drosselt, nächster …")."""
    return max(re.split(r"\{\w+\}", tr(template)), key=len).strip()


def error_reason(message: str) -> str:
    """Ordnet eine Fehlermeldung ein: BUSY, SLOW, OFFLINE oder OTHER (unabhängig von der Sprache)."""
    if "429" in message or "Retry-After" in message or "HTTP 503" in message \
            or _marker("{name}: drosselt, nächster Versuch in {seconds} s") in message \
            or _marker("Zu viele Anfragen") in message:
        return BUSY
    if re.search(r"HTTP 50[024]", message) or _marker("Zeitüberschreitung nach {seconds} s") in message:
        return SLOW
    if _marker("Netzwerkfehler: {error}") in message:
        return OFFLINE
    return OTHER


def friendly_error(message: str) -> str:
    """Satz für Besucher statt technischer Meldung."""
    return tr(_REASONS[error_reason(message)])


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
    contact: str = DEFAULT_CONTACT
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


def endpoint_name(url: str) -> str:
    host = urlparse(url).netloc
    if host == "query.wikidata.org":
        return "Wikidata Query Service"
    if "qlever" in host:
        return tr("QLever-Spiegel von Wikidata (Uni Freiburg)")
    return host or url


@dataclass
class SparqlResult:
    """Zeilen einer SPARQL-Antwort. ``cache``: Herkunft ("netz", "datei", "veraltet", "" = unbekannt),
    ``seconds``: Dauer der Anfrage (0 aus dem Cache)."""

    rows: list[dict]
    endpoint: str
    cache: str = ""
    seconds: float = 0.0


class WikidataClient:
    """SPARQL (mit Ausweich-Endpunkten) und Wikidata-Suche über die gemeinsame HTTP-Schicht.

    ``cache``: Datei-Cache für die Antworten (``http.FileCache``); ohne ihn wird immer
    gefragt (so in den Tests). ``self.http`` steht auch anderen Quellen zur Verfügung.
    """

    def __init__(self, config: Config | None = None, session: requests.Session | None = None,
                 sleep: Callable[[float], None] = time.sleep, cache: FileCache | None = None):
        self.config = config or Config()
        self.http = CachedClient(
            self.config.user_agent, cache=cache, session=session, timeout=self.config.timeout,
            max_retry_wait=self.config.max_retry_wait, default_retry_wait=self.config.default_retry_wait,
            sleep=sleep,
        )
        # Erneuerung veralteter Einträge im Hintergrund (Tests ersetzen _spawn, um sie direkt
        # auszuführen); je Abfrage höchstens eine gleichzeitig.
        self._spawn: Callable[[Callable[[], None]], None] = (
            lambda fn: threading.Thread(target=fn, name="erneuern", daemon=True).start())
        self._refreshing: set[str] = set()
        self._refresh_lock = threading.Lock()
        if self.config.contact == PLACEHOLDER_CONTACT:
            # Wikimedia verlangt eine echte Kontaktangabe im User-Agent
            # (https://meta.wikimedia.org/wiki/User-Agent_policy); sonst drohen Sperren.
            log.warning("User-Agent ohne Kontakt: in .streamlit/secrets.toml unter [wikidata] "
                        "'contact' eine URL oder E-Mail eintragen (auf Streamlit Cloud: Secrets).")

    @property
    def session(self):
        return self.http.session

    def sparql(self, query: str, prefer: str = "", ttl: float = TTL_WIKIDATA) -> SparqlResult:
        """Führt eine Abfrage aus; probiert die konfigurierten Endpunkte der Reihe nach.

        ``prefer``: dieser Endpunkt kommt zuerst, sofern er konfiguriert ist.
        Der Datei-Cache gilt je Abfragetext, gleich welcher Endpunkt geantwortet hat. Ein
        abgelaufener Eintrag (bis 30 Tage, auch aus einem Snapshot) wird sofort zurückgegeben
        (``cache="veraltet"``) und im Hintergrund erneuert: Geschichte ändert sich selten, eine
        Live-Abfrage kostet 1–60 s.
        """
        key = cache_key("sparql", query)
        hit = self.http.cached(key)
        if hit:
            return SparqlResult(rows=hit.data["rows"], endpoint=hit.data["endpoint"], cache=hit.cache)
        old = self.http.stale(key)
        if old:
            self._refresh_later(key, query, prefer, ttl)
            return SparqlResult(rows=old.data["rows"], endpoint=old.data["endpoint"], cache=old.cache)
        return self._sparql_network(key, query, prefer, ttl)

    def _refresh_later(self, key: str, query: str, prefer: str, ttl: float) -> None:
        with self._refresh_lock:
            if key in self._refreshing:
                return
            self._refreshing.add(key)

        def run() -> None:
            try:
                self._sparql_network(key, query, prefer, ttl)
            except Exception as e:  # im Hintergrund nie abstürzen; der veraltete Eintrag bleibt
                log.info("Erneuern im Hintergrund fehlgeschlagen (bleibt veraltet): %s", e)
            finally:
                with self._refresh_lock:
                    self._refreshing.discard(key)

        self._spawn(run)

    def _sparql_network(self, key: str, query: str, prefer: str, ttl: float) -> SparqlResult:
        problems = []
        for endpoint in sorted(self.config.sparql_endpoints, key=lambda e: e != prefer):
            name = endpoint_name(endpoint)
            remaining = self.http.blocked_for(endpoint)
            if remaining > 0:
                problems.append(tr("{name}: drosselt, nächster Versuch in {seconds} s",
                                   name=name, seconds=f"{remaining:.0f}"))
                continue
            try:
                fetched = self.http.request_json(
                    "POST", endpoint, data={"query": query},
                    headers={"Accept": "application/sparql-results+json"}, source="sparql",
                )
                rows = fetched.data["results"]["bindings"]
            except (SourceError, KeyError, TypeError) as e:
                problems.append(f"{name}: {e}")
                continue
            self.http.store(key, {"rows": rows, "endpoint": endpoint}, ttl)
            return SparqlResult(rows=rows, endpoint=endpoint, cache=fetched.cache, seconds=fetched.seconds)
        raise WikidataError("; ".join(problems) or tr("Kein SPARQL-Endpunkt konfiguriert"))

    def search_entities(self, text: str, limit: int = 20) -> list[dict]:
        params = {
            "action": "wbsearchentities", "search": text, "language": get_lang(), "uselang": get_lang(),
            "type": "item", "limit": limit, "format": "json",
        }
        try:
            data = self.http.get_json(self.config.api_url, params=params, ttl=TTL_WIKIDATA, source="suche").data
        except Blocked as b:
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
    if name == "personen":
        return fetch_persons(qid.upper(), client)
    file, params = _QUERY_FILES.get(name, (name, {}))
    return client.sparql(load_query(file, qid=qid.upper(), **params))


def fetch_persons(qid: str, client: WikidataClient) -> SparqlResult:
    """Personen in zwei Schritten: Auswahl der bekanntesten, dann deren Details."""
    started = time.monotonic()
    chosen = client.sparql(load_query("personen_auswahl", qid=qid))
    qids = [q for q in (_qid(_v(r, "item")) for r in chosen.rows) if QID_RE.match(q)]
    if not qids:
        return SparqlResult(rows=[], endpoint=chosen.endpoint, cache=chosen.cache)
    details = client.sparql(load_query("personen", qid=qid, values=" ".join(f"wd:{q}" for q in qids)))
    return SparqlResult(rows=details.rows, endpoint=details.endpoint, cache=details.cache,
                        seconds=time.monotonic() - started)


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


def pick_article(dewiki: str, enwiki: str, trwiki: str = "", **others: str) -> str:
    """Wikipedia-Artikel in der aktuellen Sprache, sonst in der nächsten vorhandenen, sonst "".

    ``others``: weitere Sprachversionen als ``frwiki=…`` usw., nach den Oberflächensprachen.
    """
    urls = {"de": dewiki, "en": enwiki, "tr": trwiki, **{k.removesuffix("wiki"): v for k, v in others.items()}}
    return next((urls[lang] for lang in (*LANGUAGE_ORDER[get_lang()], *FALLBACK_LANGS) if urls.get(lang)), "")


def wiki_url(dewiki: str, enwiki: str, qid: str, trwiki: str = "", **others: str) -> str:
    """Wikipedia-Artikel (Deutsch: de, en, tr, fr, it, da), sonst die Wikidata-Seite."""
    return pick_article(dewiki, enwiki, trwiki, **others) or f"https://www.wikidata.org/wiki/{qid}"


def _all_wikis(wikis: dict[str, str]) -> dict[str, str]:
    return {f"{lang}wiki": wikis.get(f"{lang}wiki", "") for lang in WIKI_LANGS}


def _wikis(row: dict) -> dict[str, str]:
    """Alle Wikipedia-Spalten einer Zeile als ``{"dewiki": url, …}`` (fehlende leer)."""
    return {f"{lang}wiki": _v(row, f"{lang}wiki") for lang in WIKI_LANGS}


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
    ddb_item: str = "",
    search: bool = True,
) -> tuple[tuple[str, str], ...]:
    """Links zu Europeana und Deutscher Digitaler Bibliothek.

    Direkte Links nur, wenn Wikidata die ID kennt (Formatter-URLs der Properties):
    P7704 -> ``data.europeana.eu/<id>``, P13049 -> ``/person/gnd/<id>``,
    P13081 -> ``/organization/<id>``, P4948 -> ``/item/<id>`` (Objekt, vor allem
    Baudenkmäler; nur in den Bauwerke-Abfragen). Sonst (mit ``search``) eine Volltextsuche nach dem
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
    elif ddb_item and re.fullmatch(r"[0-9A-Z]{32}", ddb_item):
        links.append(("DDB", f"{DDB}/item/{ddb_item}"))
    elif searchable:
        links.append(("DDB-Suche", DDB_SEARCH + quote(query)))
    return tuple(links)


@dataclass
class _Item:
    """Gesammelte Zeilen eines Items bzw. Statements (SPARQL liefert Kreuzprodukte)."""

    qid: str
    label: str = ""
    description: str = ""
    wikis: dict[str, str] = field(default_factory=dict)  # {"dewiki": url, …}
    types: list[str] = field(default_factory=list)
    dates: dict[str, set] = field(default_factory=lambda: defaultdict(set))
    extra: dict[str, str] = field(default_factory=dict)

    def add_row(self, row: dict, date_cols: list[str], label_key: str = "itemLabel",
                desc_key: str = "itemDescription") -> None:
        self.label = self.label or _v(row, label_key)
        self.description = self.description or _v(row, desc_key)
        for col, url in _wikis(row).items():
            if url and not self.wikis.get(col):
                self.wikis[col] = url
        t = _v(row, "typeLabel")
        if t and t not in self.types:
            self.types.append(t)
        for col in date_cols:
            d = _date(row, col, col + "p")
            if d:
                self.dates[col].add(d)
        for col in ("europeana", "ddbPerson", "ddbOrg", "ddbItem"):
            if _v(row, col):
                self.extra.setdefault(col, _v(row, col))

    def archive_links(self, context: str = "") -> tuple[tuple[str, str], ...]:
        return archive_links(
            self.label or self.qid, context=context, europeana=self.extra.get("europeana", ""),
            ddb_person=self.extra.get("ddbPerson", ""), ddb_org=self.extra.get("ddbOrg", ""),
            ddb_item=self.extra.get("ddbItem", ""),
        )

    def entry_kwargs(self) -> dict:
        return dict(
            qid=self.qid,
            label=self.label or self.qid,
            description=self.description,
            wiki_url=wiki_url(qid=self.qid, **_all_wikis(self.wikis)),
            wikidata_url=f"https://www.wikidata.org/wiki/{self.qid}",
            type_label=", ".join(self.types[:3]),
            has_wikipedia=any(self.wikis.values()),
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
            city.wiki_url = pick_article(**_wikis(row))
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


# Jahreszahl einer Ausgabe, auch als Saison ("2008–09", "2009/10")
_YEAR_RE = re.compile(r"\b(1[0-9]{3}|20[0-9]{2})(?:\s?[–/-]\s?(?:[0-9]{2}|[0-9]{4})\b)?")
# Einzelereignisse mit Datum oder Jahr in Klammern sind keine Ausgaben einer Serie:
# "Tötung … am 7. Juni 1930", "assassination attempt … on May 25, 1867", "Vertrag von Paris (1991)"
_MONTHS = ("januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember|"
           "january|february|march|may|june|july|october|december")
_DATED_RE = re.compile(rf"(\d{{1,2}}\.\s*(?:{_MONTHS}|\d{{1,2}}\.)\s*$|(?:{_MONTHS})\s+\d{{1,2}},?\s*$|\(\s*$)",
                       re.IGNORECASE)


def series_stem(label: str) -> str:
    """Serienname aus dem Namen einer Ausgabe: der Name ohne die Jahreszahl.

    "Braunschweig Women’s Open 2009" -> "Braunschweig Women’s Open",
    "Deutsche Badmintonmeisterschaft 1980 – Herreneinzel" -> "Deutsche Badmintonmeisterschaft"
    (Disziplin nach dem Gedankenstrich zählt zur selben Ausgabe),
    "2009 Braunschweig Open" -> "Braunschweig Open",
    "water polo at the 1971 Mediterranean Games" -> "water polo at the Mediterranean Games".
    Ohne Jahreszahl oder bei einem datierten Einzelereignis: "".
    """
    label = label or ""
    m = _YEAR_RE.search(label)
    if not m or _DATED_RE.search(label[:m.start()]):
        return ""
    before = label[:m.start()].strip(" ,–-:")
    rest = label[m.end():]
    # Disziplin oder Teil nach Strich, Schrägstrich oder Komma gehört zur selben Ausgabe
    after = "" if re.match(r"\s*/", rest) else re.split(r"\s*[–-]\s|,\s", rest)[0].strip(" :")
    if after.startswith(")"):
        return ""
    return re.sub(r"\s+", " ", f"{before} {after}").strip()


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


# --------------------------------------------------------------------------------------
# Klassen: Oberklassen (P279*) je Klasse statt je Item, gecacht
# --------------------------------------------------------------------------------------
# Früher prüften felder.rq und sportler.rq für jedes Item den Pfad P279* zu ~60 Wurzelklassen
# in einer Abfrage. Das brauchte bis 43 s und scheiterte oft auf beiden Endpunkten
# (06.12.2026). Jetzt zwei billige Schritte: Item -> direkte Klassen (item_klassen.rq), Klasse ->
# Wurzelklassen (klassen_wurzeln.rq, aufwärts von der gebundenen Klasse). Das Ergebnis je
# Klasse bleibt 30 Tage im Datei-Cache; eine weitere Stadt fragt nur unbekannte Klassen ab.

ATHLETE_ROOT = "Q2066131"  # Sportler
SPORT_ROOT = "Q50995749"  # Sportperson (auch Trainer, Funktionäre)
CLASS_ROOTS: tuple[str, ...] = tuple(sorted(set(OCCUPATION_ROOTS) | set(TYPE_ROOTS) | set(SEGMENT_ROOTS)
                                            | {ATHLETE_ROOT, SPORT_ROOT}, key=lambda q: int(q[1:])))
CLASS_TTL = 30 * 24 * 3600
# Klassen je Abfrage. Klein halten: Bei Überlast schafft WDQS 200 Klassen nicht in 60 s, 20 in
# 1–7 s. Jedes Häppchen landet sofort im Cache, ein neuer Versuch macht beim Rest weiter.
CLASS_BATCH = 25


def _values(qids) -> str:
    return " ".join(f"wd:{q}" for q in qids)


def fetch_item_classes(qids: list[str], client: WikidataClient) -> tuple[SparqlResult, list[tuple[str, str, str]]]:
    """Direkte Klassen der Items: (Rohergebnis, [(item, "P106"/"P31"/"P1435", Klasse bzw. Wert)])."""
    res = client.sparql(load_query("item_klassen", values=_values(qids)))
    triples = []
    for row in res.rows:
        item, x, prop = _qid(_v(row, "item")), _qid(_v(row, "x")), _v(row, "prop")
        if QID_RE.match(item) and QID_RE.match(x) and prop in ("P106", "P31", "P1435"):
            triples.append((item, prop, x))
    return res, triples


def class_roots(classes, client: WikidataClient) -> dict[str, frozenset[str]]:
    """Je Klasse die Wurzelklassen aus ``CLASS_ROOTS``, die Oberklassen (oder sie selbst) sind.

    Je Klasse 30 Tage im Datei-Cache (``client.http``, falls vorhanden). Der Schlüssel enthält
    die Wurzelliste: Ändert sie sich in ``felder.py``, wird neu gefragt.
    """
    version = cache_key("klassen-wurzeln", CLASS_ROOTS)[:16]
    http = getattr(client, "http", None)
    out: dict[str, frozenset[str]] = {}
    missing = []
    for c in dict.fromkeys(classes):
        key = cache_key("klasse", version, c)
        hit = (http.cached(key) or http.stale(key)) if http else None  # Hierarchie ändert sich selten
        if hit is not None:
            out[c] = frozenset(hit.data)
        else:
            missing.append(c)
    for i in range(0, len(missing), CLASS_BATCH):
        batch = missing[i:i + CLASS_BATCH]
        res = client.sparql(load_query("klassen_wurzeln", values=_values(batch),
                                       roots=", ".join(f"wd:{r}" for r in CLASS_ROOTS)))
        found: dict[str, set[str]] = defaultdict(set)
        for row in res.rows:
            found[_qid(_v(row, "x"))].add(_qid(_v(row, "root")))
        for c in batch:
            out[c] = frozenset(found.get(c, ()))
            if http:
                http.store(cache_key("klasse", version, c), sorted(out[c]), CLASS_TTL)
    return out


def _uri(qid: str) -> dict:
    return {"type": "uri", "value": ENTITY + qid}


def fetch_athletes(qids: list[str], client: WikidataClient | None = None) -> SparqlResult:
    """Berufe der Personen unter ``qids``, die (auch) Sportler sind.

    Zeilen wie früher aus sportler.rq: item, occ, athlet ("true"/"false": Unterklasse von
    Sportler Q2066131), sport (Unterklasse von Sportperson Q50995749).
    """
    qids = [q for q in qids if QID_RE.match(q)]
    if not qids:
        return SparqlResult(rows=[], endpoint="")
    client = client or WikidataClient()
    started = time.monotonic()
    res, triples = fetch_item_classes(qids, client)
    jobs: dict[str, list[str]] = defaultdict(list)
    for item, prop, x in triples:
        if prop == "P106" and x not in jobs[item]:
            jobs[item].append(x)
    roots = class_roots([x for occ in jobs.values() for x in occ], client)
    rows = []
    for item, occupations in jobs.items():
        if not any(ATHLETE_ROOT in roots.get(x, ()) for x in occupations):
            continue
        for x in occupations:
            rows.append({"item": _uri(item), "occ": _uri(x),
                         "athlet": {"value": str(ATHLETE_ROOT in roots.get(x, ())).lower()},
                         "sport": {"value": str(SPORT_ROOT in roots.get(x, ())).lower()}})
    return SparqlResult(rows=rows, endpoint=res.endpoint, cache=res.cache, seconds=time.monotonic() - started)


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
FIELD_CATEGORIES = ("personen", "ereignisse_an", "ereignisse_in", "bauwerke", "bauwerke_bezirke",
                    "bauwerke_undatiert")


def field_candidates(results: dict[str, SparqlResult]) -> list[str]:
    """QIDs aller geladenen Personen, Ereignisse und Bauwerke (ohne Sport, der steht fest),
    auch der undatierten Bauwerke für die Karte (ohne Thema werden sie nicht gezeigt)."""
    found = {
        _qid(_v(row, "item"))
        for name, res in results.items() if name.split("@", 1)[0] in FIELD_CATEGORIES
        for row in res.rows if _v(row, "item")
    }
    return sorted(q for q in found if QID_RE.match(q))


def fetch_fields(qids: list[str], client: WikidataClient | None = None) -> SparqlResult:
    """Fachgebiete (``felder.py``) und Themen (``segments.py``) der Items.

    Zeilen wie früher aus felder.rq: item, x (Beruf bzw. Typ), tag (Merkmal der Wurzelklasse;
    Berufe zählen nur mit ``OCCUPATION_ROOTS``, Typen nur mit ``TYPE_ROOTS``). Themen als
    ``tag = "thema:<Schlüssel>"`` (Berufe über ``OCCUPATION_SEGMENTS``, Typen über
    ``TYPE_SEGMENTS``, Denkmalstatus P1435 immer „architektur“).
    """
    qids = [q for q in qids if QID_RE.match(q)]
    if not qids:
        return SparqlResult(rows=[], endpoint="")
    client = client or WikidataClient()
    started = time.monotonic()
    res, triples = fetch_item_classes(qids, client)
    roots = class_roots([x for _, prop, x in triples if prop != "P1435"], client)
    rows = []
    for item, prop, x in triples:
        if prop == "P1435":  # Denkmalstatus: Wert egal
            rows.append({"item": _uri(item), "x": _uri(x), "tag": {"value": segment_tag(HERITAGE_SEGMENT)}})
            continue
        table = OCCUPATION_ROOTS if prop == "P106" else TYPE_ROOTS
        themes = OCCUPATION_SEGMENTS if prop == "P106" else TYPE_SEGMENTS
        tags = set()
        for root in roots.get(x, ()):
            if root in table:
                tags.add(table[root])
            tags.update(segment_tag(s) for s in themes.get(root, ()))
        rows.extend({"item": _uri(item), "x": _uri(x), "tag": {"value": t}} for t in sorted(tags))
    return SparqlResult(rows=rows, endpoint=res.endpoint, cache=res.cache, seconds=time.monotonic() - started)


# --------------------------------------------------------------------------------------
# Bekanntheit (Sitelinks) für die Auswahl „die bekanntesten je Zeitabschnitt“
# --------------------------------------------------------------------------------------
# Ohne Stammdaten, Einwohner, Zugehörigkeit, Vorgänger: deren Einträge werden nie ausgedünnt.
FAME_CATEGORIES = ("ereignisse_an", "ereignisse_in", "sport", "bauwerke", "bauwerke_bezirke", "serien")
FAME_BATCH = 400


def fame_candidates(results: dict[str, SparqlResult]) -> list[str]:
    """QIDs aller Ereignisse, Sportereignisse, Serien und Bauwerke (auch der Vorgänger).

    Personen nicht: personen.rq liefert die Sitelinks schon mit.
    """
    found = {
        _qid(_v(row, col))
        for name, res in results.items() if name.split("@", 1)[0] in FAME_CATEGORIES
        for row in res.rows for col in ("item", "series") if _v(row, col)
    }
    return sorted((q for q in found if QID_RE.match(q)), key=lambda q: int(q[1:]))


def fetch_fame(qids: list[str], client: WikidataClient | None = None) -> SparqlResult:
    """Sitelinks je Item (in Häppchen): Zeilen mit ``item`` und ``sitelinks``."""
    qids = [q for q in qids if QID_RE.match(q)]
    if not qids:
        return SparqlResult(rows=[], endpoint="")
    client = client or WikidataClient()
    started, rows, res = time.monotonic(), [], None
    for i in range(0, len(qids), FAME_BATCH):
        res = client.sparql(load_query("bekanntheit", values=_values(qids[i:i + FAME_BATCH])))
        rows.extend(res.rows)
    return SparqlResult(rows=rows, endpoint=res.endpoint, cache=res.cache, seconds=time.monotonic() - started)


def ddb_item_candidates(results: dict[str, SparqlResult]) -> list[str]:
    """Alle DDB-Objekt-IDs (P4948) der geladenen Bauwerke, auch der undatierten."""
    return sorted({_v(row, "ddbItem") for res in results.values() for row in res.rows if _v(row, "ddbItem")})


def fetch_ddb_items(ids: list[str], client: WikidataClient | None = None) -> SparqlResult:
    """Die IDs, zu denen es in der DDB noch eine Objektseite gibt: Zeilen mit ``id``."""
    from .sources import ddb

    client = client or WikidataClient()
    started = time.monotonic()
    try:
        found = ddb.existing_items(ids, client.http)
    except (SourceError, KeyError, TypeError) as e:
        raise WikidataError(f"DDB: {e}") from None
    return SparqlResult(rows=[{"id": {"value": i}} for i in sorted(found)], endpoint=ddb.API,
                        seconds=time.monotonic() - started)


def _confirmed_ddb_items(rows: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """Entfernt DDB-Objekt-IDs, die die DDB nicht bestätigt hat (``ddb_objekte``): Manche IDs in
    Wikidata führen auf 404. Ohne (oder vor) der Prüfung bleibt es bei der Suche."""
    known = {_v(row, "id") for row in rows.get("ddb_objekte", [])}
    return {
        name: [{k: v for k, v in row.items() if k != "ddbItem"}
               if _v(row, "ddbItem") and _v(row, "ddbItem") not in known else row for row in found]
        for name, found in rows.items()
    }


def parse_fame(rows: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for row in rows:
        try:
            value = int(float(_v(row, "sitelinks") or 0))
        except ValueError:
            continue
        qid = _qid(_v(row, "item"))
        out[qid] = max(out.get(qid, 0), value)
    return out


# --------------------------------------------------------------------------------------
# Landessprache als Rückfall (LOCAL_LANGS)
# --------------------------------------------------------------------------------------
# Spalten der Grundabfragen: Item-Variable -> (Label, Beschreibung)
_ENTITY_COLUMNS = {"item": ("itemLabel", "itemDescription"), "value": ("valueLabel", "valueDescription"),
                   "pre": ("preLabel", "preDescription"), "series": ("seriesLabel", "")}
LOCAL_BATCH = 400


def local_languages(stammdaten: SparqlResult | None) -> tuple[str, ...]:
    """Landessprachen für die Folgeabfrage "lokal", wenn die Stadt in einem solchen Land liegt."""
    for row in stammdaten.rows if stammdaten else []:
        if _v(row, "field") == "P17" and _qid(_v(row, "value")) in LOCAL_LANGS:
            return LOCAL_LANGS[_qid(_v(row, "value"))]
    return ()


def local_candidates(results: dict[str, SparqlResult]) -> list[str]:
    """Items, denen in allen Zeilen ein Label oder ein Wikipedia-Artikel (de/en/tr) fehlt."""
    found: dict[str, list[bool]] = {}  # qid -> [hat Label, hat Wikipedia]
    for res in results.values():
        for row in res.rows:
            for col, (label_col, _desc) in _ENTITY_COLUMNS.items():
                qid = _qid(_v(row, col))
                if not QID_RE.match(qid):
                    continue
                state = found.setdefault(qid, [False, False])
                state[0] = state[0] or bool(_v(row, label_col)) and _v(row, label_col) != qid
                state[1] = state[1] or any(_v(row, f"{lang}wiki") for lang in WIKI_LANGS)
                break  # je Zeile zählt die erste Item-Spalte (die mit Label und Artikeln)
    return sorted((q for q, (label, wiki) in found.items() if not (label and wiki)), key=lambda q: int(q[1:]))


def fetch_local(qids: list[str], langs: str | tuple[str, ...], client: WikidataClient | None = None) -> SparqlResult:
    """Label, Beschreibung, Wikipedia-Artikel in ``langs`` für ``qids`` (in Häppchen).

    Mehrere Sprachen nacheinander; die Zeilen der ersten stehen vorn und gehen in
    ``apply_local`` vor.
    """
    langs = (langs,) if isinstance(langs, str) else tuple(langs)
    if not langs or any(lang not in FALLBACK_LANGS for lang in langs):
        raise ValueError(f"Keine Landessprache: {langs!r}")
    qids = [q for q in qids if QID_RE.match(q)]
    if not qids:
        return SparqlResult(rows=[], endpoint="")
    client = client or WikidataClient()
    started, rows, res = time.monotonic(), [], None
    for lang in langs:
        for i in range(0, len(qids), LOCAL_BATCH):
            res = client.sparql(load_query("lokal", values=_values(qids[i:i + LOCAL_BATCH]), lang=lang,
                                           label_lang=LABEL_LANGS.get(lang, lang)))
            rows.extend(res.rows)
    return SparqlResult(rows=rows, endpoint=res.endpoint, cache=res.cache, seconds=time.monotonic() - started)


def apply_local(rows: dict[str, list[dict]], local_rows: list[dict]) -> dict[str, list[dict]]:
    """Fehlende Labels und Beschreibungen aus "lokal" einsetzen, Artikel als ``?frwiki`` usw.

    Liefert neue Zeilen; die Ergebnisse im Cache bleiben unverändert.
    """
    local: dict[str, dict] = {}
    for row in local_rows:
        info = local.setdefault(_qid(_v(row, "item")), {})
        for col in ("label", "description", "wiki"):
            if _v(row, col) and col not in info:
                info[col] = _v(row, col)
    if not local:
        return rows
    out: dict[str, list[dict]] = {}
    for name, items in rows.items():
        new_rows = []
        for row in items:
            for col, (label_col, desc_col) in _ENTITY_COLUMNS.items():
                info = local.get(_qid(_v(row, col)))
                if col not in row or info is None:
                    continue
                row = dict(row)
                if info.get("label") and not _v(row, label_col):
                    row[label_col] = {"value": info["label"]}
                if desc_col and info.get("description") and not _v(row, desc_col):
                    row[desc_col] = {"value": info["description"]}
                wiki = info.get("wiki", "")
                lang = urlparse(wiki).netloc.split(".")[0]
                if lang in FALLBACK_LANGS:
                    row[f"{lang}wiki"] = {"value": wiki}
                break
            new_rows.append(row)
        out[name] = new_rows
    return out


# --------------------------------------------------------------------------------------
# Koordinaten für die Karte
# --------------------------------------------------------------------------------------
# Kategorien mit Ort (Personen und Zugehörigkeiten haben keinen eigenen)
MAP_GROUPS = ("bauwerke", "ereignisse", "sport", "vorgaenger")
MAP_RADIUS_KM = 50  # weiter entfernt: vermutlich falsch zugeordnet (Ereignis "in" der Stadt)
_POINT_RE = re.compile(r"Point\(\s*(-?[\d.]+(?:[eE]-?\d+)?)\s+(-?[\d.]+(?:[eE]-?\d+)?)\s*\)")


def parse_point(wkt: str) -> tuple[float, float] | None:
    """``Point(lon lat)`` -> (lat, lon); andere Himmelskörper (``<…> Point(…)``) -> None."""
    if wkt.startswith("<"):
        return None
    m = _POINT_RE.search(wkt)
    return (float(m.group(2)), float(m.group(1))) if m else None


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Großkreisentfernung in km."""
    from math import asin, cos, radians, sin, sqrt

    (lat1, lon1), (lat2, lon2) = a, b
    h = sin(radians(lat2 - lat1) / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371 * asin(sqrt(h))


def fetch_coordinates(qids: list[str], client: WikidataClient | None = None) -> dict[str, tuple[float, float]]:
    """(lat, lon) je QID mit P625; mehrere Werte: der erste. In Häppchen, gecacht wie jede Abfrage."""
    qids = list(dict.fromkeys(q for q in qids if QID_RE.match(q)))
    client = client or WikidataClient()
    out: dict[str, tuple[float, float]] = {}
    for i in range(0, len(qids), LOCAL_BATCH):
        res = client.sparql(load_query("koordinaten", values=_values(qids[i:i + LOCAL_BATCH])))
        for row in res.rows:
            point = parse_point(_v(row, "coord"))
            if point:
                out.setdefault(_qid(_v(row, "item")), point)
    return out


def fetch_undated(qid: str, client: WikidataClient | None = None) -> SparqlResult:
    """Undatierte Objekte der Stadt mit Koordinaten (nur für die Karte, bauwerke_undatiert.rq).

    QLever zuerst: WDQS brach mit dieser Abfrage oft ab oder brauchte 20–30 s.
    """
    client = client or WikidataClient()
    return client.sparql(load_query("bauwerke_undatiert", qid=qid.upper()), prefer=QLEVER)


def parse_undated(rows: list[dict], themes: dict[str, tuple[str, ...]], skip: set[str] = frozenset(),
                  city_label: str = "") -> list[tuple[Entry, tuple[float, float]]]:
    """Undatierte Bauwerke als (Eintrag, (lat, lon)) für die Karte, ohne Datum (``start=""``).

    Nur Items mit mindestens einem Thema aus ihren Klassen bzw. dem Denkmalstatus (``themes``
    aus ``parse_segments``): So bleiben Kirchen, Friedhöfe, Schulen, Baudenkmäler, nicht aber
    Flüsse, Wälder, Ortsteile oder Straßen. ``skip``: QIDs, die schon im Zeitstrahl stehen.
    """
    items = _collect(rows, "item", [])
    coords: dict[str, tuple[float, float]] = {}
    for row in rows:
        point = parse_point(_v(row, "coord"))
        if point:
            coords.setdefault(_qid(_v(row, "item")), point)
    out = []
    for it in items.values():
        if it.qid in skip or it.qid not in coords or not themes.get(it.qid):
            continue
        e = Entry(
            id=f"undatiert:{it.qid}", kind="bauwerk", group="bauwerke", start="", end=None,
            precision=0, date_label=tr("ohne Datum"), links=it.archive_links(city_label),
            segments=entry_segments("bauwerke", themes[it.qid], "bauwerk"), start_known=False,
            **it.entry_kwargs(),
        )
        out.append((e, coords[it.qid]))
    return sorted(out, key=lambda x: x[0].label.casefold())


def fetch_images(qids: list[str], client: WikidataClient | None = None) -> dict[str, str]:
    """Dateiname des ersten Bildes (P18) je QID, ohne "File:". In Häppchen, gecacht."""
    qids = list(dict.fromkeys(q for q in qids if QID_RE.match(q)))
    client = client or WikidataClient()
    out: dict[str, str] = {}
    for i in range(0, len(qids), LOCAL_BATCH):
        res = client.sparql(load_query("bilder", values=_values(qids[i:i + LOCAL_BATCH])))
        for row in res.rows:
            file = unquote(_v(row, "image").rsplit("Special:FilePath/", 1)[-1])
            if file:
                out.setdefault(_qid(_v(row, "item")), file)
    return out


def fetch_place_dates(qids: list[str], client: WikidataClient | None = None) -> list[dict]:
    """Zeilen aus naehe_daten.rq (Jahre der Orte in der Nähe), in Häppchen; Auswertung in naehe.py."""
    qids = list(dict.fromkeys(q for q in qids if QID_RE.match(q)))
    client = client or WikidataClient()
    rows: list[dict] = []
    for i in range(0, len(qids), LOCAL_BATCH):
        rows.extend(client.sparql(load_query("naehe_daten", values=_values(qids[i:i + LOCAL_BATCH]))).rows)
    return rows


MIN_SERIES_EDITIONS = 2
# Ausgaben gehören zu einem Band, solange zwischen zwei Jahren höchstens so viele Jahre liegen
# (jährlich und zweijährlich). Größere Lücken beginnen ein neues Band; was allein bleibt,
# steht einzeln (Olympische Sommerspiele in Paris: 1900, 1924, 2024 statt 1900–2024).
MAX_SERIES_GAP = 2


def _runs(members: list[tuple["_Item", Entry]]) -> list[list[tuple["_Item", Entry]]]:
    """Ausgaben nach Jahr, aufgeteilt an Lücken über ``MAX_SERIES_GAP`` Jahren."""
    members = sorted(members, key=lambda m: m[1].start_year)
    runs: list[list] = []
    for m in members:
        if runs and int(m[1].start_year) - int(runs[-1][-1][1].start_year) <= MAX_SERIES_GAP:
            runs[-1].append(m)
        else:
            runs.append([m])
    return runs


def parse_ereignisse_in(rows: list[dict], series_rows: list[dict] | None = None,
                        group: str = "ereignisse") -> tuple[list[Entry], CategoryStats]:
    """Ereignisse in der Stadt.

    Wiederkehrende Ereignisse (gleicher Name ohne Jahreszahl, z. B. „Braunschweig Women’s Open
    2009“, „… 2010“) werden zu einem Band von der ersten bis zur letzten Ausgabe zusammengefasst,
    solange die Ausgaben aufeinander folgen (``MAX_SERIES_GAP``); Sportereignisse wie andere
    (Filmfestivals, Messen).
    """
    items = _collect(rows, "item", ["p585", "p580", "p582"])
    sporty_qids = {_qid(_v(r, "item")) for r in rows if _v(r, "sport")}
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
        stem = series_stem(it.label)
        if stem:
            series[_norm(stem)].append((it, e))
        else:
            entries.append(e)
    known = _series_info(series_rows or [])
    for norm, all_members in series.items():
        for members in _runs(all_members):
            if len(members) < MIN_SERIES_EDITIONS:
                entries.extend(e for _, e in members)
                continue
            sport = any(it.qid in sporty_qids for it, _ in members)
            entries.append(_series_entry(members, known.get(norm), group, sport))
    return entries, _stats(rows, items)


def _series_info(rows: list[dict]) -> dict[str, dict]:
    """Serien-Items nach normalisiertem Namen: qid, Label, Wikipedia."""
    out: dict[str, dict] = {}
    for row in rows:
        label = _v(row, "seriesLabel")
        if not label:
            continue
        info = out.setdefault(_norm(label), {"qid": _qid(_v(row, "series")), "label": label, "wikis": {}})
        for col, url in _wikis(row).items():
            if url and not info["wikis"].get(col):
                info["wikis"][col] = url
    return out


def _series_entry(members: list[tuple[_Item, Entry]], info: dict | None, group: str = "ereignisse",
                  sport: bool = True) -> Entry:
    members = sorted(members, key=lambda m: m[1].start_year)
    first, last = members[0][1], max((m[1] for m in members), key=lambda e: e.end_year)
    years = sorted({int(e.start_year) for _, e in members})
    label = info["label"] if info else series_stem(members[0][0].label)
    if info:
        qid = info["qid"]
        url = wiki_url(qid=qid, **_all_wikis(info["wikis"]))
        has_wp = any(info["wikis"].values())
    else:  # kein Serien-Item gefunden: Link zur jüngsten Ausgabe
        qid = last.qid
        url, has_wp = last.wiki_url, last.has_wikipedia
    # Ausgaben = verschiedene Jahre (Disziplinen wie "… 1980 – Herreneinzel" sind eigene Items)
    shown = ", ".join(year_label(y) for y in years[:15]) + (" …" if len(years) > 15 else "")
    items_note = tr("; {count} Einträge in Wikidata", count=len(members)) if len(members) != len(years) else ""
    if len(years) == 1:
        label = f"{label} {year_label(years[0])}"
    e = make_entry(
        id=f"serie:{qid}:{years[0]}", kind="serie", group=group, qid=qid,
        label=label, description=tr("{count} Ausgabe(n): {years}", count=len(years), years=shown) + items_note,
        start=DateValue(first.start, PRECISION_YEAR), end=DateValue(last.end or last.start, PRECISION_YEAR),
        open_end=False, wiki_url=url, wikidata_url=f"https://www.wikidata.org/wiki/{qid}",
        # ein Jahr mit mehreren Einträgen (Disziplinen): Typ der Ausgabe statt „wiederkehrend“
        type_label=first.type_label if len(years) == 1 else tr(
            "wiederkehrende Sportveranstaltung ({count} Ausgaben)" if sport
            else "wiederkehrende Veranstaltung ({count} Ausgaben)", count=len(years)),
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
            # In der Personen-Spur; kind="buergermeister" markiert das Amt (Thema Politik,
            # zählt nicht gegen „die bekanntesten Personen“)
            e = make_entry(
                id=f"buergermeister:{person}:{n}", kind="buergermeister", group="personen",
                start=start, end=end, open_end=True, links=it.archive_links(),
                **{**it.entry_kwargs(), "type_label": tr("Bürgermeister")},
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
    """Treffer der Filterabfrage in der Reihenfolge von ``order`` (wbsearchentities).

    Eine Gemeinde, in der ein weiter vorn stehender Treffer liegt (P131), fällt weg: Seit auch
    Gemeinden zählen, käme sonst zu vielen Städten die gleichnamige Verwaltungseinheit dazu
    („Gemeinde Stockholm“, „Hauptstadtgemeinde Sofia“, zweimal „Plowdiw“).
    """
    hits = hits or {}
    found: dict[str, dict] = {}
    for row in rows:
        q = _qid(_v(row, "item"))
        f = found.setdefault(q, {"admin": [], "admin_qids": set(), "row": row})
        a = _v(row, "adminLabel")
        if a and a not in f["admin"]:
            f["admin"].append(a)
        if _v(row, "admin"):
            f["admin_qids"].add(_qid(_v(row, "admin")))
    cities, containers = [], set()
    for q in order:
        if q not in found or q in containers:
            continue
        containers |= found[q]["admin_qids"]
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
    auf P17 ∈ erlaubte Länder (Standard: ``COUNTRIES``) und P31/P279* menschliche Siedlung
    bzw. Gemeinde gefiltert.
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
# Kleinstädte haben meist nur Ortsteile ohne eigene Bauwerke (Wolfenbüttel: 11 s für 0 Treffer,
# Steyr: Zeitüberschreitung, 06.12.2026), deshalb erst ab DISTRICT_SEARCH_MIN_POPULATION.
DISTRICT_SEARCH_BELOW = 200
DISTRICT_SEARCH_MIN_POPULATION = 100_000


def latest_population(einwohner: SparqlResult | None) -> int | None:
    """Jüngste Einwohnerzahl mit Stichtag oder None."""
    if einwohner is None:
        return None
    values, _stats = parse_einwohner(einwohner.rows)
    return values[-1][1] if values else None


def needs_district_search(bauwerke: SparqlResult | None, einwohner: SparqlResult | None = None) -> bool:
    """Bezirkssuche nur für Großstädte (ab ``DISTRICT_SEARCH_MIN_POPULATION``), deren Bauwerke
    geladen sind und wenige sind. Ohne Einwohnerzahl keine Suche."""
    if bauwerke is None:
        return False
    if len({_v(r, "item") for r in bauwerke.rows}) >= DISTRICT_SEARCH_BELOW:
        return False
    population = latest_population(einwohner)
    return population is not None and population >= DISTRICT_SEARCH_MIN_POPULATION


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
    rows = _confirmed_ddb_items({name: res.rows for name, res in results.items()})
    if "lokal" in rows:  # Landessprache als Rückfall (LOCAL_LANGS)
        rows = apply_local(rows, rows.pop("lokal"))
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
    # Themen (Filter): aus den Klassen, sobald "felder" geladen ist, und fest je Spur.
    # Stadt-Einträge (Gründung, Ersterwähnung) bleiben ohne und werden immer gezeigt.
    themes = parse_segments(rows["felder"]) if "felder" in rows else {}
    entries = [e if e.kind == "stadt" else
               dataclasses.replace(e, segments=entry_segments(e.group, themes.get(e.qid, ()), e.kind))
               for e in entries]
    population: list = []
    if "einwohner" in rows:
        population, stats["einwohner"] = parse_einwohner(rows["einwohner"])
    if city.country_qid and city.country_qid not in DDB_COUNTRIES:
        # Außerhalb DE/AT findet die DDB-Volltextsuche kaum etwas; direkte Einträge bleiben.
        def no_ddb_search(links):
            return tuple(link for link in links if link[0] != "DDB-Suche")
        city.links = no_ddb_search(city.links)
        entries = [dataclasses.replace(e, links=no_ddb_search(e.links)) if e.links else e for e in entries]
    if "bekanntheit" in rows:  # Sitelinks für Ereignisse, Sport, Serien, Bauwerke
        fame = parse_fame(rows["bekanntheit"])
        entries = [dataclasses.replace(e, weight=fame[e.qid]) if fame.get(e.qid, 0) > e.weight else e
                   for e in entries]
    undated: list = []
    if "bauwerke_undatiert" in rows and "felder" in rows:  # nur für die Karte, Themen nötig
        try:
            undated = parse_undated(rows["bauwerke_undatiert"], themes, {e.qid for e in entries if e.qid},
                                    city_label=city.label if city.label != qid else "")
        except Exception as e:
            errors["bauwerke_undatiert"] = tr("Antwort nicht auswertbar ({error})",
                                              error=f"{e.__class__.__name__}: {e}")
        if city.country_qid and city.country_qid not in DDB_COUNTRIES:
            undated = [(dataclasses.replace(e, links=no_ddb_search(e.links)), p) for e, p in undated]
    return Timeline(
        city=city,
        entries=merge_duplicates(entries),
        undated=undated,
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
    if needs_district_search(results.get("bauwerke"), results.get("einwohner")):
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
        results["bauwerke_undatiert"] = fetch_undated(qid, client)
    except WikidataError as e:
        errors["bauwerke_undatiert"] = str(e)
    try:
        results["felder"] = fetch_fields(field_candidates(results), client)
    except WikidataError as e:
        errors["felder"] = str(e)
    ddb_ids = ddb_item_candidates(results)
    if ddb_ids:
        try:
            results["ddb_objekte"] = fetch_ddb_items(ddb_ids, client)
        except WikidataError as e:
            errors["ddb_objekte"] = str(e)
    return build_timeline(qid, results, errors)
