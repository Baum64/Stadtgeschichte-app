"""Koordinaten für die Karte: WKT lesen, Entfernung, Abfrage in Häppchen, Bauwerke ohne Datum."""

import pytest

from stadtgeschichte.segments import tag as segment_tag
from stadtgeschichte.wikidata import (
    ENTITY,
    SparqlResult,
    build_timeline,
    distance_km,
    fetch_coordinates,
    parse_point,
    parse_undated,
)


def test_parse_point():
    assert parse_point("Point(10.5333 52.1622)") == (52.1622, 10.5333)
    assert parse_point("Point(-1.5e-3 4)") == (4.0, -0.0015)
    assert parse_point("<http://www.wikidata.org/entity/Q405> Point(1 2)") is None  # Mond
    assert parse_point("kaputt") is None


def test_distance():
    wolfenbuettel, braunschweig = (52.1622, 10.5333), (52.2689, 10.5268)
    assert distance_km(wolfenbuettel, braunschweig) == pytest.approx(11.9, abs=0.2)
    assert distance_km(wolfenbuettel, wolfenbuettel) == 0


def test_fetch_coordinates_batches_and_takes_first_value():
    class Client:
        def __init__(self):
            self.queries = []

        def sparql(self, query, **kw):
            self.queries.append(query)
            return SparqlResult([
                {"item": {"value": ENTITY + "Q1"}, "coord": {"value": "Point(10 52)"}},
                {"item": {"value": ENTITY + "Q1"}, "coord": {"value": "Point(11 53)"}},
            ], "test")

    c = Client()
    coords = fetch_coordinates([f"Q{i}" for i in range(1, 501)] + ["Q1", "kaputt"], c)
    assert len(c.queries) == 2 and coords == {"Q1": (52.0, 10.0)}


# --- Bauwerke ohne Datum (nur Karte) ---------------------------------------------------

def _row(qid, label, coord, **extra):
    row = {"item": {"value": ENTITY + qid}, "itemLabel": {"value": label}, "coord": {"value": coord}}
    row.update({k: {"value": v} for k, v in extra.items()})
    return row


UNDATED = [
    _row("Q142842486", "Hauptfriedhof Wolfenbüttel", "Point(10.55108 52.16218)", typeLabel="Friedhof"),
    _row("Q142842486", "Hauptfriedhof Wolfenbüttel", "Point(10.6 52.2)", typeLabel="Friedhof"),
    _row("Q18816477", "Oker in Wolfenbüttel", "Point(10.53 52.16)", typeLabel="Fluss"),
    _row("Q2316704", "St.-Petrus-Kirche", "Point(10.52 52.15)",
         dewiki="https://de.wikipedia.org/wiki/St.-Petrus-Kirche_(Wolfenb%C3%BCttel)"),
]


def test_parse_undated_keeps_only_themed_items_with_first_coordinate():
    themes = {"Q142842486": ("architektur",), "Q2316704": ("religion", "architektur")}
    found = parse_undated(UNDATED, themes, skip=set())
    assert [e.qid for e, _ in found] == ["Q142842486", "Q2316704"]  # Fluss ohne Thema fällt weg
    cemetery, point = found[0]
    assert point == (52.16218, 10.55108)
    assert cemetery.id == "undatiert:Q142842486" and cemetery.start == "" and cemetery.group == "bauwerke"
    assert cemetery.segments == ("architektur",) and not cemetery.has_wikipedia
    assert found[1][0].has_wikipedia
    # schon im Zeitstrahl: nicht doppelt
    assert [e.qid for e, _ in parse_undated(UNDATED, themes, skip={"Q2316704"})] == ["Q142842486"]


def test_build_timeline_puts_undated_on_the_map_only():
    felder = [{"item": {"value": ENTITY + "Q142842486"}, "x": {"value": ENTITY + "Q1"},
               "tag": {"value": segment_tag("architektur")}}]
    results = {"bauwerke_undatiert": SparqlResult(UNDATED, "test")}
    assert build_timeline("Q4122", results).undated == []  # ohne Themen noch nichts
    results["felder"] = SparqlResult(felder, "test")
    tl = build_timeline("Q4122", results)
    assert [e.qid for e, _ in tl.undated] == ["Q142842486"]
    assert all(e.start for e in tl.entries)
