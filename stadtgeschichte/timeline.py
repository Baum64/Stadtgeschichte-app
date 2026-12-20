"""Zeitmodell: Wikidata-Zeitwerte in Intervalle umrechnen, Einträge, Zeitstrahl, Export.

Ohne Streamlit- und ohne Netzwerk-Abhängigkeit, damit alles offline testbar ist.

Jahreszählung
-------------
Intern wird **astronomisch** gezählt (Jahr 0 = 1 v. Chr., -1 = 2 v. Chr.), so wie der
Wikidata Query Service (WDQS) Zeitwerte nach XSD 1.1 ausliefert: Die JSON-API speichert
100 v. Chr. als ``-0100``, WDQS liefert denselben Wert als ``-0099``. Python-``datetime``
kann keine Jahre <= 0, deshalb wird mit Jahreszahlen und ISO-Strings gerechnet.

ISO-Strings haben die Form ``YYYY-MM-DD`` mit mindestens vier Ziffern und ``-`` für
Jahre <= 0, z. B. ``1118-01-01`` oder ``-0011-01-01`` (= 12 v. Chr.).
"""

from __future__ import annotations

import base64
import datetime as _dt
import html
import math
import re
from dataclasses import dataclass, field

from .felder import FIELDS
from .i18n import MONTHS, decade_suffix_tr, format_int, get_lang, ordinal_en, tr
from .segments import OTHER_TITLE, THEME_COLORS, TITLES, primary

# --------------------------------------------------------------------------------------
# Genauigkeiten
# --------------------------------------------------------------------------------------

PRECISION_DAY = 11
PRECISION_MONTH = 10
PRECISION_YEAR = 9
PRECISION_DECADE = 8
PRECISION_CENTURY = 7
PRECISION_MILLENNIUM = 6

PRECISION_WORDS = {
    14: "Sekunde",
    13: "Minute",
    12: "Stunde",
    11: "Tag",
    10: "Monat",
    9: "Jahr",
    8: "Jahrzehnt",
    7: "Jahrhundert",
    6: "Jahrtausend",
    5: "10.000 Jahre",
    4: "100.000 Jahre",
    3: "1 Million Jahre",
    2: "10 Millionen Jahre",
    1: "100 Millionen Jahre",
    0: "1 Milliarde Jahre",
}

# Jahrhundert-/Jahrtausend-Konvention für Jahreszahlen, die auf 00 bzw. 000 enden.
# False (Standard) = wie Wikibase selbst: "18. Jahrhundert" wird als +1800 gespeichert
#   und +1701 … +1800 als "18. Jahrhundert" angezeigt, +1700 als "17. Jahrhundert".
#   (Geprüft mit wbparsevalue/wbformatvalue, siehe README.)
# True = x00 als Beginn lesen: +1700 = 18. Jahrhundert (so speichern manche Importe).
# Jahre, die nicht auf 00 enden (z. B. +1750), sind in beiden Modi eindeutig.
CENTURY_X00_AS_START = False

_TIME_RE = re.compile(r"^\s*([+-]?)(\d{1,16})-(\d{2})-(\d{2})")


def parse_time(time: str, astronomical: bool = True) -> tuple[int, int, int]:
    """Zerlegt einen Wikidata-Zeitwert in (Jahr, Monat, Tag), Jahr astronomisch.

    Akzeptiert die Formen von WDQS (``+1118-01-01T00:00:00Z``), QLever (ohne ``+``)
    und der JSON-API (``+1118-00-00T00:00:00Z``, Monat/Tag 00 = unbekannt -> 1).

    ``astronomical=False`` für Werte aus der JSON-API, die kein Jahr 0 kennt
    (``-0100`` = 100 v. Chr. wird dann zu astronomisch -99).
    """
    m = _TIME_RE.match(time or "")
    if not m:
        raise ValueError(f"Unbekanntes Zeitformat: {time!r}")
    sign, y, mo, d = m.groups()
    year = int(y) * (-1 if sign == "-" else 1)
    if not astronomical and year < 0:
        year += 1
    month = min(max(int(mo), 1), 12)
    day = min(max(int(d), 1), days_in_month(year, month))
    return year, month, day


def is_leap(year: int) -> bool:
    """Schaltjahr im proleptischen Gregorianischen Kalender (astronomische Jahre)."""
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def days_in_month(year: int, month: int) -> int:
    if month == 2:
        return 29 if is_leap(year) else 28
    return 30 if month in (4, 6, 9, 11) else 31


def iso(year: int, month: int = 1, day: int = 1) -> str:
    """ISO-Datum mit Vorzeichen für Jahre <= 0, z. B. ``-0011-01-01``."""
    return f"{'-' if year < 0 else ''}{abs(year):04d}-{month:02d}-{day:02d}"


def parse_iso(value: str) -> tuple[int, int, int]:
    return parse_time(value, astronomical=True)


def year_label(year: int) -> str:
    """Astronomisches Jahr als Anzeige: 1118, 799, 12 v. Chr."""
    if year <= 0:
        return tr("{year} v. Chr.", year=_num(1 - year))
    return _num(year)


def _num(n: int) -> str:
    return format_int(n) if n >= 10000 else str(n)


def _ordinal_count(hist_year: int, size: int, x00_as_start: bool) -> int:
    """Nummer des Jahrhunderts/Jahrtausends für ein historisches Jahr >= 1."""
    if x00_as_start and hist_year % size == 0:
        return hist_year // size + 1
    return (hist_year - 1) // size + 1


