"""Themen (Kultursegmente) als gemeinsamer Filter für Zeitstrahl, Karte, Tabelle und Bilder.

Verallgemeinert ``felder.py``: Beide nutzen dieselbe Klassenabfrage je Stadt (direkte
Klassen der Items, ``item_klassen.rq``, dann je Klasse die Wurzelklassen per ``P279*``,
30 Tage gecacht; siehe ``wikidata.fetch_fields``). Die Fachgebiete bestimmen die **Farbe**
intern die Sportler-Erkennung, die Themen **Farbe und Filter** (mehrere je Eintrag möglich,
die Farbe nach dem spezifischsten, siehe ``COLOR_PRIORITY``).

Zuordnung je Quelle:

- **Wikidata**: Berufe (P106) und Typen (P31) über ihre Oberklassen; Denkmalstatus (P1435,
  beliebiger Wert) zählt zu „Architektur & Denkmäler“. Ganze Spuren haben feste Themen
  (Zugehörigkeit und Bürgermeister: Politik; Sport: Sport). Ohne Treffer: „Sonstiges“.
- **Europeana**: Facetten ``TYPE`` und ``DATA_PROVIDER``/``PROVIDER``. Die Namen der
  Datengeber liefert die API auf Englisch („Herzog August Library“, „State Archives of
  Baden-Württemberg“, „Deutsche Fotothek“; Probeaufruf 06.12.2026), daher Stichwörter.
- **DDB**: Sparten-Facette ``sector_fct`` (siehe ``sources/ddb.py``).

Alle QIDs am 06.12.2026 per ``wbgetentities`` geprüft (Label de/en).
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass


@dataclass(frozen=True)
class Segment:
    title: str
    occupations: tuple[str, ...] = ()  # Wurzelklassen für Berufe (P106)
    types: tuple[str, ...] = ()  # Wurzelklassen für Typen (P31)
    europeana_providers: str = ""  # Regex auf DATA_PROVIDER/PROVIDER (englische Namen)
    europeana_types: tuple[str, ...] = ()  # TYPE-Werte, die ohne passenden Datengeber zählen


SEGMENTS: dict[str, Segment] = {
    "architektur": Segment(
        "Architektur & Denkmäler",
        occupations=("Q42973",),  # Architekt
        # Bauwerk, Gebäude, Kirchengebäude, Burg, Schloss, Château, Palast, Denkmal,
        # Baudenkmal, Befestigung, Brücke, Turm, Stadttor
        types=("Q811979", "Q41176", "Q16970", "Q23413", "Q16823155", "Q751876", "Q16560", "Q4989906",
               "Q811165", "Q57821", "Q12280", "Q12518", "Q82117"),
        europeana_providers=r"heritage|monument|denkmal|architect|archaeolog|carare",
    ),
    "bibliotheken": Segment(
        "Bibliotheken & Drucke",
        # Bibliothekar, Drucker, Verleger, Schriftsteller
        occupations=("Q182436", "Q175151", "Q2516866", "Q36180"),
        # Bibliothek, Buch, Verlag, Zeitung, Periodikum, literarisches Werk
        types=("Q7075", "Q571", "Q2085381", "Q11032", "Q1002697", "Q7725634"),
        europeana_providers=r"librar|bibliot|european library",
        europeana_types=("TEXT",),
    ),
    "museen": Segment(
        "Museen, Archive & Medien",
        # Künstler, bildender Künstler, Musiker, Schauspieler, Archivar, Fotograf,
        # Filmregisseur, Journalist
        occupations=("Q483501", "Q3391743", "Q639669", "Q33999", "Q635734", "Q33231", "Q2526255", "Q1930187"),
        # Museum, Kunstwerk, Skulptur, Gemälde, Theatergebäude, Opernhaus, Festival, Ausstellung,
        # Archiv, Dokument, Fotografie, Film, Kino, Hörfunksender, Rundfunkveranstalter
        types=("Q33506", "Q838948", "Q860861", "Q3305213", "Q24354", "Q153562", "Q132241", "Q464980",
               "Q166118", "Q49848", "Q125191", "Q11424", "Q41253", "Q14350", "Q15265344"),
        europeana_providers=r"museum|musée|museo|muzeum|albertina|gallery|galerie|archiv|archive"
                            r"|fotothek|photo|film|sound|audiovisual|media ?librar|mediathek",
        europeana_types=("3D", "VIDEO", "SOUND"),
    ),
    "politik": Segment(
        "Politik, Verwaltung, Militär",
        # Politiker, Diplomat, Monarch, Militärangehöriger, Aristokrat, Beamter, Richter, Rechtsanwalt
        occupations=("Q82955", "Q193391", "Q116", "Q47064", "Q2478141", "Q212238", "Q16533", "Q40348"),
        # Schlacht, Krieg, Belagerung, Verwaltungseinheit, Regierungsgebäude, Rathaus, Behörde,
        # Wahl, Partei, Vertrag, Aufstand, Protest, Truppenteil, Kaserne
        types=("Q178561", "Q198", "Q188055", "Q56061", "Q16831714", "Q543654", "Q327333", "Q40231", "Q7278",
               "Q131569", "Q124734", "Q273120", "Q176799", "Q131263"),
    ),
    "religion": Segment(
        "Religion",
        occupations=("Q2259532", "Q1234713", "Q219477", "Q733786"),  # Kleriker, Theologe, Missionar, Mönch
        # religiöses Gebäude, Kirchengebäude, Kloster, Moschee, Synagoge, Glaubensgemeinschaft, Friedhof
        types=("Q24398318", "Q16970", "Q44613", "Q32815", "Q34627", "Q1530022", "Q39614"),
    ),
    "wirtschaft": Segment(
        "Wirtschaft & Industrie",
        occupations=("Q131524", "Q43845", "Q806798"),  # Unternehmer, Geschäftsmann, Bankier
        # Gewerbebetrieb, Gesellschaft, Fabrik, Industrieanlage, Bergwerk, Brauerei, Bank, Mühle,
        # Markt, Messe, Bahnhof, Kraftwerk, Staudamm
        types=("Q4830453", "Q783794", "Q83405", "Q557685", "Q820477", "Q131734", "Q22687", "Q44494",
               "Q132510", "Q57305", "Q55488", "Q159719", "Q12323"),
    ),
    "bildung": Segment(
        "Bildung & Wissenschaft",
        # Wissenschaftler, Forscher, Hochschullehrer, Lehrer, Ingenieur, Erfinder, Arzt
        occupations=("Q901", "Q1650915", "Q1622272", "Q37226", "Q81096", "Q205375", "Q39631"),
        # Schule, Universität, Forschungsinstitut, Observatorium, Bildungseinrichtung
        types=("Q3914", "Q3918", "Q31855", "Q62832", "Q2385804"),
        europeana_providers=r"universit|academy|research|institut|science|biodiversity|botanic|herbar",
    ),
    "sport": Segment(
        "Sport",
        occupations=("Q2066131", "Q41583", "Q50995749"),  # Sportler, Trainer, Person des Sports
        types=("Q1076486", "Q847017", "Q16510064"),  # Sportstätte, Sportverein, Sportwettbewerb
    ),
}
OTHER = "sonstiges"
# Frühere Themen, die heute in einem anderen aufgehen (alte Links ?themen=…, Snapshots,
# Bild-Cache): Archive & Urkunden und Medien gehören seit 0.3.1 zu Museen.
ALIASES: dict[str, str] = {"archive": "museen", "medien": "museen"}
OTHER_TITLE = "Sonstiges"
TITLES: dict[str, str] = {**{k: s.title for k, s in SEGMENTS.items()}, OTHER: OTHER_TITLE}

# Wurzelklasse -> Themen (eine Klasse kann zu mehreren gehören, z. B. Kirchengebäude)
OCCUPATION_SEGMENTS: dict[str, tuple[str, ...]] = {}
TYPE_SEGMENTS: dict[str, tuple[str, ...]] = {}
for _key, _seg in SEGMENTS.items():
    for _q in _seg.occupations:
        OCCUPATION_SEGMENTS[_q] = (*OCCUPATION_SEGMENTS.get(_q, ()), _key)
    for _q in _seg.types:
        TYPE_SEGMENTS[_q] = (*TYPE_SEGMENTS.get(_q, ()), _key)
SEGMENT_ROOTS: frozenset[str] = frozenset(OCCUPATION_SEGMENTS) | frozenset(TYPE_SEGMENTS)

# Denkmalstatus (P1435) mit beliebigem Wert
HERITAGE_SEGMENT = "architektur"
# Spuren bzw. Arten (Entry.kind) mit festen Themen (zusätzlich zu denen aus den Klassen);
# Bürgermeister stehen in der Personen-Spur, erkennbar an kind="buergermeister"
GROUP_SEGMENTS: dict[str, tuple[str, ...]] = {
    "zugehoerigkeit": ("politik",),
    "buergermeister": ("politik",),
    "sport": ("sport",),
}

# Farben im Zeitstrahl. Ähnliche Themen haben ähnliche Farben:
#   Gedächtnis und Kultur warm (Bibliotheken ocker, Museen/Archive/Medien orange,
#   Architektur ziegelrot), Gesellschaft rot bis violett (Politik, Religion),
#   Wissen und Arbeit grün bis blau (Bildung grün, Sport türkis, Wirtschaft blau).
THEME_COLORS: dict[str, str] = {
    "bibliotheken": "#a9773a",
    "museen": "#e08a00",
    "architektur": "#c4502f",
    "politik": "#d6336c",
    "religion": "#7048c4",
    "bildung": "#2e9e4f",
    "sport": "#159a9c",
    "wirtschaft": "#2b6cb0",
    OTHER: "#8a8a8a",
}
# Hat ein Eintrag mehrere Themen, bestimmt das erste dieser Liste die Farbe: spezifische
# vor allgemeinen (jede Kirche ist auch ein Bauwerk, also zählt Religion vor Architektur).
COLOR_PRIORITY = ("religion", "politik", "sport", "museen", "bildung", "wirtschaft", "bibliotheken",
                  "architektur")
# Reihenfolge in Legende und Filter: nach Farbfamilien
DISPLAY_ORDER = ("bibliotheken", "museen", "architektur", "politik", "religion", "bildung", "sport",
                 "wirtschaft", OTHER)
# Merkmal in den Zeilen von fetch_fields (neben den Fachgebiets-Merkmalen)
TAG_PREFIX = "thema:"


def tag(segment: str) -> str:
    return TAG_PREFIX + segment


def canonical(key: str) -> str:
    """Heutiger Schlüssel eines Themas (frühere über ALIASES); unbekannte bleiben, wie sie sind."""
    return ALIASES.get(key, key)


def normalize(keys) -> tuple[str, ...]:
    """Bekannte Themen in der Reihenfolge von SEGMENTS, frühere Schlüssel umgeleitet."""
    found = {canonical(k) for k in keys}
    return tuple(k for k in SEGMENTS if k in found)


def parse_segments(rows: list[dict]) -> dict[str, tuple[str, ...]]:
    """Zeilen aus ``fetch_fields`` (item, tag) -> QID: Themen in der Reihenfolge von SEGMENTS."""
    found: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        item = row.get("item", {}).get("value", "")
        value = row.get("tag", {}).get("value", "")
        key = canonical(value[len(TAG_PREFIX):]) if value.startswith(TAG_PREFIX) else ""
        if item and key in SEGMENTS:
            found[item.rsplit("/", 1)[-1]].add(key)
    return {qid: tuple(k for k in SEGMENTS if k in segs) for qid, segs in found.items()}


def entry_segments(group: str, from_classes: tuple[str, ...], kind: str = "") -> tuple[str, ...]:
    """Themen eines Eintrags: aus den Klassen und fest je Spur bzw. Art; leer = „Sonstiges“."""
    segs = set(from_classes) | set(GROUP_SEGMENTS.get(group, ())) | set(GROUP_SEGMENTS.get(kind, ()))
    return tuple(k for k in SEGMENTS if k in segs)


def matches(segments: tuple[str, ...], selected: set[str], empty_means_all: bool = True) -> bool:
    """Mindestens ein gewähltes Thema (ohne Thema: „Sonstiges“ gewählt).

    ``empty_means_all``: nichts gewählt = alles (Tabelle, Bilder). Im Zeitstrahl gilt die
    Abwahl wörtlich: nichts gewählt = keine thematischen Einträge.
    """
    if not selected:
        return empty_means_all
    return bool(set(segments) & selected) or (OTHER in selected and not segments)


def primary(segments: tuple[str, ...]) -> str:
    """Thema für die Farbe (siehe COLOR_PRIORITY); ohne Thema OTHER."""
    return next((k for k in COLOR_PRIORITY if k in segments), OTHER)


def count(all_segments: list[tuple[str, ...]]) -> Counter:
    """Trefferzahl je Thema (Einträge ohne Thema unter „Sonstiges“)."""
    c: Counter = Counter()
    for segs in all_segments:
        c.update(segs or (OTHER,))
    return c


# --------------------------------------------------------------------------------------
# Europeana
# --------------------------------------------------------------------------------------
# Reihenfolge = Vorrang bei Datengebern, auf die mehrere Muster passen
# ("Leipzig University Library": Bibliothek vor Bildung; "Museum of Architecture …": Museum;
# "Media library of Art … of Humboldt University": Medien vor Bibliothek, Probeaufruf 06.12.2026)
_PROVIDER_ORDER = ("museen", "bibliotheken", "architektur", "bildung")
_PROVIDER_RE = {k: re.compile(SEGMENTS[k].europeana_providers, re.IGNORECASE) for k in _PROVIDER_ORDER}
# Allgemeine Aggregatoren sagen nichts über das Thema („Deutsche Digitale Bibliothek“ ist keine
# Bibliothek im Sinne des Themas); Fach-Aggregatoren wie „Archives Portal Europe“ dagegen schon
_GENERAL_AGGREGATORS = re.compile(r"digita\w* (library|bibliothek)|europeana|kulturpool|culture ?grid", re.IGNORECASE)


def europeana_segment(data_provider: str = "", provider: str = "", type_: str = "") -> str:
    """Thema eines Europeana-Objekts aus Datengeber, Aggregator und TYPE; sonst OTHER."""
    names = (data_provider, "" if _GENERAL_AGGREGATORS.search(provider or "") else provider)
    for name in names:
        for key in _PROVIDER_ORDER:
            if name and _PROVIDER_RE[key].search(name):
                return key
    for key, seg in SEGMENTS.items():
        if type_ in seg.europeana_types:
            return key
    return OTHER


def europeana_counts(facets: list[dict]) -> Counter:
    """Trefferzahl je Thema aus der Facette DATA_PROVIDER einer Suche (``profile=facets``).

    Näherung: Datengeber ohne erkennbares Thema zählen unter „Sonstiges“, auch wenn ihre
    Objekte über TYPE (z. B. TEXT) einem Thema zufielen.
    """
    c: Counter = Counter()
    for facet in facets:
        if facet.get("name") == "DATA_PROVIDER":
            for f in facet.get("fields", []):
                c[europeana_segment(f.get("label", ""))] += int(f.get("count", 0))
    return c
