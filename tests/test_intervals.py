"""to_interval und Zeitrechnung: alle Genauigkeiten, Jahre < 1000, v. Chr."""

import datetime as dt

import pytest

from stadtgeschichte.timeline import (
    DateValue,
    days_from_civil,
    iso_to_ms,
    iso_to_year,
    make_entry,
    parse_time,
    to_interval,
    year_label,
)


@pytest.mark.parametrize(
    "time, prec, expected",
    [
        # 11 Tag
        ("+1754-03-03T00:00:00Z", 11, ("1754-03-03", "1754-03-03", "3. März 1754")),
        # 12–14 (Stunde, Minute, Sekunde) wie Tag
        ("+1754-03-03T12:30:00Z", 14, ("1754-03-03", "1754-03-03", "3. März 1754")),
        # 10 Monat, inkl. Monatslängen und Schaltjahre
        ("+1754-03-01T00:00:00Z", 10, ("1754-03-01", "1754-03-31", "März 1754")),
        ("+1754-02-01T00:00:00Z", 10, ("1754-02-01", "1754-02-28", "Februar 1754")),
        ("+1756-02-01T00:00:00Z", 10, ("1756-02-01", "1756-02-29", "Februar 1756")),
        ("+1900-02-01T00:00:00Z", 10, ("1900-02-01", "1900-02-28", "Februar 1900")),
        ("+2000-02-01T00:00:00Z", 10, ("2000-02-01", "2000-02-29", "Februar 2000")),
        ("+1754-04-01T00:00:00Z", 10, ("1754-04-01", "1754-04-30", "April 1754")),
        # 9 Jahr
        ("+1754-01-01T00:00:00Z", 9, ("1754-01-01", "1754-12-31", "1754")),
        # 8 Jahrzehnt
        ("+1750-01-01T00:00:00Z", 8, ("1750-01-01", "1759-12-31", "1750er Jahre")),
        ("+1754-01-01T00:00:00Z", 8, ("1750-01-01", "1759-12-31", "1750er Jahre")),
        ("+1700-01-01T00:00:00Z", 8, ("1700-01-01", "1709-12-31", "1700er Jahre")),
        # 7 Jahrhundert (Wikibase: "18. Jahrhundert" wird als +1800 gespeichert)
        ("+1750-01-01T00:00:00Z", 7, ("1701-01-01", "1800-12-31", "18. Jahrhundert")),
        ("+1701-01-01T00:00:00Z", 7, ("1701-01-01", "1800-12-31", "18. Jahrhundert")),
        ("+1800-01-01T00:00:00Z", 7, ("1701-01-01", "1800-12-31", "18. Jahrhundert")),
        ("+1700-01-01T00:00:00Z", 7, ("1601-01-01", "1700-12-31", "17. Jahrhundert")),
        # 6 Jahrtausend (Wikibase: "2. Jahrtausend" = +2000)
        ("+2000-01-01T00:00:00Z", 6, ("1001-01-01", "2000-12-31", "2. Jahrtausend")),
        ("+1500-01-01T00:00:00Z", 6, ("1001-01-01", "2000-12-31", "2. Jahrtausend")),
    ],
)
def test_all_precisions(time, prec, expected):
    assert to_interval(time, prec) == expected


@pytest.mark.parametrize(
    "time, prec, expected",
    [
        ("+1700-01-01T00:00:00Z", 7, ("1701-01-01", "1800-12-31", "18. Jahrhundert")),
        ("+1800-01-01T00:00:00Z", 7, ("1801-01-01", "1900-12-31", "19. Jahrhundert")),
        ("+1750-01-01T00:00:00Z", 7, ("1701-01-01", "1800-12-31", "18. Jahrhundert")),
        ("+2000-01-01T00:00:00Z", 6, ("2001-01-01", "3000-12-31", "3. Jahrtausend")),
    ],
)
def test_century_x00_as_start(time, prec, expected):
    """Alternative Lesart: x00 als Beginn (1700 = 18. Jh.), z. B. für manche Importe."""
    assert to_interval(time, prec, x00_as_start=True) == expected


