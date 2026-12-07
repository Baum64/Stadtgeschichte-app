"""Bekanntheit (Sitelinks) und Ausdünnen des Zeitstrahls je Spur und Zeitabschnitt."""

from stadtgeschichte.timeline import MORE_PREFIX, Entry, iso, thin_out, vis_more_items
from stadtgeschichte.wikidata import SparqlResult, build_timeline, fame_candidates, fetch_fame, parse_fame


def entry(i: int, year: int, group: str = "bauwerke", weight: int = 0, kind: str = "bauwerk",
          wiki: bool = False) -> Entry:
    return Entry(id=f"e{i}", label=f"Eintrag {i}", description="", kind=kind, start=iso(year), end=iso(year),
                 precision=9, date_label=str(year), wiki_url="", wikidata_url="", group=group, qid=f"Q{i}",
                 weight=weight, has_wikipedia=wiki)


def uri(qid: str) -> dict:
    return {"type": "uri", "value": f"http://www.wikidata.org/entity/{qid}"}


# --- Bekanntheit -----------------------------------------------------------------------


def test_fame_candidates_skip_people_and_city_frame():
    results = {
        "bauwerke": SparqlResult([{"item": uri("Q20")}, {"item": uri("Q3")}], ""),
        "ereignisse_in@Q9": SparqlResult([{"item": uri("Q5")}], ""),
        "serien": SparqlResult([{"series": uri("Q7")}], ""),
        "personen": SparqlResult([{"item": uri("Q8")}], ""),
        "stammdaten": SparqlResult([{"item": uri("Q1")}], ""),
    }
    assert fame_candidates(results) == ["Q3", "Q5", "Q7", "Q20"]


def test_fetch_fame_in_batches(monkeypatch):
    from stadtgeschichte import wikidata
    monkeypatch.setattr(wikidata, "FAME_BATCH", 2)
    queries = []

    class Client:
        def sparql(self, query):
            queries.append(query)
            return SparqlResult([{"item": uri("Q1"), "sitelinks": {"value": "4"}}], "fake")

    res = fetch_fame(["Q1", "Q2", "Q3", "x"], Client())
    assert len(queries) == 2 and "wikibase:sitelinks" in queries[0]
    assert parse_fame(res.rows) == {"Q1": 4}
    assert fetch_fame([], Client()).rows == []


def test_build_timeline_sets_weight_from_sitelinks():
    row = {"item": uri("Q42"), "itemLabel": {"value": "Schloss"},
           "p571": {"value": "1283-01-01T00:00:00Z"}, "p571p": {"value": "9"}}
    fame = SparqlResult([{"item": uri("Q42"), "sitelinks": {"value": "17"}}], "")
    plain = build_timeline("Q4122", {"bauwerke": SparqlResult([row], "")})
    assert [e.weight for e in plain.entries if e.qid == "Q42"] == [0]
    tl = build_timeline("Q4122", {"bauwerke": SparqlResult([row], ""), "bekanntheit": fame})
    assert [e.weight for e in tl.entries if e.qid == "Q42"] == [17]


# --- Ausdünnen -------------------------------------------------------------------------


def test_thin_out_keeps_best_known_per_lane_and_slice():
    # 1900–2000 in 20 Abschnitten à 5 Jahre: 1950–1954 ist ein Abschnitt
    crowded = [entry(i, 1950 + i % 5, weight=i) for i in range(10)]
    lonely = [entry(100, 1905)]
    people = [entry(200 + i, 1951, group="personen", weight=i) for i in range(3)]
    shown, hidden = thin_out(crowded + lonely + people, 1900, 2000, limit=3)
    assert {e.id for e in shown} == {"e9", "e8", "e7", "e100", "e200", "e201", "e202"}
    assert len(hidden) == 1
    h = hidden[0]
    assert h.group == "bauwerke" and len(h.entries) == 7
    assert h.years == (1950, 1954)
    assert h.id == f"{MORE_PREFIX}bauwerke:1950:1954"
    # Reihenfolge bleibt
    assert [e.id for e in shown][:3] == ["e7", "e8", "e9"]


def test_thin_out_never_hides_frame_mayors_or_selection():
    items = [entry(i, 1960, weight=i) for i in range(5)]
    items += [entry(50 + i, 1960, group="personen", kind="buergermeister") for i in range(5)]
    items += [entry(60, 1960, group="zugehoerigkeit", kind="zugehoerigkeit")]
    shown, hidden = thin_out(items, 1900, 2001, limit=1, keep={"e0"})
    ids = {e.id for e in shown}
    assert {"e0", "e4", "e60"} <= ids and {f"e{50 + i}" for i in range(5)} <= ids
    assert len(hidden) == 1 and len(hidden[0].entries) == 3


def test_thin_out_ties_prefer_wikipedia_and_zero_means_all():
    items = [entry(1, 1960), entry(2, 1960, wiki=True)]
    shown, _ = thin_out(items, 1900, 2001, limit=1)
    assert [e.id for e in shown] == ["e2"]
    shown, hidden = thin_out(items, 1900, 2001, limit=0)
    assert len(shown) == 2 and not hidden


def test_thin_out_narrow_period_shows_more():
    items = [entry(i, 1950 + i, weight=i) for i in range(20)]
    wide, _ = thin_out(items, 1000, 2000, limit=3)  # Abschnitte à 50 Jahre
    narrow, _ = thin_out(items, 1950, 1970, limit=3)  # Abschnitte à 1 Jahr
    assert len(wide) == 3 and len(narrow) == 20


def test_thin_out_entries_before_period_count_to_first_slice():
    items = [entry(i, 1800, weight=i) for i in range(4)]
    shown, hidden = thin_out(items, 1900, 2001, limit=2)
    assert len(shown) == 2 and hidden[0].years[0] == 1900


def test_more_items_are_points_with_escaped_tooltip():
    items = [entry(i, 1950) for i in range(4)]
    items[3] = Entry(**{**items[3].__dict__, "label": "<b>böse</b>"})
    _, hidden = thin_out(items, 1900, 2001, limit=1)
    [item] = vis_more_items(hidden)
    assert item["type"] == "point" and item["group"] == "bauwerke" and item["className"] == "mehr"
    assert item["id"].startswith(MORE_PREFIX) and item["content"] == "+3 weitere"
    assert "<b>böse</b>" not in item["title"] and "&lt;b&gt;böse" in item["title"]
