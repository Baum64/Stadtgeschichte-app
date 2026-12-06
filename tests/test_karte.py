"""Koordinaten für die Karte: WKT lesen, Entfernung, Abfrage in Häppchen."""

import pytest

from stadtgeschichte.wikidata import ENTITY, SparqlResult, distance_km, fetch_coordinates, parse_point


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
