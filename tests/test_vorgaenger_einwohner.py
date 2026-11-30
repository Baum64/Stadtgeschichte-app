"""Vorgängersiedlungen (Antakya -> Antiochia am Orontes) und die Einwohner-Spur im Zeitstrahl."""

import base64
import json
from pathlib import Path

import pytest

from stadtgeschichte.timeline import (
    POPULATION_ITEM_ID,
    iso_to_ms,
    population_ticks,
    vis_groups,
    vis_items,
    vis_population_item,
    year_to_ms,
)
from stadtgeschichte.wikidata import (
    MAX_PREDECESSORS,
    SparqlResult,
    build_timeline,
    fetch_predecessors,
    predecessor_qids,
)

FIXTURES = Path(__file__).parent / "fixtures"


def rows(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))["results"]["bindings"]


@pytest.fixture(scope="module")
def antakya():
    res = {p.stem[len("antakya_"):]: SparqlResult(rows(p.stem), "fixture") for p in FIXTURES.glob("antakya_*.json")}
    return build_timeline("Q80561", res)


# --- Vorgänger ------------------------------------------------------------------------


def test_predecessor_found_with_dates(antakya):
    assert [(q, lbl, d) for q, lbl, _u, d in antakya.city.predecessors] == [
        ("Q200441", "Antiochia am Orontes", "Mai 300 v. Chr. – 1268")]
    bar = next(e for e in antakya.entries if e.group == "vorgaenger")
    assert (bar.label, bar.start[:5], bar.end[:4], bar.shape) == ("Antiochia am Orontes", "-0299", "1268", "range")
    assert bar.type_label == "Vorgängersiedlung von Antakya"
    assert bar.wiki_url.startswith("https://de.wikipedia.org/")


def test_predecessor_entries_are_marked(antakya):
    from_pre = [e for e in antakya.entries if e.source == "Q200441" and e.group != "vorgaenger"]
    assert len(from_pre) > 100
    assert all(e.type_label.endswith("Vorgänger: Antiochia am Orontes") for e in from_pre)
    assert {e.group for e in from_pre} >= {"personen", "ereignisse"}
    # früheste Einträge sind jetzt antik
    assert antakya.sorted_entries()[0].start_year < -250


def test_city_entries_win_over_predecessor_duplicates():
    item = {"item": {"type": "uri", "value": "http://www.wikidata.org/entity/Q1"},
            "itemLabel": {"type": "literal", "value": "Tempel"},
            "p571": {"type": "literal", "value": "-0199-01-01T00:00:00Z"}, "p571p": {"type": "literal", "value": "9"}}
    pre = {"city": {"value": "http://www.wikidata.org/entity/Q9"}, "pre": {"value": "http://www.wikidata.org/entity/Q8"},
           "preLabel": {"value": "Alt-Stadt"}}
    res = {"bauwerke": SparqlResult([item], "x"), "vorgaenger": SparqlResult([pre], "x"),
           "bauwerke@Q8": SparqlResult([item], "x")}
    tl = build_timeline("Q9", res)
    temples = [e for e in tl.entries if e.qid == "Q1"]
    assert len(temples) == 1 and temples[0].source == ""
    # Vorgänger ohne Datum: kein Balken, aber im Kopf genannt
    assert not any(e.group == "vorgaenger" for e in tl.entries)
    assert tl.city.predecessors == [("Q8", "Alt-Stadt", "https://www.wikidata.org/wiki/Q8", "")]


class ChainClient:
    """Kette Q1 -> Q2 -> Q3 -> Q1 (Zyklus), dazu Q4 und Q5 als weitere Vorgänger von Q1."""

    links = {"1": ["2", "4", "5"], "2": ["3"], "3": ["1"], "4": [], "5": []}

    def __init__(self):
        self.calls = []

    def sparql(self, query):
        cities = [w[3:] for w in query.split("VALUES ?city {", 1)[1].split("}", 1)[0].split()]
        self.calls.append(cities)
        out = []
        for c in cities:
            for p in self.links.get(c.lstrip("Q"), []):
                out.append({"city": {"value": f"http://www.wikidata.org/entity/{c}"},
                            "pre": {"value": f"http://www.wikidata.org/entity/Q{p}"}})
        return SparqlResult(out, "fake")