def to_interval(
    time: str,
    precision: int,
    *,
    astronomical: bool = True,
    x00_as_start: bool | None = None,
) -> tuple[str, str, str]:
    """Rechnet einen Wikidata-Zeitwert mit Genauigkeit in ein Intervall um.

    Rückgabe ``(start, end, label)``: ``start`` und ``end`` sind ISO-Daten
    (astronomisch, ``end`` einschließlich), ``label`` ist die Anzeige in der aktuellen
    Sprache (``i18n``; unten die deutsche).

    ====  ===========  ==============================  ===================
    prec  Bedeutung    Intervall                       Anzeige
    ====  ===========  ==============================  ===================
    11    Tag          genau dieser Tag                3. März 1754
    10    Monat        ganzer Monat                    März 1754
    9     Jahr         1. Jan bis 31. Dez              1754
    8     Jahrzehnt    1750 bis 1759                   1750er Jahre
    7     Jahrhundert  1701 bis 1800                   18. Jahrhundert
    6     Jahrtausend  1001 bis 2000                   2. Jahrtausend
    ====  ===========  ==============================  ===================

    Genauigkeiten > 11 (Stunde, Minute, Sekunde) werden wie Tag behandelt,
    Genauigkeiten < 6 als Spanne von 10^(9-prec) Jahren um das Jahr.
    """
    if x00_as_start is None:
        x00_as_start = CENTURY_X00_AS_START
    year, month, day = parse_time(time, astronomical=astronomical)
    precision = int(precision)

    month_name = MONTHS[get_lang()][month - 1]
    if precision >= PRECISION_DAY:
        d = iso(year, month, day)
        return d, d, tr("{day}. {month} {year}", day=day, month=month_name, year=year_label(year))

    if precision == PRECISION_MONTH:
        return (
            iso(year, month, 1),
            iso(year, month, days_in_month(year, month)),
            f"{month_name} {year_label(year)}",
        )

    if precision == PRECISION_YEAR:
        return iso(year, 1, 1), iso(year, 12, 31), year_label(year)

    if precision == PRECISION_DECADE:
        if year >= 1:
            start = year - year % 10
            label = tr("{start}er Jahre", start=start, suffix=decade_suffix_tr(start))
            return iso(start, 1, 1), iso(start + 9, 12, 31), label
        bc = 1 - year  # historisches Jahr v. Chr.
        dec = bc - bc % 10  # z. B. 105 v. Chr. -> 100er Jahre v. Chr. (109–100 v. Chr.)
        start = 1 - (dec + 9)
        end = min(1 - dec, 0) if dec else 0
        label = tr("{start}er Jahre v. Chr.", start=_num(dec), suffix=decade_suffix_tr(dec))
        return iso(start, 1, 1), iso(end, 12, 31), label

    if precision in (PRECISION_CENTURY, PRECISION_MILLENNIUM):
        size = 100 if precision == PRECISION_CENTURY else 1000
        century = precision == PRECISION_CENTURY
        if year >= 1:
            n = _ordinal_count(year, size, x00_as_start)
            label = tr("{n}. Jahrhundert" if century else "{n}. Jahrtausend", n=n, ordinal=ordinal_en(n))
            return iso((n - 1) * size + 1, 1, 1), iso(n * size, 12, 31), label
        bc = 1 - year
        n = (bc - 1) // size + 1
        # n-tes Jahrhundert v. Chr. = n*100 v. Chr. bis (n-1)*100+1 v. Chr.
        label = tr("{n}. Jahrhundert v. Chr." if century else "{n}. Jahrtausend v. Chr.",
                   n=n, ordinal=ordinal_en(n))
        return iso(1 - n * size, 1, 1), iso(-(n - 1) * size, 12, 31), label

    # Noch gröber: 10.000 Jahre und mehr.
    size = 10 ** (9 - max(precision, 0))
    half = size // 2
    return iso(year - half, 1, 1), iso(year + half, 12, 31), tr("um {year}", year=year_label(year))


def precision_word(precision: int) -> str:
    word = PRECISION_WORDS.get(int(precision))
    return tr(word) if word else tr("Genauigkeit {precision}", precision=precision)


# --------------------------------------------------------------------------------------
# Zeitrechnung ohne datetime (für Jahre <= 0)
# --------------------------------------------------------------------------------------

MS_PER_DAY = 86_400_000


def days_from_civil(year: int, month: int, day: int) -> int:
    """Tage seit 1970-01-01 im proleptischen Gregorianischen Kalender (H. Hinnant)."""
    y = year - (1 if month <= 2 else 0)
    era = y // 400
    yoe = y - era * 400
    mp = month + (-3 if month > 2 else 9)
    doy = (153 * mp + 2) // 5 + day - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def iso_to_ms(value: str, end_of_day: bool = False) -> int:
    """Millisekunden seit 1970 (für vis.js/JavaScript, das auch negative Jahre kann)."""
    y, m, d = parse_iso(value)
    days = days_from_civil(y, m, d) + (1 if end_of_day else 0)
    return days * MS_PER_DAY - (1 if end_of_day else 0)


def iso_to_year(value: str, end_of_day: bool = False) -> float:
    """ISO-Datum als Jahreszahl mit Bruchteil, z. B. 1754-07-02 -> 1754.5."""
    y, m, d = parse_iso(value)
    first = days_from_civil(y, 1, 1)
    length = 366 if is_leap(y) else 365
    pos = days_from_civil(y, m, d) - first + (1 if end_of_day else 0)
    return y + pos / length


def cubic_interpolate(xs: list[float], ys: list[float], points: int = 300) -> tuple[list[float], list[float]]:
    """Monotone kubische Hermite-Interpolation (PCHIP, Fritsch-Carlson).

    Stückweise kubisch und stetig differenzierbar, aber ohne Überschwingen: Zwischen zwei
    Messwerten liegt die Kurve immer zwischen ihnen (ein natürlicher kubischer Spline
    würde bei ungleichmäßigen Stichtagen Werte erfinden). ``xs`` müssen streng steigen.
    Liefert ``points`` Stützstellen über den ganzen Bereich plus alle Messpunkte.
    """
    n = len(xs)
    if n != len(ys):
        raise ValueError("xs und ys müssen gleich lang sein")
    if n < 3:
        return list(xs), list(ys)
    h = [xs[i + 1] - xs[i] for i in range(n - 1)]
    if any(d <= 0 for d in h):
        raise ValueError("xs müssen streng steigen")
    delta = [(ys[i + 1] - ys[i]) / h[i] for i in range(n - 1)]
    m = [0.0] * n
    for k in range(1, n - 1):
        if delta[k - 1] * delta[k] > 0:
            w1, w2 = 2 * h[k] + h[k - 1], h[k] + 2 * h[k - 1]
            m[k] = (w1 + w2) / (w1 / delta[k - 1] + w2 / delta[k])
    # Ränder: Drei-Punkte-Formel, auf monotones Verhalten begrenzt (wie scipy.PchipInterpolator)
    for k, (h0, h1, d0, d1) in ((0, (h[0], h[1], delta[0], delta[1])), (n - 1, (h[-1], h[-2], delta[-1], delta[-2]))):
        s = ((2 * h0 + h1) * d0 - h0 * d1) / (h0 + h1)
        if s * d0 <= 0:
            s = 0.0
        elif d0 * d1 <= 0 and abs(s) > abs(3 * d0):
            s = 3 * d0
        m[k] = s
    out_x, out_y = [], []
    span = xs[-1] - xs[0]
    for i in range(n - 1):
        steps = max(2, int(points * h[i] / span))
        for j in range(steps):
            t = j / steps
            t2, t3 = t * t, t * t * t
            out_x.append(xs[i] + t * h[i])
            out_y.append((2 * t3 - 3 * t2 + 1) * ys[i] + (t3 - 2 * t2 + t) * h[i] * m[i]
                         + (-2 * t3 + 3 * t2) * ys[i + 1] + (t3 - t2) * h[i] * m[i + 1])
    out_x.append(xs[-1])
    out_y.append(ys[-1])
    return out_x, out_y


