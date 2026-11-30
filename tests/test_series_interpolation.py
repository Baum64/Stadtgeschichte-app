"""Wiederkehrende Sportereignisse zusammenfassen und Einwohnerzahlen kubisch interpolieren."""

import json
from pathlib import Path

import pytest

from stadtgeschichte.timeline import cubic_interpolate
from stadtgeschichte.wikidata import SparqlResult, build_timeline, parse_ereignisse_in, series_candidates, series_stem

FIXTURES = Path(__file__).parent / "fixtures"
BS_SPORT_ENTRIES = 13


def rows(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))["results"]["bindings"]


# --- Serien ---------------------------------------------------------------------------


@pytest.mark.parametrize("label, stem", [
    ("Braunschweig Women’s Open 2009", "Braunschweig Women’s Open"),
    ("Deutsche Badmintonmeisterschaft 1980 – Herreneinzel", "Deutsche Badmintonmeisterschaft"),
    ("Kanuslalom-Weltmeisterschaften 1951", "Kanuslalom-Weltmeisterschaften"),
    ("2009 Braunschweig Open", "Braunschweig Open"),
    ("Schlacht bei Wolfenbüttel", ""),
])
def test_series_stem(label, stem):
    assert series_stem(label) == stem


@pytest.fixture(scope="module")
def braunschweig():
    return parse_ereignisse_in(rows("braunschweig_sport"), rows("braunschweig_serien"), group="sport")[0]


def test_women_open_is_one_bar(braunschweig):
    open_ = [e for e in braunschweig if "Women" in e.label]
    assert len(open_) == 1, [e.label for e in open_]
    e = open_[0]
    assert (e.kind, e.shape, e.start, e.end) == ("serie", "range", "2009-01-01", "2021-12-31")
    assert e.date_label == "2009 – 2021"
    assert e.description.startswith("9 Ausgabe(n): 2009, 2010")
    # Serien-Item gefunden (Q50470306); es hat keinen Wikipedia-Artikel -> Wikidata
    assert (e.qid, e.has_wikipedia, e.wiki_url) == ("Q50470306", False, "https://www.wikidata.org/wiki/Q50470306")


def test_disciplines_count_as_one_edition_per_year(braunschweig):
    e = next(e for e in braunschweig if e.label == "Deutsche Badmintonmeisterschaft")
    assert e.description == "4 Ausgabe(n): 1968, 1977, 1982, 1988; 24 Einträge in Wikidata"
    assert e.wiki_url.startswith("https://de.wikipedia.org/")


def test_series_without_series_item_links_newest_edition(braunschweig):
    e = next(e for e in braunschweig if e.label == "Nord/LB Open")
    assert e.wiki_url == "https://de.wikipedia.org/wiki/Nord/LB_Open_2010"


def test_no_single_editions_of_collapsed_series_remain(braunschweig):
    assert not any(e.label.startswith("Braunschweig Women") and e.kind != "serie" for e in braunschweig)
    assert len(braunschweig) == BS_SPORT_ENTRIES  # 64 Sport-Items -> wenige Einträge
    assert all(e.group == "sport" for e in braunschweig)


def test_non_sport_events_stay_single():
    # Wolfenbüttel: Bürgermeisterwahlen (ohne P641) bleiben einzelne Einträge
    entries, _ = parse_ereignisse_in(rows("wolfenbuettel_ereignisse_in"), rows("wolfenbuettel_serien"))
    assert not any(e.kind == "serie" for e in entries)
    assert len(entries) == 9  # Ereignisse ohne Sport (die Schwimm-DM 1953 steht in "sport")


def test_series_also_collapse_without_series_query():
    """Fällt die Folgeabfrage aus, wird trotzdem zusammengefasst (Name aus den Ausgaben)."""
    entries, _ = parse_ereignisse_in(rows("braunschweig_sport"), None, group="sport")
    e = next(e for e in entries if e.label.startswith("Braunschweig Women"))
    assert e.kind == "serie" and e.date_label == "2009 – 2021"


def test_series_candidates_only_from_sport_items():
    cand = series_candidates(rows("braunschweig_sport"))
    assert "Q50470306" in cand
    assert all(c.startswith("Q") for c in cand)
    assert series_candidates(rows("wolfenbuettel_sport")) == ["Q1203964"]  # Schwimm-DM 1953
    assert series_candidates(rows("wolfenbuettel_ereignisse_in")) == []  # ohne Sport


def test_build_timeline_uses_series_rows():
    res = {"sport": SparqlResult(rows("braunschweig_sport"), "x"),
           "serien": SparqlResult(rows("braunschweig_serien"), "x")}
    tl = build_timeline("Q2773", res)
    assert any(e.qid == "Q50470306" for e in tl.entries)
    assert tl.stats["sport"].found == 64
    assert all(e.group == "sport" for e in tl.entries)


# --- Kubische Interpolation -----------------------------------------------------------


def test_interpolation_passes_through_measurements():
    xs, ys = [2013.0, 2016.0, 2017.0, 2019.7, 2025.0], [51569, 52446, 52357, 52174, 52511]
    cx, cy = cubic_interpolate(xs, ys)
    for x, y in zip(xs, ys):
        i = min(range(len(cx)), key=lambda k: abs(cx[k] - x))
        assert cx[i] == pytest.approx(x) and cy[i] == pytest.approx(y)
    assert cx == sorted(cx) and cx[0] == 2013.0 and cx[-1] == 2025.0


def test_interpolation_does_not_overshoot():
    xs, ys = [0.0, 1.0, 1.1, 5.0], [0.0, 100.0, 100.0, 300.0]
    cx, cy = cubic_interpolate(xs, ys)
    for i in range(len(xs) - 1):
        lo, hi = sorted((ys[i], ys[i + 1]))
        seg = [y for x, y in zip(cx, cy) if xs[i] <= x <= xs[i + 1]]
        assert all(lo - 1e-9 <= y <= hi + 1e-9 for y in seg)


def test_interpolation_is_smooth_cubic_not_linear():
    cx, cy = cubic_interpolate([0.0, 1.0, 2.0, 3.0], [0.0, 1.0, 4.0, 9.0], points=30)
    mid = cy[min(range(len(cx)), key=lambda k: abs(cx[k] - 1.5))]
    assert mid != pytest.approx(2.5, abs=0.05)  # linear wäre 2,5; x² wäre 2,25


def test_interpolation_small_inputs_and_errors():
    assert cubic_interpolate([1.0], [5.0]) == ([1.0], [5.0])
    assert cubic_interpolate([1.0, 2.0], [5.0, 6.0]) == ([1.0, 2.0], [5.0, 6.0])
    with pytest.raises(ValueError):
        cubic_interpolate([1.0, 1.0, 2.0], [1.0, 2.0, 3.0])
    with pytest.raises(ValueError):
        cubic_interpolate([1.0, 2.0], [1.0])
