"""Bauwerke in Stadtbezirken und Ortsteilen (P131 = Bezirk statt Stadt)."""

from stadtgeschichte.wikidata import (
    QLEVER,
    WDQS,
    Config,
    SparqlResult,
    WikidataClient,
    build_timeline,
    district_qids,
    fetch_district_buildings,
    fetch_districts,
    needs_district_search,
)


def uri(qid):
    return {"type": "uri", "value": f"http://www.wikidata.org/entity/{qid}"}


def building(qid, label, year="1900"):
    return {"item": uri(qid), "itemLabel": {"value": label},
            "p571": {"value": f"+{year}-01-01T00:00:00Z"}, "p571p": {"value": "9"}}


class FakeClient:
    def __init__(self, rows=()):
        self.rows, self.calls = list(rows), []

    def sparql(self, query, prefer=""):
        self.calls.append((query, prefer))
        return SparqlResult(self.rows, "fake")


def test_districts_include_parts_but_not_the_city():
    client = FakeClient([{"top": uri("Q20"), "part": uri("Q3")}, {"top": uri("Q20"), "part": uri("Q1")},
                         {"top": uri("Q100")}])
    res = fetch_districts("Q1", client)
    assert district_qids(res.rows) == ["Q3", "Q20", "Q100"]
    query, prefer = client.calls[0]
    assert "wd:Q1 wdt:P150 ?top" in query and "{qid}" not in query and prefer == QLEVER


def test_district_buildings_query():
    client = FakeClient()
    fetch_district_buildings(["Q3", "Q20", "x } ?a ?b ?c"], client)
    query, prefer = client.calls[0]
    assert "VALUES ?district { wd:Q3 wd:Q20 }" in query and "{values}" not in query
    assert "ORDER BY DESC(?sitelinks)" in query and prefer == QLEVER


def test_no_districts_no_query():
    client = FakeClient()
    assert fetch_district_buildings([], client).rows == [] and not client.calls


def test_district_buildings_are_merged_without_duplicates_and_districts():
    tl = build_timeline("Q1", {
        "bauwerke": SparqlResult([building("Q10", "Rathaus")], "x"),
        "bezirke": SparqlResult([{"top": uri("Q20"), "part": uri("Q21")}], "x"),
        "bauwerke_bezirke": SparqlResult(
            [building("Q10", "Rathaus"), building("Q11", "Museum"), building("Q21", "Ortsteil")], "x"),
    })
    assert sorted((e.group, e.qid) for e in tl.entries) == [("bauwerke", "Q10"), ("bauwerke", "Q11")]
    assert tl.stats["bauwerke"].found == 2


def test_preferred_endpoint_comes_first_only_if_configured():
    asked = []

    class Session:
        headers: dict = {}

        def request(self, method, url, **kwargs):
            asked.append(url)
            return Response()

    class Response:
        status_code, headers, text, content = 200, {}, "", b""

        def json(self):
            return {"results": {"bindings": []}}

    WikidataClient(session=Session()).sparql("q", prefer=QLEVER)
    WikidataClient(session=Session()).sparql("q")
    WikidataClient(Config(sparql_endpoints=(WDQS,)), session=Session()).sparql("q", prefer=QLEVER)
    assert asked == [QLEVER, WDQS, WDQS]


def test_district_search_only_for_few_city_buildings():
    # Mehrere Zeilen je Item (verschiedene Typen) zählen einmal.
    few = SparqlResult([building(f"Q{i}", "x") for i in range(1, 100)] * 3, "x")
    many = SparqlResult([building(f"Q{i}", "x") for i in range(1, 300)], "x")
    big, small = population(500_000), population(52_000)
    assert needs_district_search(few, big)
    assert not needs_district_search(many, big)
    assert not needs_district_search(None, big)  # Bauwerke nicht geladen (Fehler)
    # Kleinstädte haben nur Ortsteile ohne eigene Bauwerke (Wolfenbüttel: 0 Treffer in 11 s)
    assert not needs_district_search(few, small)
    assert not needs_district_search(few, None) and not needs_district_search(few, SparqlResult([], "x"))


def population(value, year=2023):
    return SparqlResult([{"stmt": {"value": f"s{year}"}, "value": {"value": str(value)},
                          "time": {"value": f"+{year}-12-31T00:00:00Z"}, "prec": {"value": "11"}},
                         {"stmt": {"value": "s1900"}, "value": {"value": "1000"},
                          "time": {"value": "+1900-01-01T00:00:00Z"}, "prec": {"value": "9"}}], "x")