def today_iso() -> str:
    t = _dt.date.today()
    return iso(t.year, t.month, t.day)


# --------------------------------------------------------------------------------------
# Modell
# --------------------------------------------------------------------------------------

# Spuren in der Reihenfolge, in der sie im Zeitstrahl erscheinen: oben der Rahmen
# (Zugehörigkeit, Vorgänger) und die Ereignisse, darunter Bauwerke, Einwohner, Personen.
# Bürgermeister stehen bei den Personen (kind="buergermeister").
GROUPS: dict[str, str] = {
    "zugehoerigkeit": "Zugehörigkeit",
    "vorgaenger": "Vorgängersiedlungen",
    "ereignisse": "Ereignisse",
    "sport": "Sport",
    "bauwerke": "Bauwerke & Institutionen",
    "einwohner": "Einwohner",
    "personen": "Personen",
}
# Spuren, deren Einträge nach Thema gefärbt und gefiltert werden (der Rahmen nicht)
THEMED_GROUPS = ("ereignisse", "sport", "bauwerke", "personen")
# Beschriftung der Spur im Zeitstrahl, wenn sie vom Titel abweicht (Untergruppe)
LANE_LABELS: dict[str, str] = {"sport": "↳ Sport"}

# Farben je Spur (vis.js-Inline-Styles und Plotly).
GROUP_COLORS: dict[str, str] = {
    "einwohner": "#2f7ab9",
    "vorgaenger": "#8c6d46",
    "zugehoerigkeit": "#7b5ea7",
    "personen": "#c58a1f",
    "sport": "#5b9bd5",
    "ereignisse": "#2f7ab9",
    "bauwerke": "#3f9b57",
}


@dataclass(frozen=True)
class Entry:
    """Ein Eintrag im Zeitstrahl.

    ``start``/``end`` sind ISO-Daten (astronomisch, ``end`` einschließlich).
    ``end=None`` heißt: bis heute (offenes Ende, Anzeige "seit …").
    ``precision`` ist die gröbste beteiligte Genauigkeit.
    ``shape`` ist "point" (Tag/Monat/Jahr) oder "range" (Intervall, Jahrzehnt und gröber).
    """

    id: str
    label: str
    description: str
    kind: str
    start: str
    end: str | None
    precision: int
    date_label: str
    wiki_url: str
    wikidata_url: str
    group: str
    qid: str = ""
    shape: str = "point"
    type_label: str = ""
    has_wikipedia: bool = False
    # Weitere Links als (Name, URL), z. B. ("Europeana", …), ("DDB-Suche", …)
    links: tuple[tuple[str, str], ...] = ()
    # Bekanntheit (Personen: Zahl der Wikipedia-Sprachversionen), zum Auswählen der Top N
    weight: int = 0
    # QID der Vorgängersiedlung, aus deren Daten der Eintrag stammt ("" = die Stadt selbst)
    source: str = ""
    # Ist der Beginn bekannt? Gibt es ein bekanntes Ende, das sich vom Beginn unterscheidet
    # (oder das einzige Datum ist)? Für die Bauwerk-Pfeile, unabhängig vom Anzeigetext.
    start_known: bool = True
    end_known: bool = False
    # Fachgebiet für die Farbe (Schlüssel aus ``felder.FIELDS``, "" = ohne) und alle Gebiete
    field: str = ""
    fields: tuple[str, ...] = ()
    segments: tuple[str, ...] = ()  # Themen (segments.py); leer = Sonstiges

    @property
    def segment_titles(self) -> str:
        return ", ".join(tr(TITLES[s]) for s in self.segments) or tr(OTHER_TITLE)

    @property
    def field_titles(self) -> str:
        """"Religion, Wissenschaft & Ingenieurwesen", das Gebiet der Farbe zuerst."""
        return ", ".join(tr(FIELDS[f][0]) for f in self.fields)

    def link(self, *names: str) -> str:
        """Erste URL unter einem der Namen, sonst ""."""
        found = dict(self.links)
        return next((found[n] for n in names if n in found), "")

    @property
    def ongoing(self) -> bool:
        return self.end is None

    @property
    def fuzzy(self) -> bool:
        """Unscharf: nur Jahrzehnt, Jahrhundert oder gröber bekannt."""
        return self.precision <= PRECISION_DECADE

    @property
    def start_year(self) -> float:
        return iso_to_year(self.start)

    @property
    def end_year(self) -> float:
        return iso_to_year(self.end or today_iso(), end_of_day=True)

    @property
    def group_title(self) -> str:
        return tr(GROUPS.get(self.group, self.group))


@dataclass(frozen=True)
class DateValue:
    """Ein Zeitwert aus Wikidata: ISO-ähnlicher String + Genauigkeit."""

    time: str
    precision: int

    def interval(self) -> tuple[str, str, str]:
        return to_interval(self.time, self.precision)

    @property
    def year(self) -> float:
        return iso_to_year(self.interval()[0])


def make_entry(
    *,
    id: str,
    label: str,
    description: str,
    kind: str,
    group: str,
    wiki_url: str,
    wikidata_url: str,
    qid: str = "",
    point: DateValue | None = None,
    start: DateValue | None = None,
    end: DateValue | None = None,
    open_end: bool = True,
    type_label: str = "",
    has_wikipedia: bool = False,
    links: tuple[tuple[str, str], ...] = (),
    source: str = "",
) -> Entry | None:
    """Baut einen Eintrag aus Zeitpunkt oder Beginn/Ende.

    - Nur ``point``: Punkt bei Tag/Monat/Jahr, sonst Balken über das Intervall.
    - ``start`` (und optional ``end``): Balken. Ohne ``end`` und mit ``open_end`` bis heute
      ("seit …"); ohne ``open_end`` nur das Intervall des Beginns.
    - Nur ``end``: Punkt beim Ende ("bis …").
    Gibt ``None`` zurück, wenn kein Datum vorhanden ist.
    """
    common = dict(
        id=id, label=label, description=description, kind=kind, group=group,
        wiki_url=wiki_url, wikidata_url=wikidata_url, qid=qid,
        type_label=type_label, has_wikipedia=has_wikipedia, links=tuple(links), source=source,
    )
    if start is not None:
        s0, s1, s_label = start.interval()
        if end is not None:
            e0, e1, e_label = end.interval()
            if iso_to_year(e1) < iso_to_year(s0):  # Daten vertauscht: tolerant tauschen
                (s0, s1, s_label), (e0, e1, e_label) = (e0, e1, e_label), (s0, s1, s_label)
                start, end = end, start
            prec = min(start.precision, end.precision)
            if (s0, s1) == (e0, e1):
                shape = "point" if prec >= PRECISION_YEAR else "range"
                return Entry(start=s0, end=s1, precision=prec, date_label=s_label, shape=shape, **common)
            return Entry(start=s0, end=e1, precision=prec, date_label=f"{s_label} – {e_label}",
                         shape="range", end_known=True, **common)
        if open_end:
            return Entry(start=s0, end=None, precision=start.precision,
                         date_label=tr("seit {date}", date=s_label), shape="range", **common)
        point = start
    if point is not None:
        p0, p1, p_label = point.interval()
        shape = "point" if point.precision >= PRECISION_YEAR else "range"
        return Entry(start=p0, end=p1, precision=point.precision, date_label=p_label, shape=shape, **common)
    if end is not None:
        e0, e1, e_label = end.interval()
        shape = "point" if end.precision >= PRECISION_YEAR else "range"
        return Entry(start=e0, end=e1, precision=end.precision, date_label=tr("bis {date}", date=e_label),
                     shape=shape, start_known=False, end_known=True, **common)
    return None


