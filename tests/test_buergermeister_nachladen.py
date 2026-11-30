"""Bürgermeister-Dubletten (P6 + P39) und das Nachladen optionaler Kategorien."""

import json
from pathlib import Path

from stadtgeschichte.wikidata import (
    OPTIONAL_CATEGORIES,
    SparqlResult,
    fetch_category,
    get_timeline,
    parse_buergermeister,
)

FIXTURES = Path(__file__).parent / "fixtures"


def rows(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))["results"]["bindings"]


def test_izmir_mayors_without_duplicates():
    entries, stats = parse_buergermeister(rows("izmir_buergermeister"))
    assert stats.found == 43                      # 43 Statements (P6 an der Stadt + P39 an Personen)
    labels = [e.label for e in entries]
    assert len(entries) == 22 and len(set(labels)) == 21
    by = {e.label: e for e in entries}
    # P6 "April 1989 – April 1994" + P39 "26.3.1989 – 27.3.1994" -> eine Amtszeit, genaueste Daten
    assert by["Yüksel Çakmur"].date_label == "26. März 1989 – 27. März 1994"
    # drei P39-Abschnitte + eine P6-Amtszeit -> eine Amtszeit
    assert by["Aziz Kocaoğlu"].date_label == "21. Juni 2004 – 8. April 2019"
    assert by["Cemil Tugay"].ongoing
    # zwei getrennte Amtszeiten bleiben getrennt
    oz = sorted((e for e in entries if e.label == "Burhan Özfatura"), key=lambda e: e.start_year)
    assert [e.date_label for e in oz] == ["25. März 1984 – 26. März 1989", "April 1994 – April 1999"]
    assert len({e.id for e in entries}) == len(entries)


def test_wolfenbuettel_mayor_unchanged():
    entries, _ = parse_buergermeister(rows("wolfenbuettel_buergermeister"))
    assert [(e.label, e.date_label) for e in entries] == [("Ivica Lukanić", "seit 1. November 2021")]


class RecordingClient:
    def __init__(self):
        self.queries = []

    def sparql(self, query):
        self.queries.append(query)
        return SparqlResult([], "fake")


def test_sport_split_in_query():
    client = RecordingClient()
    fetch_category("Q4122", "ereignisse_in", client)
    fetch_category("Q4122", "sport", client)
    normal, sport = client.queries
    assert "MINUS { ?item wdt:P641 ?anySport . }" in normal and "{sportfilter}" not in normal
    assert "?item wdt:P641 ?anySport ." in sport and "MINUS { ?item wdt:P641" not in sport


def test_optional_categories_only_on_request():
    assert OPTIONAL_CATEGORIES == ("buergermeister", "sport")
    called = []

    def fetch(qid, name):
        called.append(name)
        return SparqlResult([], "fake")

    class NoPredecessors:  # auch: keine Stadtbezirke
        def sparql(self, query, prefer=""):
            return SparqlResult([], "fake")

    get_timeline("Q4122", client=NoPredecessors(), fetch=fetch, optional=())
    assert "buergermeister" not in called and "sport" not in called and "ereignisse_in" in called
    called.clear()
    get_timeline("Q4122", client=NoPredecessors(), fetch=fetch, optional=("sport",))
    assert "sport" in called and "buergermeister" not in called
