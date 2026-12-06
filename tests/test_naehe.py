"""„In der Nähe“ offline: Geosuche, Jahre aus Wikidata, Umkreis-Regel, Zeitpunkt."""

import ast
import collections
from pathlib import Path

from stadtgeschichte import naehe
from stadtgeschichte.i18n import use_lang
from stadtgeschichte.naehe import Place
from stadtgeschichte.wikidata import SparqlResult, fetch_place_dates
from test_sources import client
from test_http import Response

API = "https://de.wikipedia.org/w/api.php"
GEO = {"query": {"pages": [
    {"title": "Schloss Wolfenbüttel", "coordinates": [{"lat": 52.1627, "lon": 10.5299, "dist": 480.2}],
     "pageprops": {"wikibase_item": "Q2"}, "description": "Schloss in Niedersachsen"},
    {"title": "Marienkirche (Wolfenbüttel)", "coordinates": [{"lat": 52.1619, "lon": 10.5375, "dist": 49.4}],
     "pageprops": {"wikibase_item": "Q3"}},
    {"title": "Ohne Koordinaten"},
]}}


def test_fetch_nearby_sorted_by_distance(tmp_path):
    http, session = client({API: [Response(data=GEO)]}, tmp_path)
    places = naehe.fetch_nearby(52.16222, 10.53694, "de", http)
    assert [p.title for p in places] == ["Marienkirche (Wolfenbüttel)", "Schloss Wolfenbüttel"]
    assert places[1].url == "https://de.wikipedia.org/wiki/Schloss_Wolfenbüttel" and places[1].qid == "Q2"
    params = session.calls[0][2]["params"]
    assert params["ggsradius"] == 10_000 and params["ggslimit"] == 500
    assert params["ggscoord"] == params["codistancefrompoint"] == "52.1622|10.5369"  # gerundet: ein Cache-Eintrag


def row(qid, prop, year):
    return {"item": {"value": f"http://www.wikidata.org/entity/{qid}"},
            "prop": {"value": f"http://www.wikidata.org/prop/direct/{prop}"}, "jahr": {"value": str(year)}}


def test_parse_dates():
    rows = [row("Q1", "P571", 1283), row("Q1", "P571", 1300), row("Q1", "P576", 1944),
            row("Q2", "P585", 1626),  # Ereignis: Zeitpunkt ist Beginn und Ende
            row("Q3", "P580", 1500), row("Q3", "P585", 1490),
            {"item": {"value": "x/Q4"}, "prop": {"value": "x/P571"}, "jahr": {"value": ""}}]
    assert naehe.parse_dates(rows) == {"Q1": (1283, 1944), "Q2": (1626, 1626), "Q3": (1490, None)}


def test_fetch_place_dates_in_batches():
    class Fake:
        calls = []

        def sparql(self, query, prefer=""):
            self.calls.append(query)
            return SparqlResult([row("Q1", "P571", 1283)], "fake")

    fake = Fake()
    rows = fetch_place_dates([f"Q{i}" for i in range(1, 402)] + ["kaputt"], fake)
    assert len(fake.calls) == 2 and len(rows) == 2 and "wdt:P576" in fake.calls[0]


def place(title, dist, start=None, end=None):
    return Place(title, f"https://de.wikipedia.org/wiki/{title}", 52.0, 10.0, dist, start=start, end=end)


def test_within_keeps_at_least_25_nearest():
    places = [place(f"P{i}", i * 100) for i in range(1, 41)]  # 100 m … 4 km
    assert len(naehe.within(places, 800)) == 25  # nur 8 im Radius: die 25 nächsten
    assert len(naehe.within(places, 3000)) == 30
    assert len(naehe.within(places[:10], 800)) == 10


def test_standing_epoch_and_labels():
    schloss = place("Schloss", 480, 1283)
    abgerissen = place("Tor", 200, 1600, 1800)
    unbekannt = place("Haus", 50)
    assert schloss.standing(1750) and abgerissen.standing(1750) and not abgerissen.standing(1801)
    assert not unbekannt.standing(1750)
    assert schloss.epoch[0] == "Mittelalter (bis 1499)" and abgerissen.epoch[0] == "Frühe Neuzeit (1500–1799)"
    assert unbekannt.epoch == naehe.NO_DATE and place("Neu", 1, 1990).epoch[0] == "seit 1946"
    with use_lang("de"):
        assert schloss.years == "seit 1283" and abgerissen.years == "1600–1800" and unbekannt.years == ""
        assert naehe.distance_label(483) == "480 m" and naehe.distance_label(2500) == "2,5 km"
    with use_lang("en"):
        assert naehe.distance_label(2500) == "2.5 km" and place("X", 1, None, 1900).years == "until 1900"


def test_search_places_keeps_order_and_needs_coordinates(tmp_path):
    data = {"query": {"pages": [
        {"title": "Wolfenbüttel", "index": 2, "coordinates": [{"lat": 52.16, "lon": 10.53}]},
        {"title": "Lessinghaus (Wolfenbüttel)", "index": 1, "coordinates": [{"lat": 52.1636, "lon": 10.5301}],
         "description": "Museum in Wolfenbüttel"},
        {"title": "Gotthold Ephraim Lessing", "index": 0},
    ]}}
    http, _ = client({API: [Response(data=data)]}, tmp_path)
    found = naehe.search_places("Lessinghaus Wolfenbüttel", "de", http)
    assert [p.title for p in found] == ["Lessinghaus (Wolfenbüttel)", "Wolfenbüttel"]


def test_translation_keys_are_unique():
    """Doppelte Schlüssel im Wörterbuch überschreiben sich still."""
    tree = ast.parse(Path(naehe.__file__).with_name("i18n.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict) and len(node.keys) > 50:
            keys = [k.value for k in node.keys if isinstance(k, ast.Constant)]
            assert [k for k, n in collections.Counter(keys).items() if n > 1] == []