@dataclass
class CityInfo:
    qid: str
    label: str
    description: str = ""
    country_label: str = ""
    country_qid: str = ""
    admin_labels: list[str] = field(default_factory=list)
    image_file: str = ""
    commons_category: str = ""
    coord: tuple[float, float] | None = None  # (lat, lon)
    wiki_url: str = ""
    history_url: str = ""
    history_label: str = ""
    links: tuple[tuple[str, str], ...] = ()  # Europeana/DDB, siehe wikidata.archive_links
    # Vorgängersiedlungen als (qid, Label, Wikipedia-URL, Datumstext)
    predecessors: list[tuple[str, str, str, str]] = field(default_factory=list)

    @property
    def wikidata_url(self) -> str:
        return f"https://www.wikidata.org/wiki/{self.qid}"

    @property
    def image_url(self) -> str:
        from urllib.parse import quote

        if not self.image_file:
            return ""
        return f"https://commons.wikimedia.org/wiki/Special:FilePath/{quote(self.image_file)}?width=800"

    @property
    def image_page_url(self) -> str:
        from urllib.parse import quote

        if not self.image_file:
            return ""
        return f"https://commons.wikimedia.org/wiki/File:{quote(self.image_file.replace(' ', '_'))}"


@dataclass
class CategoryStats:
    """Kennzahlen je Abfrage, z. B. für die Datenlage-Übersicht."""

    rows: int = 0
    found: int = 0
    dated: int = 0
    precisions: dict[int, int] = field(default_factory=dict)


@dataclass
class Timeline:
    city: CityInfo
    entries: list[Entry] = field(default_factory=list)
    population: list[tuple[float, int, str]] = field(default_factory=list)  # (Jahr, Wert, Datum)
    errors: dict[str, str] = field(default_factory=dict)
    stats: dict[str, CategoryStats] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)
    has_fields: bool = False  # Fachgebiete geladen (sonst Farben je Spur)
    # Nur für die Karte: Bauwerke ohne Datum mit (lat, lon), nicht im Zeitstrahl (``start=""``)
    undated: list[tuple[Entry, tuple[float, float]]] = field(default_factory=list)

    def sorted_entries(self) -> list[Entry]:
        return sorted(self.entries, key=lambda e: (e.start_year, e.end_year, e.label))

    def year_range(self) -> tuple[int, int]:
        """Kleinster und größter Jahreswert aller Einträge und Einwohnerzahlen."""
        now = _dt.date.today().year
        starts = [e.start_year for e in self.entries] + [p[0] for p in self.population]
        ends = [e.end_year for e in self.entries] + [p[0] for p in self.population]
        if not starts:
            return now - 100, now
        # Ende einschließlich: 31.12.1814 -> 1815.0 -> Jahr 1814; laufend bis heute -> aktuelles Jahr
        return math.floor(min(starts)), max(now, math.floor(max(ends) - 1e-9))

    def to_timelinejs(self) -> dict:
        """Export im TimelineJS3-JSON-Format.

        Zugehörigkeiten werden zu ``eras`` (Hintergrund-Epochen), alles andere zu ``events``.
        Jahre sind astronomisch (TimelineJS rechnet mit JavaScript-Daten).
        """
        city = self.city
        title: dict = {
            "text": {
                "headline": city.label,
                "text": _p(city.description) + _p(_link(city.wiki_url or city.wikidata_url, "Wikipedia")),
            }
        }
        if city.image_url:
            title["media"] = {
                "url": city.image_url,
                "credit": _link(city.image_page_url, "Wikimedia Commons"),
                "link": city.image_page_url,
            }
        events, eras = [], []
        for e in self.sorted_entries():
            start = _tl_date(e.start, e.precision)
            end = _tl_date(e.end or today_iso(), e.precision) if (e.shape == "range" or e.ongoing) else None
            if e.group == "zugehoerigkeit":
                eras.append({
                    "start_date": start,
                    "end_date": end or _tl_date(e.end or e.start, e.precision),
                    "text": {"headline": e.label},
                })
                continue
            ev = {
                "unique_id": re.sub(r"[^A-Za-z0-9_-]", "-", e.id),
                "start_date": start,
                "display_date": e.date_label,
                "group": e.group_title,
                "text": {
                    "headline": _link(e.wiki_url, e.label),
                    "text": _p(e.description) + _p(tr("Genauigkeit: {precision}", precision=precision_word(e.precision)))
                    + _p(" · ".join([_link(e.wikidata_url, "Wikidata")] + [_link(u, n) for n, u in e.links])),
                },
            }
            if end:
                ev["end_date"] = end
            events.append(ev)
        out = {"title": title, "events": events}
        if eras:
            out["eras"] = eras
        return out


def _tl_date(value: str, precision: int) -> dict:
    y, m, d = parse_iso(value)
    out: dict = {"year": y}
    if precision >= PRECISION_MONTH:
        out["month"] = m
    if precision >= PRECISION_DAY:
        out["day"] = d
    return out


def _link(url: str, text: str) -> str:
    if not url:
        return html.escape(text)
    return f'<a href="{html.escape(url, quote=True)}" target="_blank">{html.escape(text)}</a>'


def _p(text: str) -> str:
    return f"<p>{text}</p>" if text else ""


