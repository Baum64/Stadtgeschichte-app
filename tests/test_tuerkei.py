"""Türkei: Suche, türkische Wikipedia/Labels als Rückfall, keine DDB-Suche außerhalb DE/AT."""

import json
from pathlib import Path

import pytest

from stadtgeschichte.timeline import vis_items
from stadtgeschichte.wikidata import (
    COUNTRIES,
    EU_COUNTRIES,
    Config,
    SparqlResult,
    build_timeline,
    countries_phrase,
    search_cities,
    wiki_url,
)

FIXTURES = Path(__file__).parent / "fixtures"


def rows(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))["results"]["bindings"]


def results(prefix):
    return {p.stem[len(prefix) + 1:]: SparqlResult(rows(p.stem), "fixture")
            for p in FIXTURES.glob(f"{prefix}_*.json") if not p.stem.endswith(("_suche", "_wbsearch", "_qlever"))}


@pytest.fixture(scope="module")
def izmir():
    return build_timeline("Q35997", results("izmir"))


class FakeClient:
    config = Config()

    def __init__(self, prefix):
        self.prefix = prefix
        self.queries = []

    def search_entities(self, text, limit=20):
        return json.loads((FIXTURES / f"{self.prefix}_wbsearch.json").read_text())["search"]

    def sparql(self, query):
        self.queries.append(query)
        return SparqlResult(rows(f"{self.prefix}_suche"), "fixture")


def test_search_finds_izmir_in_turkey():
    client = FakeClient("izmir")
    cities = search_cities("Izmir", client)
    assert cities[0].qid == "Q35997"
    assert (cities[0].country_qid, cities[0].country_label) == ("Q43", "Türkei")
    # Die Provinz Izmir (Q344490) ist keine Siedlung
    assert "Q344490" not in {c.qid for c in cities}
    # Länderfilter kommt aus der Konfiguration
    assert "VALUES ?country { " + " ".join(f"wd:{q}" for q in COUNTRIES) + " }" in client.queries[0]


def test_country_config():
    assert len(COUNTRIES) == 60 and len(EU_COUNTRIES) == 27 and not {"Q43", "Q212"} & EU_COUNTRIES
    assert tuple(COUNTRIES)[:2] == ("Q183", "Q40") and {"Q43", "Q212", "Q145", "Q39", "Q399", "Q227", "Q230"} <= set(COUNTRIES)
    # Mittelmeerküste Nordafrikas: Ägypten, Algerien, Libyen, Marokko, Tunesien
    assert tuple(COUNTRIES)[-10:-5] == ("Q79", "Q262", "Q1016", "Q1028", "Q948")
    assert tuple(COUNTRIES)[-5:] == ("Q16", "Q668", "Q884", "Q423", "Q17")  # Kanada, Indien, Korea, Japan
    assert Config().countries == tuple(COUNTRIES)
    assert Config.from_mapping({"countries": ["Q183", "q40", "kaputt"]}).countries == ("Q183", "Q40")
    # alle: Sammelbegriff statt Liste
    assert countries_phrase() == "Europa, der Türkei, Nordafrika, Kanada, Indien, Korea oder Japan"
    assert countries_phrase(list(reversed(COUNTRIES)), conj="und") == "Europa, der Türkei, Nordafrika, Kanada, Indien, Korea und Japan"
    assert countries_phrase(["Q212"]) == "der Ukraine"
    assert countries_phrase(["Q183", "Q40", "Q43"], conj="und") == "Deutschland, Österreich und der Türkei"
    assert countries_phrase(["Q55", "Q214"]) == "den Niederlanden oder der Slowakei"
    assert countries_phrase(["Q183"]) == "Deutschland"


def test_wiki_url_order():
    de, en, tr = "https://de.wikipedia.org/x", "https://en.wikipedia.org/x", "https://tr.wikipedia.org/x"
    assert wiki_url(de, en, "Q1", tr) == de
    assert wiki_url("", en, "Q1", tr) == en
    assert wiki_url("", "", "Q1", tr) == tr
    assert wiki_url("", "", "Q1", "") == "https://www.wikidata.org/wiki/Q1"


def test_city_info(izmir):
    c = izmir.city
    assert (c.label, c.country_qid, c.country_label) == ("Izmir", "Q43", "Türkei")
    assert c.wiki_url == "https://de.wikipedia.org/wiki/Izmir"
    assert c.history_url == "https://en.wikipedia.org/wiki/History_of_%C4%B0zmir"  # P2184, nur englisch


def test_turkish_wikipedia_as_fallback(izmir):
    tr_only = [e for e in izmir.entries if e.wiki_url.startswith("https://tr.wikipedia.org/")]
    assert len(tr_only) >= 40
    assert all(e.has_wikipedia for e in tr_only)
    item = next(i for i in vis_items(izmir.entries) if i["id"] == tr_only[0].id)
    assert 'title="Wikipedia (türkisch)"' in item["content"]


def test_no_ddb_search_outside_de_at(izmir):
    assert not any(e.link("DDB-Suche") for e in izmir.entries)
    assert not dict(izmir.city.links).get("DDB-Suche")
    assert any(e.link("Europeana-Suche") for e in izmir.entries)
    assert any(e.link("DDB") for e in izmir.entries)  # direkte DDB-Einträge bleiben


def test_ddb_search_kept_in_germany():
    tl = build_timeline("Q4122", results("wolfenbuettel"))
    assert tl.city.country_qid == "Q183"
    assert dict(tl.city.links).get("DDB-Suche")


def test_ancient_dates(izmir):
    founding = next(e for e in izmir.entries if e.label == "Gründung von Izmir")
    assert founding.date_label == "4. Jahrtausend v. Chr." and founding.fuzzy and founding.shape == "range"


def test_all_categories_have_data(izmir):
    for name in ("ereignisse_an", "ereignisse_in", "bauwerke", "zugehoerigkeit", "buergermeister", "personen", "einwohner"):
        assert izmir.stats[name].dated > 0, name


def test_further_wikipedias_only_as_fallback():
    fr = "https://fr.wikipedia.org/wiki/Lyon"
    it = "https://it.wikipedia.org/wiki/Lione"
    assert wiki_url("", "", "Q456", "", frwiki=fr, itwiki=it) == fr
    assert wiki_url("", "en", "Q456", "", frwiki=fr) == "en"  # Oberflächensprachen zuerst
    assert wiki_url("", "", "Q1", "", dawiki="") == "https://www.wikidata.org/wiki/Q1"


def test_items_use_local_wikipedia_and_label():
    from stadtgeschichte.wikidata import parse_bauwerke

    row = {"item": {"value": "http://www.wikidata.org/entity/Q1"}, "itemLabel": {"value": "Halles de Lyon"},
           "p571": {"value": "1859-01-01T00:00:00Z"}, "p571p": {"value": "9"},
           "dawiki": {"value": "https://da.wikipedia.org/wiki/X"}}
    entries, _ = parse_bauwerke([row])
    assert entries[0].wiki_url == "https://da.wikipedia.org/wiki/X" and entries[0].has_wikipedia
