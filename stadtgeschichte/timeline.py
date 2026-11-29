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

import datetime as _dt
import html
import math
import re
from dataclasses import dataclass, field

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

MONATE = [
    "Januar", "Februar", "März", "April", "Mai", "Juni",
    "Juli", "August", "September", "Oktober", "November", "Dezember",
]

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
        return f"{_num(1 - year)} v. Chr."
    return _num(year)


def _num(n: int) -> str:
    return f"{n:,}".replace(",", ".") if n >= 10000 else str(n)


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
    (astronomisch, ``end`` einschließlich), ``label`` ist die deutsche Anzeige.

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

    if precision >= PRECISION_DAY:
        d = iso(year, month, day)
        return d, d, f"{day}. {MONATE[month - 1]} {year_label(year)}"

    if precision == PRECISION_MONTH:
        return (
            iso(year, month, 1),
            iso(year, month, days_in_month(year, month)),
            f"{MONATE[month - 1]} {year_label(year)}",
        )

    if precision == PRECISION_YEAR:
        return iso(year, 1, 1), iso(year, 12, 31), year_label(year)

    if precision == PRECISION_DECADE:
        if year >= 1:
            start = year - year % 10
            return iso(start, 1, 1), iso(start + 9, 12, 31), f"{start}er Jahre"
        bc = 1 - year  # historisches Jahr v. Chr.
        dec = bc - bc % 10  # z. B. 105 v. Chr. -> 100er Jahre v. Chr. (109–100 v. Chr.)
        start = 1 - (dec + 9)
        end = min(1 - dec, 0) if dec else 0
        return iso(start, 1, 1), iso(end, 12, 31), f"{_num(dec)}er Jahre v. Chr."

    if precision in (PRECISION_CENTURY, PRECISION_MILLENNIUM):
        size = 100 if precision == PRECISION_CENTURY else 1000
        word = "Jahrhundert" if precision == PRECISION_CENTURY else "Jahrtausend"
        if year >= 1:
            n = _ordinal_count(year, size, x00_as_start)
            return iso((n - 1) * size + 1, 1, 1), iso(n * size, 12, 31), f"{n}. {word}"
        bc = 1 - year
        n = (bc - 1) // size + 1
        # n-tes Jahrhundert v. Chr. = n*100 v. Chr. bis (n-1)*100+1 v. Chr.
        return iso(1 - n * size, 1, 1), iso(-(n - 1) * size, 12, 31), f"{n}. {word} v. Chr."

    # Noch gröber: 10.000 Jahre und mehr.
    size = 10 ** (9 - max(precision, 0))
    half = size // 2
    return iso(year - half, 1, 1), iso(year + half, 12, 31), f"um {year_label(year)}"


def precision_word(precision: int) -> str:
    return PRECISION_WORDS.get(int(precision), f"Genauigkeit {precision}")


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


def today_iso() -> str:
    t = _dt.date.today()
    return iso(t.year, t.month, t.day)


# --------------------------------------------------------------------------------------
# Modell
# --------------------------------------------------------------------------------------

# Spuren in der Reihenfolge, in der sie im Zeitstrahl erscheinen.
# Eine spätere Quelle "Bilder" (Europeana, DDB, Commons) wird hier als weitere Spur
# ergänzt; sie liefert normale Entry-Objekte mit group="bilder".
GROUPS: dict[str, str] = {
    "zugehoerigkeit": "Zugehörigkeit",
    "buergermeister": "Bürgermeister",
    "ereignisse": "Ereignisse",
    "bauwerke": "Bauwerke & Institutionen",
}

# Farben je Spur (vis.js-Inline-Styles und Plotly).
GROUP_COLORS: dict[str, str] = {
    "zugehoerigkeit": "#7b5ea7",
    "buergermeister": "#c0504d",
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
        return GROUPS.get(self.group, self.group)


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
        type_label=type_label, has_wikipedia=has_wikipedia,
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
                         shape="range", **common)
        if open_end:
            return Entry(start=s0, end=None, precision=start.precision, date_label=f"seit {s_label}",
                         shape="range", **common)
        point = start
    if point is not None:
        p0, p1, p_label = point.interval()
        shape = "point" if point.precision >= PRECISION_YEAR else "range"
        return Entry(start=p0, end=p1, precision=point.precision, date_label=p_label, shape=shape, **common)
    if end is not None:
        e0, e1, e_label = end.interval()
        shape = "point" if end.precision >= PRECISION_YEAR else "range"
        return Entry(start=e0, end=e1, precision=end.precision, date_label=f"bis {e_label}",
                     shape=shape, **common)
    return None


@dataclass
class CityInfo:
    qid: str
    label: str
    description: str = ""
    country_label: str = ""
    admin_labels: list[str] = field(default_factory=list)
    image_file: str = ""
    commons_category: str = ""
    coord: tuple[float, float] | None = None  # (lat, lon)
    wiki_url: str = ""
    history_url: str = ""
    history_label: str = ""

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
                    "text": _p(e.description) + _p(f"Genauigkeit: {precision_word(e.precision)}")
                    + _p(_link(e.wikidata_url, "Wikidata")),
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
        if e.group in ("ereignisse", "bauwerke") and e.qid and e.kind != "stadt":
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


def vis_items(entries: list[Entry]) -> list[dict]:
    """Einträge als vis.js-Items. Texte werden HTML-escaped (vis setzt sie als HTML)."""
    now_ms = iso_to_ms(today_iso(), end_of_day=True)
    items = []
    for e in entries:
        color = GROUP_COLORS.get(e.group, "#555555")
        label = html.escape(e.label)
        tooltip = (
            f"<b>{label}</b><br>{html.escape(e.date_label)}"
            f" <span style='color:#777'>({html.escape(precision_word(e.precision))})</span>"
        )
        if e.type_label:
            tooltip += f"<br><span style='color:#777'>{html.escape(e.type_label)}</span>"
        if e.description:
            tooltip += f"<br><i>{html.escape(e.description)}</i>"
        item = {
            "id": e.id,
            "group": e.group,
            "start": iso_to_ms(e.start),
            "title": tooltip,
        }
        if e.shape == "point":
            year = e.date_label if e.precision == PRECISION_YEAR else year_label(parse_iso(e.start)[0])
            content = label if year in e.label else f"{label} <span style='color:#888'>({html.escape(year)})</span>"
            item.update(type="point", content=content)
            item["style"] = f"color:#222; border-color:{color};"
        else:
            end_ms = now_ms if e.ongoing else iso_to_ms(e.end, end_of_day=True)
            item.update(type="range", end=max(end_ms, item["start"] + MS_PER_DAY), content=label)
            if e.fuzzy:
                # unscharf: hell und gestrichelt
                style = f"background-color:{_rgba(color, 0.18)}; border:1px dashed {color}; color:#222;"
            else:
                style = f"background-color:{_rgba(color, 0.55)}; border:1px solid {color}; color:#111;"
            if e.ongoing:
                style += (f"background-image:linear-gradient(to right, transparent 80%, "
                          f"{_rgba('#ffffff', 0.7)}); border-right-style:dotted;")
            item["style"] = style
        items.append(item)
    return items


def vis_groups(entries: list[Entry]) -> list[dict]:
    present = {e.group for e in entries}
    return [
        {"id": gid, "content": title, "order": i}
        for i, (gid, title) in enumerate(GROUPS.items())
        if gid in present
    ]