def merge_duplicates(entries: list[Entry]) -> list[Entry]:
    """Führt Einträge desselben Items aus mehreren Kategorien zusammen.

    Für Ereignisse und Bauwerke (Kategorien 2–4) zählt das Wikidata-Item: Das erste
    Vorkommen gewinnt (Reihenfolge = Priorität: Ereignis an der Stadt, Ereignis in der
    Stadt, Bauwerk). Zugehörigkeit und Bürgermeister sind Statements an der Stadt; dort
    werden nur exakt gleiche Item/Zeitraum-Paare zusammengelegt (z. B. P1376 und P36).
    """
    seen: set[tuple] = set()
    out: list[Entry] = []
    for e in entries:
        if e.group in ("ereignisse", "sport", "bauwerke") and e.qid and e.kind != "stadt":
            key: tuple = ("item", e.qid)
        else:
            key = (e.group, e.qid or e.id, e.start, e.end, e.label)
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
    return out


# --------------------------------------------------------------------------------------
# Darstellung für vis-timeline (streamlit-vis-timeline)
# --------------------------------------------------------------------------------------


def _rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"


# Bauwerke: Pfeile an den Datenpunkten, ▶ = Beginn (Gründung/Bau), ◀ = Ende (Abriss/Auflösung).
# Balken sind genauso hoch wie die Pfeile; beide in derselben Farbe, die Form unterscheidet sie.
BUILDING_BAR_PX = 14
_ARROW_COLOR = GROUP_COLORS["bauwerke"]
_HALF = BUILDING_BAR_PX // 2
_ARROW_WIDTH = 9
_ARROW = "content:''; position:absolute; top:-1px; border-style:solid;"  # -1px: über dem Rahmen
_START_SHAPE = (f"border-width:{_HALF}px 0 {_HALF}px {_ARROW_WIDTH}px",
                f"border-color:transparent transparent transparent {_ARROW_COLOR}")
_END_SHAPE = (f"border-width:{_HALF}px {_ARROW_WIDTH}px {_HALF}px 0",
              f"border-color:transparent {_ARROW_COLOR} transparent transparent")
BUILDING_CSS = (
    # Punkte: der runde vis-Punkt wird zum Dreieck
    ".vis-item.vis-dot.bau-start,.vis-item.vis-dot.bau-ende{border-style:solid; border-radius:0;"
    " background:none;}"
    f".vis-item.vis-dot.bau-start{{{_START_SHAPE[0]} !important; {_START_SHAPE[1]} !important;}}"
    f".vis-item.vis-dot.bau-ende{{{_END_SHAPE[0]} !important; {_END_SHAPE[1]} !important;}}"
    # Balken: genau so hoch wie die Pfeile
    f".vis-item.vis-range.bau-balken{{height:{BUILDING_BAR_PX}px; box-sizing:border-box;}}"
    ".vis-item.vis-range.bau-balken .vis-item-content{padding:0 4px; font-size:11px;"
    f" line-height:{BUILDING_BAR_PX - 2}px;}}"
    # Pfeile an den Balkenenden, die Schrift weicht ihnen aus
    f".vis-item.vis-range.bau-von::before{{{_ARROW} left:-1px; {'; '.join(_START_SHAPE)};}}"
    f".vis-item.vis-range.bau-bis::after{{{_ARROW} right:-1px; {'; '.join(_END_SHAPE)};}}"
    f".vis-item.vis-range.bau-von .vis-item-content{{padding-left:{_ARROW_WIDTH + 3}px;}}"
    f".vis-item.vis-range.bau-bis .vis-item-content{{padding-right:{_ARROW_WIDTH + 3}px;}}"
    # Sehr kurze Balken: Pfeile treffen sich mit der Spitze in der Mitte, statt sich zu kreuzen
    f".vis-item.vis-range.bau-von.bau-bis::before{{left:min(-1px, calc(50% - {_ARROW_WIDTH}px));}}"
    f".vis-item.vis-range.bau-von.bau-bis::after{{right:min(-1px, calc(50% - {_ARROW_WIDTH}px));}}"
)


# Farben nach Thema: Punkte und Bauwerk-Pfeile bekommen ihre Farbe über die Klasse
# "thema-…" (vis gibt Inline-Styles nicht an den Punkt weiter).
def _theme_css() -> str:
    css = ".vis-item.vis-point.vis-selected{background-color:#fff785 !important;}"
    for key, color in THEME_COLORS.items():
        cls = f"thema-{key}"
        css += (f".vis-item.vis-dot.{cls}{{border-color:{color};}}"
                f".vis-item.vis-dot.bau-start.{cls}{{border-left-color:{color} !important;}}"
                f".vis-item.vis-dot.bau-ende.{cls}{{border-right-color:{color} !important;}}"
                f".vis-item.vis-range.bau-von.{cls}::before{{border-left-color:{color};}}"
                f".vis-item.vis-range.bau-bis.{cls}::after{{border-right-color:{color};}}")
    return css


THEME_CSS = _theme_css()


def vis_items(entries: list[Entry], compact_buildings: bool = False, by_theme: bool = False) -> list[dict]:
    """Einträge als vis.js-Items. Texte werden HTML-escaped (vis setzt sie als HTML).

    ``compact_buildings``: genau datierte Bauwerke ohne bekanntes Ende als Punkt beim Beginn
    statt als Balken bis heute. Mit Beginn und Ende bleibt es immer ein Balken.
    ``by_theme``: Ereignisse, Sport, Bauwerke und Personen nach Thema statt nach Spur färben
    (``segments.primary``), auch Punkte hinterlegen.
    """
    now_ms = iso_to_ms(today_iso(), end_of_day=True)
    items = []
    for e in entries:
        color = GROUP_COLORS.get(e.group, "#555555")
        themed = by_theme and e.group in THEMED_GROUPS
        theme = primary(e.segments) if themed else ""
        if themed:
            color = THEME_COLORS[theme]
        theme_class = f"thema-{theme}" if themed else ""
        label = html.escape(e.label)
        tooltip = (
            f"<b>{label}</b><br>{html.escape(e.date_label)}"
            f" <span style='color:#777'>({html.escape(precision_word(e.precision))})</span>"
        )
        if e.type_label:
            tooltip += f"<br><span style='color:#777'>{html.escape(e.type_label)}</span>"
        if e.description:
            tooltip += f"<br><i>{html.escape(e.description)}</i>"
        if themed:
            tooltip += f"<br>{html.escape(tr('Themen: {themes}', themes=e.segment_titles))}"
        tooltip += f"<br><span style='color:#777'>{html.escape(tr('Klick: Details und Links'))}</span>"
        item = {
            "id": e.id,
            "group": e.group,
            "start": iso_to_ms(e.start),
            "title": tooltip,
        }
        badge = _wiki_badge(e)
        building = e.group == "bauwerke"
        as_point = e.shape == "point" or (
            building and compact_buildings and not e.fuzzy and not e.end_known)
        if as_point:
            year = e.date_label if e.precision == PRECISION_YEAR else year_label(parse_iso(e.start)[0])
            muted = "#444" if themed else "#888"  # auf farbigem Grund dunkler
            content = label if year in e.label else f"{label} <span style='color:{muted}'>({html.escape(year)})</span>"
            item.update(type="point", content=content + badge)
            background = f" background-color:{_rgba(color, 0.3)}; border-radius:3px;" if themed else ""
            item["style"] = f"color:#222; border-color:{color};" + background + COMPACT_STYLE
            classes = [("bau-start" if e.start_known else "bau-ende") if building else "", theme_class]
            if any(classes):
                item["className"] = " ".join(c for c in classes if c)
            items.append(item)
            continue
        end_ms = now_ms if e.ongoing else iso_to_ms(e.end, end_of_day=True)
        item.update(type="range", end=max(end_ms, item["start"] + MS_PER_DAY))
        item["content"] = label + badge
        if e.fuzzy:
            # unscharf: hell und gestrichelt
            style = f"background-color:{_rgba(color, 0.18)}; border:1px dashed {color}; color:#222;"
        else:
            alpha = 0.4 if themed else 0.55  # heller, damit Schrift und W↗ lesbar bleiben
            style = f"background-color:{_rgba(color, alpha)}; border:1px solid {color}; color:#111;"
        if e.ongoing:
            style += (f"background-image:linear-gradient(to right, transparent 80%, "
                      f"{_rgba('#ffffff', 0.7)}); border-right-style:dotted;")
        item["style"] = style + COMPACT_STYLE
        if building:
            item["className"] = " ".join(["bau-balken"] + [
                name for name, has in (("bau-von", e.start_known), ("bau-bis", e.end_known)) if has])
        if theme_class:
            item["className"] = " ".join(c for c in (item.get("className"), theme_class) if c)
        items.append(item)
    return items