@pytest.mark.parametrize(
    "time, prec, expected",
    [
        # Jahre < 1000, mit und ohne führendes "+" (QLever lässt es weg)
        ("+0810-01-01T00:00:00Z", 9, ("0810-01-01", "0810-12-31", "810")),
        ("0799-01-01T00:00:00Z", 9, ("0799-01-01", "0799-12-31", "799")),
        ("+0050-01-01T00:00:00Z", 7, ("0001-01-01", "0100-12-31", "1. Jahrhundert")),
        ("+0005-06-15T00:00:00Z", 11, ("0005-06-15", "0005-06-15", "15. Juni 5")),
        ("+0960-01-01T00:00:00Z", 8, ("0960-01-01", "0969-12-31", "960er Jahre")),
        ("+0999-01-01T00:00:00Z", 6, ("0001-01-01", "1000-12-31", "1. Jahrtausend")),
    ],
)
def test_years_before_1000(time, prec, expected):
    assert to_interval(time, prec) == expected


@pytest.mark.parametrize(
    "time, prec, expected",
    [
        # WDQS zählt astronomisch: -0011 = 12 v. Chr. (Mainz, P571)
        ("-0011-01-01T00:00:00Z", 9, ("-0011-01-01", "-0011-12-31", "12 v. Chr.")),
        ("+0000-01-01T00:00:00Z", 9, ("0000-01-01", "0000-12-31", "1 v. Chr.")),
        ("-0099-07-11T00:00:00Z", 11, ("-0099-07-11", "-0099-07-11", "11. Juli 100 v. Chr.")),
        ("-0099-07-01T00:00:00Z", 10, ("-0099-07-01", "-0099-07-31", "Juli 100 v. Chr.")),
        # 5. Jh. v. Chr. = 500 bis 401 v. Chr. = astronomisch -499 bis -400
        ("-0499-01-01T00:00:00Z", 7, ("-0499-01-01", "-0400-12-31", "5. Jahrhundert v. Chr.")),
        ("-0450-01-01T00:00:00Z", 7, ("-0499-01-01", "-0400-12-31", "5. Jahrhundert v. Chr.")),
        ("-0099-01-01T00:00:00Z", 7, ("-0099-01-01", "0000-12-31", "1. Jahrhundert v. Chr.")),
        # 1. Jahrtausend v. Chr. = 1000 bis 1 v. Chr.
        ("-0999-01-01T00:00:00Z", 6, ("-0999-01-01", "0000-12-31", "1. Jahrtausend v. Chr.")),
        # 105 v. Chr. (astronomisch -104) -> 100er Jahre v. Chr. = 109 bis 100 v. Chr.
        ("-0104-01-01T00:00:00Z", 8, ("-0108-01-01", "-0099-12-31", "100er Jahre v. Chr.")),
    ],
)
def test_bce(time, prec, expected):
    assert to_interval(time, prec) == expected


def test_bce_decade_near_year_zero_does_not_cross_into_ad():
    start, end, label = to_interval("-0004-01-01T00:00:00Z", 8)
    assert label == "0er Jahre v. Chr."
    assert end == "0000-12-31"
    assert start == "-0008-01-01"


def test_json_api_format_without_year_zero():
    """JSON-API: -0100 = 100 v. Chr. (kein Jahr 0), Monat/Tag 00 = unbekannt."""
    assert parse_time("-0100-00-00T00:00:00Z", astronomical=False) == (-99, 1, 1)
    assert to_interval("-0100-00-00T00:00:00Z", 9, astronomical=False)[2] == "100 v. Chr."
    assert to_interval("+1118-00-00T00:00:00Z", 9) == ("1118-01-01", "1118-12-31", "1118")


def test_coarse_precisions_do_not_crash():
    for prec in range(0, 6):
        start, end, label = to_interval("-10000-01-01T00:00:00Z", prec)
        assert iso_to_year(start) <= -10000 <= iso_to_year(end)
        assert label.startswith("um ")


def test_invalid_time_raises():
    with pytest.raises(ValueError):
        to_interval("irgendwann", 9)


def test_year_label():
    assert year_label(1118) == "1118"
    assert year_label(0) == "1 v. Chr."
    assert year_label(-752) == "753 v. Chr."
    assert year_label(-9999) == "10.000 v. Chr."