def test_fetch_predecessors_follows_chain_without_cycles_and_limit():
    client = ChainClient()
    res = fetch_predecessors("Q1", client)
    qids = predecessor_qids(res.rows)
    assert qids[:3] == ["Q2", "Q4", "Q5"]
    assert "Q1" not in qids                     # Zyklus zurück zur Stadt wird ignoriert
    assert len(qids) <= MAX_PREDECESSORS
    assert client.calls[0] == ["Q1"] and client.calls[1][0] == "Q2"


# --- Einwohner-Spur -------------------------------------------------------------------


POP = [(2013.997, 51569, "31. Dezember 2013"), (2016.997, 52446, "31. Dezember 2016"),
       (2025.997, 52511, "31. Dezember 2025")]


def test_year_to_ms():
    assert year_to_ms(1970.0) == 0
    assert year_to_ms(2013.0) == iso_to_ms("2013-01-01")
    assert year_to_ms(-11.0) == iso_to_ms("-0011-01-01")


def test_population_item_spans_measurements_and_scales_with_zoom():
    item = vis_population_item(POP)
    assert item["id"] == POPULATION_ITEM_ID and item["group"] == "einwohner" and item["type"] == "range"
    assert (item["start"], item["end"]) == (year_to_ms(2013.997), year_to_ms(2025.997))
    style = item["style"]
    assert "height:84px" in style
    assert item["limitSize"] is False                       # vis darf den Balken nicht kappen
    # vis zerlegt Inline-Styles an ":"/";": jede Deklaration hat genau einen Doppelpunkt
    assert all(decl.count(":") == 1 for decl in style.split(";") if decl.strip())
    assert item["className"] == "stadt-einwohnerkurve"
    assert ".vis-item.stadt-einwohnerkurve{background:url(data:image/svg+xml;base64," in item["content"]
    svg = base64.b64decode(item["content"].split("base64,")[1].split(")")[0]).decode()
    assert 'preserveAspectRatio="none"' in svg and "non-scaling-stroke" in svg
    assert svg.count('stroke-linecap="round"') == 3        # ein Punkt je Messwert
    assert "31. Dezember 2025: 52.511" in item["title"]
    assert item["content"].startswith("<style>") and item["content"].endswith("</style>")


def test_population_item_edge_cases():
    assert vis_population_item([]) is None
    single = vis_population_item(POP[:1])
    assert single["type"] == "point" and "51.569" in single["content"]


def test_population_group_first():
    groups = vis_groups([], ("einwohner",))
    assert [g["id"] for g in groups] == ["einwohner"]


def test_population_ticks_are_round_and_cover_maximum():
    assert population_ticks(52511) == [0, 20000, 40000, 60000]
    assert population_ticks(4_400_000)[-1] >= 4_400_000
    for vmax in (1, 3, 7, 99, 1000, 1001, 52511, 999_999, 15_000_000):
        ticks = population_ticks(vmax)
        assert ticks[0] == 0 and ticks[-1] >= vmax and 2 <= len(ticks) <= 5
        assert len({b - a for a, b in zip(ticks, ticks[1:])}) == 1


def test_population_axis_in_group_label():
    group = vis_groups([], ("einwohner",), population=POP)[0]
    assert group["className"] == "stadt-einwohner"
    assert ">60.000</span>" in group["content"] and ">0</span>" in group["content"]
    assert ">60k</span>" in vis_groups([], ("einwohner",), vertical=True, population=POP)[0]["content"]
    # ein einzelner Messwert ist nur ein Punkt, ohne Achse
    assert "ew-wert" not in vis_groups([], ("einwohner",), population=POP[:1])[0]["content"]


def test_population_with_real_fixture():
    pop = build_timeline("Q4122", {"einwohner": SparqlResult(rows("wolfenbuettel_einwohner"), "x")}).population
    item = vis_population_item(pop)
    assert item and item["end"] > item["start"]
    assert len(vis_items([])) == 0


def test_no_inline_style_breaks_vis_parser():
    """vis zerlegt Inline-Styles an ";" und ":" – auch beim Neuzeichnen nach einem Klick."""
    tl = build_timeline("Q4122", {name: SparqlResult(rows(f"wolfenbuettel_{name}"), "x")
                                  for name in ("stammdaten", "bauwerke", "personen", "zugehoerigkeit", "ereignisse_in")})
    items = vis_items(tl.entries) + [vis_population_item(POP)]
    for item in items:
        for decl in item.get("style", "").split(";"):
            if decl.strip():
                assert decl.count(":") == 1, (item["id"], decl[:80])