# Kompakte Zeilen: kleinere Schrift und Zeilenhöhe für alle Einträge (Inline-Style am Item,
# wird an den Inhalt vererbt). Eine Zeile ist so ~24 px statt ~36 px hoch. Mehr geht nicht:
# vis-timeline belegt für jeden Balken eine Zeile über seine ganze Dauer.
COMPACT_STYLE = " font-size:12px; line-height:12px;"
_WIKI_NAMES = {
    "https://de.wikipedia.org/": "Wikipedia (deutsch)",
    "https://en.wikipedia.org/": "Wikipedia (englisch)",
    "https://tr.wikipedia.org/": "Wikipedia (türkisch)",
}


def _wiki_badge(e: Entry) -> str:
    """Kleiner Link "W↗" zum Wikipedia-Artikel (öffnet in neuem Tab), nur wenn vorhanden."""
    if not e.has_wikipedia:
        return ""
    name = tr(next((n for prefix, n in _WIKI_NAMES.items() if e.wiki_url.startswith(prefix)), "Wikipedia"))
    return (
        f' <a href="{html.escape(e.wiki_url, quote=True)}" target="_blank" rel="noopener"'
        f' title="{name}" style="color:#1a5fb4; text-decoration:none; font-size:0.85em;'
        f' font-weight:600; margin-left:3px">W↗</a>'
    )


# --------------------------------------------------------------------------------------
# Ausdünnen: je Spur und Zeitabschnitt nur die bekanntesten Einträge
# --------------------------------------------------------------------------------------
# Die jüngere Geschichte ist in Wikidata viel dichter belegt (Mainz: 95 Einträge 1950–1999,
# 54 vor 1500). Der Zeitraum wird in gleich breite Abschnitte geteilt; je Spur und Abschnitt
# bleiben die bekanntesten, der Rest wird zu einer Zählmarke „+N“. Engerer Zeitraum =
# schmalere Abschnitte = mehr Einträge.
THIN_GROUPS = ("ereignisse", "sport", "bauwerke", "personen")
THIN_KEEP_KINDS = ("stadt", "buergermeister")  # Gründung, Ersterwähnung; Bürgermeister-Reihe
THIN_SLOTS = 20
MORE_PREFIX = "mehr:"


@dataclass(frozen=True)
class Hidden:
    """Ausgeblendete Einträge einer Spur in einem Zeitabschnitt [start, end) (Jahre)."""

    group: str
    start: float
    end: float
    entries: tuple[Entry, ...]

    @property
    def id(self) -> str:
        return f"{MORE_PREFIX}{self.group}:{self.years[0]}:{self.years[1]}"

    @property
    def years(self) -> tuple[int, int]:
        """Ganze Jahre, die der Abschnitt berührt (für den Zeitraum-Filter)."""
        return math.floor(self.start), max(math.floor(self.start), math.ceil(self.end) - 1)


def fame_key(e: Entry) -> tuple:
    """Bekannteste zuerst: Sitelinks, dann mit Wikipedia-Artikel, dann genauer datiert."""
    return (-e.weight, not e.has_wikipedia, -e.precision, e.start, e.id)