def test_days_from_civil_matches_python_dates():
    epoch = dt.date(1970, 1, 1).toordinal()
    for d in [dt.date(1, 1, 1), dt.date(1118, 6, 30), dt.date(1582, 10, 15), dt.date(1900, 3, 1),
              dt.date(2000, 2, 29), dt.date(2026, 11, 29), dt.date(9999, 12, 31)]:
        assert days_from_civil(d.year, d.month, d.day) == d.toordinal() - epoch


def test_days_from_civil_before_year_one():
    assert days_from_civil(1970, 1, 1) == 0
    assert days_from_civil(0, 12, 31) == days_from_civil(1, 1, 1) - 1
    assert days_from_civil(0, 1, 1) == -719528  # 0000-01-01 proleptisch gregorianisch
    assert days_from_civil(-1, 12, 31) == days_from_civil(0, 1, 1) - 1


def test_ms_and_years():
    assert iso_to_ms("1970-01-02") == 86_400_000
    assert iso_to_ms("1970-01-01", end_of_day=True) == 86_400_000 - 1
    assert iso_to_ms("-0099-07-11") < iso_to_ms("0001-01-01") < 0
    assert iso_to_year("1754-01-01") == 1754.0
    assert iso_to_year("1754-12-31", end_of_day=True) == 1755.0
    assert iso_to_year("-0011-01-01") == -11.0


class TestMakeEntry:
    base = dict(id="x", label="X", description="", kind="k", group="ereignisse",
                wiki_url="", wikidata_url="")

    def test_exact_point(self):
        e = make_entry(point=DateValue("+1641-06-29T00:00:00Z", 11), **self.base)
        assert (e.shape, e.start, e.end, e.date_label) == ("point", "1641-06-29", "1641-06-29", "29. Juni 1641")
        assert not e.fuzzy

    def test_year_point(self):
        e = make_entry(point=DateValue("+1572-01-01T00:00:00Z", 9), **self.base)
        assert (e.shape, e.date_label) == ("point", "1572")

    def test_fuzzy_point_becomes_range(self):
        e = make_entry(point=DateValue("+1650-01-01T00:00:00Z", 7), **self.base)
        assert (e.shape, e.start, e.end, e.date_label) == ("range", "1601-01-01", "1700-12-31", "17. Jahrhundert")
        assert e.fuzzy

    def test_open_end_until_today(self):
        e = make_entry(start=DateValue("+1572-01-01T00:00:00Z", 9), **self.base)
        assert e.ongoing and e.end is None and e.date_label == "seit 1572"
        assert e.end_year >= dt.date.today().year

    def test_start_without_open_end_is_point(self):
        e = make_entry(start=DateValue("+1572-01-01T00:00:00Z", 9), open_end=False, **self.base)
        assert (e.shape, e.end) == ("point", "1572-12-31")

    def test_range(self):
        e = make_entry(start=DateValue("+1269-01-01T00:00:00Z", 9), end=DateValue("+1814-01-01T00:00:00Z", 9),
                       **self.base)
        assert (e.shape, e.start, e.end, e.date_label) == ("range", "1269-01-01", "1814-12-31", "1269 – 1814")

    def test_range_with_fuzzy_end(self):
        e = make_entry(start=DateValue("+1269-01-01T00:00:00Z", 9), end=DateValue("+1800-01-01T00:00:00Z", 7),
                       **self.base)
        assert e.precision == 7 and e.fuzzy and e.date_label == "1269 – 18. Jahrhundert"

    def test_swapped_dates_are_tolerated(self):
        e = make_entry(start=DateValue("+1900-01-01T00:00:00Z", 9), end=DateValue("+1800-01-01T00:00:00Z", 9),
                       **self.base)
        assert (e.start, e.end) == ("1800-01-01", "1900-12-31")

    def test_only_end(self):
        e = make_entry(end=DateValue("+1945-05-08T00:00:00Z", 11), **self.base)
        assert e.date_label == "bis 8. Mai 1945" and e.shape == "point"

    def test_no_date(self):
        assert make_entry(**self.base) is None
