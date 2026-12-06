"""Wiederkehrende Sportereignisse zusammenfassen und Einwohnerzahlen kubisch interpolieren."""

import json
from pathlib import Path

import pytest

from stadtgeschichte.timeline import cubic_interpolate
from stadtgeschichte.wikidata import SparqlResult, build_timeline, parse_ereignisse_in, series_candidates, series_stem

FIXTURES = Path(__file__).parent / "fixtures"
BS_SPORT_ENTRIES = 22  # 64 Items; Serien nur über aufeinanderfolgende Jahre


def rows(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))["results"]["bindings"]


# --- Serien ---------------------------------------------------------------------------


@pytest.mark.parametrize("label, stem", [
    ("Braunschweig Women’s Open 2009", "Braunschweig Women’s Open"),
    ("Deutsche Badmintonmeisterschaft 1980 – Herreneinzel", "Deutsche Badmintonmeisterschaft"),
    ("Kanuslalom-Weltmeisterschaften 1951", "Kanuslalom-Weltmeisterschaften"),
    ("2009 Braunschweig Open", "Braunschweig Open"),
    ("Schlacht bei Wolfenbüttel", ""),
    # Jahr mitten im Namen: der Rest gehört dazu (sonst wären es verschiedene Serien)
    ("water polo at the 1971 Mediterranean Games", "water polo at the Mediterranean Games"),
    ("taekwondo at the 2005 Summer Universiade", "taekwondo at the Summer Universiade"),
    ("2008–09 Turkish Basketball Cup", "Turkish Basketball Cup"),
    ("Fußball-Bundesliga 2009/10", "Fußball-Bundesliga"),
    ("Christopher Street Day 2017, Braunschweig", "Christopher Street Day"),
    ("Olympische Sommerspiele 1900/Leichtathletik – 100 m", "Olympische Sommerspiele"),
    # datierte Einzelereignisse sind keine Ausgaben
    ("Tötung des Reichsbannermann Kückelhahn in Wolfenbüttel am 7. Juni 1930", ""),
    ("assassination attempt on Alexander II on May 25, 1867", ""),
    ("Vertrag von Paris (1991)", ""),
    ("Belagerung von Braunschweig (1550)", ""),
])
def test_series_stem(label, stem):
    assert series_stem(label) == stem


@pytest.fixture(scope="module")
def braunschweig():
    return parse_ereignisse_in(rows("braunschweig_sport"), rows("braunschweig_serien"), group="sport")[0]


def test_women_open_is_one_bar_per_run_of_consecutive_years(braunschweig):
    # Ausgaben 2009–2012 und 2016–2021 (2020 fiel aus): zwei Bänder, getrennt an der Lücke 2013–2015
    open_ = sorted((e for e in braunschweig if "Women" in e.label), key=lambda e: e.start)
    assert [(e.kind, e.date_label) for e in open_] == [("serie", "2009 – 2012"), ("serie", "2016 – 2021")]
    e = open_[0]
    assert (e.shape, e.start, e.end) == ("range", "2009-01-01", "2012-12-31")
    assert e.description.startswith("4 Ausgabe(n): 2009, 2010, 2011, 2012")
    assert open_[1].description.startswith("5 Ausgabe(n): 2016, 2017, 2018, 2019, 2021")
    assert len({x.id for x in open_}) == 2
    # Serien-Item gefunden (Q50470306); es hat keinen Wikipedia-Artikel -> Wikidata
    assert (e.qid, e.has_wikipedia, e.wiki_url) == ("Q50470306", False, "https://www.wikidata.org/wiki/Q50470306")
    assert e.type_label == "wiederkehrende Sportveranstaltung (4 Ausgaben)"


def test_disciplines_count_as_one_edition_per_year(braunschweig):
    # 1968, 1977, 1982, 1988 liegen weit auseinander: je ein Eintrag mit allen Disziplinen
    dm = sorted((e for e in braunschweig if e.label.startswith("Deutsche Badmintonmeisterschaft")),
                key=lambda e: e.start)
    assert [e.label for e in dm] == [f"Deutsche Badmintonmeisterschaft {y}" for y in (1968, 1977, 1982, 1988)]
    e = dm[0]
    assert e.description == "1 Ausgabe(n): 1968; 6 Einträge in Wikidata"
    assert "wiederkehrend" not in e.type_label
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


def edition(qid, label, year, sport=True):
    row = {"item": {"value": f"http://www.wikidata.org/entity/{qid}"}, "itemLabel": {"value": label},
           "p585": {"value": f"{year}-06-01T00:00:00Z"}, "p585p": {"value": "11"}}
    if sport:
        row["sport"] = {"value": "http://www.wikidata.org/entity/Q2736"}
    return row


def test_editions_far_apart_stay_single_and_other_events_collapse_too():
    rows_ = [edition(f"Q{y}", f"Olympische Sommerspiele {y}", y) for y in (1900, 1924, 2024)]
    rows_ += [edition(f"Q{y + 1}", f"{y} Champs-Élysées Film Festival", y, sport=False) for y in range(2012, 2016)]
    rows_ += [edition("Q7", "Bürgermeisterwahl in Wolfenbüttel 2014", 2014, sport=False),
              edition("Q8", "Bürgermeisterwahl in Wolfenbüttel 2021", 2021, sport=False)]
    entries, _ = parse_ereignisse_in(rows_)
    by_label = {e.label: e for e in entries}
    # Olympia 1900, 1924, 2024: kein Band über 124 Jahre
    assert {"Olympische Sommerspiele 1900", "Olympische Sommerspiele 1924", "Olympische Sommerspiele 2024"} <= set(by_label)
    assert not any(e.kind == "serie" and "Olympische" in e.label for e in entries)
    # jährliches Filmfestival ohne Sportart: ein Band
    fest = by_label["Champs-Élysées Film Festival"]
    assert (fest.kind, fest.date_label) == ("serie", "2012 – 2015")
    assert fest.type_label == "wiederkehrende Veranstaltung (4 Ausgaben)"
    # Wahlen alle sieben Jahre bleiben einzeln
    assert {"Bürgermeisterwahl in Wolfenbüttel 2014", "Bürgermeisterwahl in Wolfenbüttel 2021"} <= set(by_label)


def test_series_also_collapse_without_series_query():
    """Fällt die Folgeabfrage aus, wird trotzdem zusammengefasst (Name aus den Ausgaben)."""
    entries, _ = parse_ereignisse_in(rows("braunschweig_sport"), None, group="sport")
    e = next(e for e in entries if e.label.startswith("Braunschweig Women"))
    assert e.kind == "serie" and e.date_label == "2009 – 2012"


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