def thin_out(entries: list[Entry], start_year: float, end_year: float, limit: int,
             keep: frozenset[str] | set[str] = frozenset(), slots: int = THIN_SLOTS) -> tuple[list[Entry], list[Hidden]]:
    """Je Spur (``THIN_GROUPS``) und Zeitabschnitt höchstens ``limit`` Einträge.

    Abschnitt = Beginn des Eintrags; was vor ``start_year`` beginnt, zählt zum ersten.
    ``limit <= 0``: alles zeigen. ``keep``: IDs, die immer bleiben (z. B. die Auswahl).
    Rückgabe: (gezeigte Einträge in der alten Reihenfolge, ausgeblendete je Abschnitt).
    """
    if limit <= 0:
        return list(entries), []
    width = max((end_year - start_year) / slots, 1.0)
    buckets: dict[tuple[str, int], list[Entry]] = {}
    for e in entries:
        if e.group in THIN_GROUPS and e.kind not in THIN_KEEP_KINDS and e.id not in keep:
            slot = min(slots - 1, max(0, int((e.start_year - start_year) // width)))
            buckets.setdefault((e.group, slot), []).append(e)
    hidden: list[Hidden] = []
    hidden_ids: set[str] = set()
    order = list(GROUPS)
    for (group, slot), items in sorted(buckets.items(), key=lambda kv: (order.index(kv[0][0]), kv[0][1])):
        if len(items) <= limit:
            continue
        rest = sorted(items, key=fame_key)[limit:]
        hidden_ids.update(e.id for e in rest)
        hidden.append(Hidden(group, start_year + slot * width, min(end_year, start_year + (slot + 1) * width),
                             tuple(rest)))
    return [e for e in entries if e.id not in hidden_ids], hidden


MORE_CSS = (
    ".vis-item.vis-point.mehr{color:#555; font-size:11px; font-style:italic; cursor:zoom-in;}"
    ".vis-item.vis-dot.mehr{border-color:#999; border-style:dashed;}"
)
_MORE_NAMES = 8  # so viele Namen im Tooltip


def vis_more_items(hidden: list[Hidden]) -> list[dict]:
    """Zählmarken „+N“ für ``vis-timeline``, in der Mitte ihres Abschnitts."""
    items = []
    for h in hidden:
        names = [html.escape(e.label) for e in sorted(h.entries, key=fame_key)[:_MORE_NAMES]]
        if len(h.entries) > _MORE_NAMES:
            names.append("…")
        lo, hi = h.years
        tooltip = (
            "<b>" + html.escape(tr("{count} weitere: {lane}, {start}–{end}", count=len(h.entries),
                                   lane=tr(GROUPS.get(h.group, h.group)),
                                   start=year_label(lo), end=year_label(hi))) + "</b><br>"
            + "<br>".join(names)
            + f"<br><span style='color:#777'>{html.escape(tr('Klick: Zeitraum eingrenzen, dann erscheinen mehr'))}</span>"
        )
        items.append({
            "id": h.id, "group": h.group, "type": "point", "start": year_to_ms((h.start + h.end) / 2),
            "content": tr("+{count} weitere", count=len(h.entries)), "title": tooltip,
            "className": "mehr", "style": COMPACT_STYLE,
        })
    return items


POPULATION_ITEM_ID = "einwohner"
POPULATION_CLASS = "stadt-einwohnerkurve"
POPULATION_GROUP_CLASS = "stadt-einwohner"

# Maße der Einwohner-Spur in px. Kurve (im Eintrag) und Y-Achse (in der Spurbeschriftung)
# rechnen mit denselben Werten, damit Teilstriche und Messwerte auf gleicher Höhe liegen.
POPULATION_AXIS_MARGIN = 8  # vis-Option margin.axis: Abstand des Eintrags vom oberen Spurrand
POPULATION_HEIGHT = 84  # Höhe des Eintrags
POPULATION_ITEM_MARGIN = 3  # vis-Option margin.item.vertical
# vis macht die Spur so hoch: Abstand oben + Eintrag + halber Eintragsabstand
POPULATION_LANE_HEIGHT = POPULATION_AXIS_MARGIN + POPULATION_HEIGHT + POPULATION_ITEM_MARGIN / 2
_PLOT_TOP = 6  # y des obersten Teilstrichs im Eintrag
_PLOT_BOTTOM = POPULATION_HEIGHT - 4  # y der Nulllinie im Eintrag


def population_ticks(vmax: float) -> list[int]:
    """Runde Teilstriche von 0 bis zum ersten Wert ab ``vmax`` (höchstens vier Schritte)."""
    vmax = max(vmax, 1)
    magnitude = 10 ** math.floor(math.log10(vmax / 4))
    step = next(f * magnitude for f in (1, 2, 2.5, 5, 10, 20) if f * magnitude * 4 >= vmax)
    step = max(1, math.ceil(step))
    return [i * step for i in range(math.ceil(vmax / step) + 1)]


def _population_y(value: float, top: float) -> float:
    return _PLOT_BOTTOM - value / top * (_PLOT_BOTTOM - _PLOT_TOP)


def _short_number(value: int) -> str:
    """Kurzform für schmale Bildschirme: 20000 -> "20k", 2500000 -> "2,5M"."""
    for size, suffix in ((1_000_000, "M"), (1_000, "k")):
        if value >= size:
            text = f"{value / size:.2f}".rstrip("0").rstrip(".")
            return (text if get_lang() == "en" else text.replace(".", ",")) + suffix
    return str(value)


def _population_axis(title: str, vmax: float, compact: bool) -> str:
    """Spurbeschriftung der Einwohner-Spur: Titel und Y-Achse am rechten Rand der Spalte.

    Die Spalte steht beim Zoomen und Verschieben fest. Ihre feste Höhe hält die Spur auch
    dann offen, wenn die Kurve aus dem sichtbaren Zeitraum läuft (sonst springt alles
    darunter nach oben). Dazu Hilfslinien über die ganze Breite der Spur.
    """
    ticks = population_ticks(vmax)
    top = ticks[-1]
    ys = [POPULATION_AXIS_MARGIN + _population_y(v, top) for v in ticks]
    labels = "".join(
        f'<span class="ew-wert" style="top:{y - 6:.1f}px">'
        f"{_short_number(v) if compact else format_int(v)}</span>"
        for v, y in zip(ticks, ys)
    )
    line = f'<span class="ew-achse" style="top:{ys[-1]:.1f}px; height:{ys[0] - ys[-1]:.1f}px"></span>'
    label = f".vis-labelset .vis-label.{POPULATION_GROUP_CLASS}"
    width = 50 if compact else 134
    title_css = ("left:1px; top:0; bottom:0; writing-mode:vertical-rl; transform:rotate(180deg);"
                 " text-align:center; font-size:11px; line-height:13px;"
                 if compact else "left:5px; top:6px;")
    grid = ",".join(
        f"linear-gradient(rgba(0,0,0,0.08),rgba(0,0,0,0.08)) 0 {y - 0.5:.1f}px / 100% 1px no-repeat"
        for y in ys
    )
    css = (
        # überschreibt auch die hochkant gestellte Beschriftung der Handy-Ansicht
        f"{label} .vis-inner{{display:block; writing-mode:horizontal-tb; transform:none; padding:0;"
        f" width:{width}px; height:{POPULATION_LANE_HEIGHT}px;}}"
        f"{label} .ew-titel{{position:absolute; {title_css}}}"
        f"{label} .ew-wert{{position:absolute; right:7px; font-size:10px; line-height:12px;"
        " color:#666; white-space:nowrap;}"
        f"{label} .ew-wert::after{{content:''; position:absolute; right:-7px; top:6px; width:4px;"
        " border-top:1px solid #999;}"
        f"{label} .ew-achse{{position:absolute; right:0; border-right:1px solid #999;}}"
        f".vis-foreground .vis-group.{POPULATION_GROUP_CLASS}{{background:{grid};}}"
    )
    return f'<span class="ew-titel">{title}</span>{labels}{line}<style>{css}</style>'


def year_to_ms(year: float) -> int:
    """Jahreszahl mit Bruchteil (wie in ``Timeline.population``) in ms seit 1970."""
    y = math.floor(year)
    length = 366 if is_leap(y) else 365
    return int((days_from_civil(y, 1, 1) + (year - y) * length) * MS_PER_DAY)


def vis_population_item(population: list[tuple[float, int, str]]) -> dict | None:
    """Einwohnerkurve als Eintrag in der eigenen Spur "Einwohner".

    Der Eintrag reicht vom ersten bis zum letzten Stichtag; die Kurve ist ein SVG-Hintergrund
    mit ``preserveAspectRatio="none"`` über die volle Breite. Beim Zoomen und Verschieben
    dehnt vis den Eintrag mit der Zeitachse, also bleibt die Kurve exakt auf den richtigen
    Jahren. Linienstärke und Messpunkte verzerren dank ``vector-effect: non-scaling-stroke``
    nicht. Y-Achse von 0 bis zum obersten Teilstrich (``population_ticks``); beschriftet ist sie
    in der Spurbeschriftung (``vis_groups``), die Werte stehen im Tooltip.
    """
    if not population:
        return None
    xs, ys = [p[0] for p in population], [p[1] for p in population]
    vmax = max(ys) or 1
    color = GROUP_COLORS["einwohner"]
    lines = [f"{label}: {format_int(v)}" for _, v, label in population]
    if len(lines) > 25:
        lines = lines[:12] + ["…"] + lines[-12:]
    title = (f"<b>{html.escape(tr('Einwohner'))}</b> {html.escape(tr('(Wikidata, P1082)'))}<br>"
             + "<br>".join(html.escape(x) for x in lines))
    hint = tr("Linie: monotone kubische Interpolation · Klick: Details")
    title += f"<br><span style='color:#777'>{html.escape(hint)}</span>"
    if len(population) == 1:
        return {"id": POPULATION_ITEM_ID, "group": "einwohner", "type": "point", "start": year_to_ms(xs[0]),
                "content": f"{html.escape(tr('Einwohner: {value}', value=format_int(ys[0])))} "
                           f"({html.escape(population[0][2])})", "title": title,
                "style": "color:#222;" + COMPACT_STYLE}
    try:
        cx, cy = cubic_interpolate(xs, ys, points=400)
    except ValueError:
        cx, cy = xs, ys
    x0, x1 = xs[0], xs[-1]

    top = population_ticks(vmax)[-1]

    def pt(x, y):
        return f"{(x - x0) / (x1 - x0) * 1000:.2f},{_population_y(y, top):.2f}"

    line = "M" + " L".join(pt(x, y) for x, y in zip(cx, cy))
    area = line + f" L1000,{_PLOT_BOTTOM} L0,{_PLOT_BOTTOM} Z"
    dots = "".join(
        f'<path d="M{pt(x, y)} l0,0" stroke="{color}" stroke-width="6" stroke-linecap="round" '
        f'vector-effect="non-scaling-stroke"/>' for x, y in zip(xs, ys)
    )
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 {POPULATION_HEIGHT}" preserveAspectRatio="none">'
        f'<path d="{area}" fill="{_rgba(color, 0.15)}"/>'
        f'<path d="{line}" fill="none" stroke="{color}" stroke-width="2" vector-effect="non-scaling-stroke"/>'
        f"{dots}</svg>"
    )
    b64 = base64.b64encode(svg.encode()).decode()
    # Die Kurve kommt als CSS-Regel über eine Klasse, nicht als Inline-Style: vis zerlegt
    # Inline-Styles an ":" und ";" (auch bei jedem Neuzeichnen, z. B. beim Auswählen), und
    # eine Daten-URL enthält beides. Das <style>-Element im Inhalt setzt vis per innerHTML.
    css = (f".vis-item.{POPULATION_CLASS}{{background:url(data:image/svg+xml;base64,{b64}) "
           "no-repeat 0 0 / 100% 100% !important;}")
    return {
        "id": POPULATION_ITEM_ID,
        "group": "einwohner",
        "type": "range",
        "start": year_to_ms(x0),
        "end": year_to_ms(x1),
        "className": POPULATION_CLASS,
        # Ohne dies kappt vis breite Balken auf das Dreifache der Fensterbreite; die Kurve
        # würde in den gekappten Balken gestaucht und beim Verschieben gegen die Achse wandern.
        "limitSize": False,
        "content": f"<style>{css}</style>",
        "title": title,
        # ohne Rahmen: die Kurve reicht genau vom ersten bis zum letzten Stichtag
        "style": f"height:{POPULATION_HEIGHT}px; border-width:0; box-sizing:border-box; border-radius:0;",
    }


# Hochkant (Handy): kürzere Beschriftungen, weil eine Spur mindestens so hoch wie ihr Text ist
VERTICAL_LANE_LABELS: dict[str, str] = {"vorgaenger": "Vorgänger", "bauwerke": "Bauwerke", "sport": "Sport"}
VERTICAL_LABEL_CSS = (
    ".vis-labelset .vis-label .vis-inner{writing-mode:vertical-rl; transform:rotate(180deg);"
    " padding:4px 1px; font-size:11px; line-height:14px;}"
)


def vis_groups(entries: list[Entry], extra: tuple[str, ...] = (), vertical: bool = False,
               population: list[tuple[float, int, str]] | None = None, by_theme: bool = False) -> list[dict]:
    """Spuren in fester Reihenfolge; ``extra`` für Spuren ohne Entry (z. B. "einwohner").

    ``population``: Messwerte der Einwohner-Spur; ab zwei Werten bekommt sie eine Y-Achse.

    ``vertical``: Spurbeschriftungen um 90° gedreht (von unten nach oben), damit die linke
    Spalte auf schmalen Bildschirmen kaum Platz braucht.
    """
    present = {e.group for e in entries} | set(extra)
    labels = {**LANE_LABELS, **(VERTICAL_LANE_LABELS if vertical else {})}
    groups = [
        {"id": gid, "order": i, "content": tr(labels.get(gid, title))}
        for i, (gid, title) in enumerate(GROUPS.items())
        if gid in present
    ]
    # Die <style>-Elemente stecken in den Spurbeschriftungen: die sind immer im DOM,
    # Einträge außerhalb des sichtbaren Zeitraums dagegen nicht.
    for group in groups:
        if group["id"] == "einwohner" and population and len(population) > 1:
            group["content"] = _population_axis(group["content"], max(p[1] for p in population), vertical)
            group["className"] = POPULATION_GROUP_CLASS
        if group["id"] == "bauwerke":
            group["content"] += f"<style>{BUILDING_CSS}</style>"
    if groups:  # Zählmarken „+N weitere“
        groups[0]["content"] += f"<style>{MORE_CSS}</style>"
    if by_theme and groups:
        groups[0]["content"] += f"<style>{THEME_CSS}</style>"
    if vertical and groups:
        groups[0]["content"] += f"<style>{VERTICAL_LABEL_CSS}</style>"
    return groups
