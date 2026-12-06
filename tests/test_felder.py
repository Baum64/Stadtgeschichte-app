"""Fachgebiete: Zuordnung aus Berufen/Typen und Farben im Zeitstrahl."""

import pytest

from stadtgeschichte.felder import FIELDS, OCCUPATION_ROOTS, TYPE_ROOTS, assign_field, parse_fields
from stadtgeschichte.i18n import use_lang
from stadtgeschichte.timeline import vis_groups, vis_items
from stadtgeschichte.http import CachedClient, FileCache
from stadtgeschichte.wikidata import (
    ATHLETE_ROOT,
    SPORT_ROOT,
    SparqlResult,
    athlete_qids,
    build_timeline,
    class_roots,
    fetch_athletes,
    fetch_fields,
    field_candidates,
)

from test_parse import results

ENTITY = "http://www.wikidata.org/entity/"


@pytest.mark.parametrize("classes, expected", [
    ([{"wissenschaft"}, {"religion"}, {"wissenschaft"}], "religion"),
    ([{"wissenschaft"}, {"wissenschaft"}, {"politik"}], "politik"),
    ([{"wissenschaft"}, {"wissenschaft"}, {"kunstsport"}], "wissenschaft"),
    ([{"wissenschaft"}, {"kunstsport"}], "kunstsport"),             # Gleichstand
    ([{"lehre", "wissenschaft"}, {"kunstsport"}], "kunstsport"),    # Maler und Professor
    ([{"lehre", "wissenschaft"}], "wissenschaft"),
    ([{"adel"}, {"kunstsport"}], "kunstsport"),                     # adliger Dichter
    ([{"adel"}], "politik"),
    ([{"adel"}, {"lehre"}], "wissenschaft"),
    ([{"politik", "adel"}, {"kunstsport"}], "politik"),             # Monarch
    ([{"museum"}], "kunstsport"),
    ([{"museum"}, {"museum", "naturtechnik"}], "wissenschaft"),
    ([], ""),
])
def test_assign_field(classes, expected):
    best, everything = assign_field(classes)
    assert best == expected
    assert everything[:1] == ((expected,) if expected else ())


def test_all_fields_are_listed_chosen_first():
    assert assign_field([{"wissenschaft"}, {"religion"}, {"kunstsport"}])[1] == (
        "religion", "wissenschaft", "kunstsport")


def test_roots_use_known_tags():
    tags = set(OCCUPATION_ROOTS.values()) | set(TYPE_ROOTS.values())
    assert tags == set(FIELDS) | {"lehre", "adel", "museum", "naturtechnik"}


def row(item, x, tag):
    return {"item": {"value": ENTITY + item}, "x": {"value": ENTITY + x}, "tag": {"value": tag}}


def test_parse_fields_combines_tags_per_occupation():
    rows = [row("Q1", "Q10", "lehre"), row("Q1", "Q10", "wissenschaft"), row("Q1", "Q11", "kunstsport")]
    assert parse_fields(rows) == {"Q1": ("kunstsport", ("kunstsport", "wissenschaft"))}


class FakeClient:
    """Antwortet auf item_klassen.rq und klassen_wurzeln.rq aus kleinen Tabellen."""

    def __init__(self, classes, supers, cache=None):
        self.classes, self.supers, self.calls = classes, supers, []
        self.http = CachedClient("Test/1", cache=cache) if cache else None

    def sparql(self, query, prefer=""):
        self.calls.append(query)
        uri = lambda q: {"value": ENTITY + q}
        if "?item ?prop ?x" in query:
            rows = [{"item": uri(i), "prop": {"value": p}, "x": uri(x)}
                    for i, p, x in self.classes if f"wd:{i} " in query + " "]
        else:
            rows = [{"x": uri(x), "root": uri(r)} for x, rs in self.supers.items() for r in rs
                    if f"wd:{x} " in query + " "]
        return SparqlResult(rows, "fake")


# Q900: Theologe (Beruf, unter Geistlicher Q2259532); Q16970: Kirchengebäude (Typ, selbst Wurzel)
CLASSES = [("Q1", "P106", "Q900"), ("Q1", "P31", "Q5"), ("Q2", "P31", "Q16970"), ("Q3", "P106", "Q16970")]
SUPERS = {"Q900": ["Q2259532"], "Q16970": ["Q16970"], "Q5": []}


def test_fields_from_direct_classes_and_their_roots():
    client = FakeClient(CLASSES, SUPERS)
    assert fetch_fields([], client).rows == [] and not client.calls
    res = fetch_fields(["Q1", "Q2", "Q3", "kein } qid"], client)
    assert "VALUES ?item { wd:Q1 wd:Q2 wd:Q3 }" in client.calls[0] and "wdt:P279" not in client.calls[0]
    assert "?x wdt:P279* ?root" in client.calls[1] and "wd:Q2259532" in client.calls[1]
    # Q3 hat "Kirchengebäude" als Beruf: Typ-Wurzeln zählen nur für P31
    assert parse_fields(res.rows) == {"Q1": ("religion", ("religion",)), "Q2": ("religion", ("religion",))}


def test_class_roots_are_cached_per_class(tmp_path):
    cache = FileCache(tmp_path / "c.sqlite")
    first = FakeClient(CLASSES, SUPERS, cache)
    assert class_roots(["Q900", "Q16970"], first) == {"Q900": {"Q2259532"}, "Q16970": {"Q16970"}}
    assert len(first.calls) == 1
    later = FakeClient(CLASSES, SUPERS, FileCache(tmp_path / "c.sqlite"))  # z. B. nach Neustart
    assert class_roots(["Q16970", "Q5"], later) == {"Q16970": {"Q16970"}, "Q5": set()}
    assert len(later.calls) == 1 and "VALUES ?x { wd:Q5 }" in later.calls[0]  # nur die unbekannte Klasse


def test_athletes_from_occupation_roots():
    classes = [("Q1", "P106", "Q10"), ("Q1", "P106", "Q11"), ("Q2", "P106", "Q12")]
    supers = {"Q10": [ATHLETE_ROOT, SPORT_ROOT], "Q11": [SPORT_ROOT], "Q12": ["Q82955"]}
    res = fetch_athletes(["Q1", "Q2"], FakeClient(classes, supers))
    assert {(r["item"]["value"][-2:], r["occ"]["value"][-3:], r["athlet"]["value"], r["sport"]["value"])
            for r in res.rows} == {("Q1", "Q10", "true", "true"), ("Q1", "Q11", "false", "true")}
    assert athlete_qids(res.rows) == {"Q1"}


def test_entries_get_fields_and_colors():
    res = results("wolfenbuettel")
    plain = build_timeline("Q4122", res)
    assert not plain.has_fields
    qids = field_candidates(res)
    person = next(e for e in plain.entries if e.kind == "person")
    building = next(e for e in plain.entries if e.group == "bauwerke")
    assert {person.qid, building.qid} <= set(qids)
    res["felder"] = SparqlResult([row(person.qid, "Q10", "religion"), row(person.qid, "Q10", "thema:religion"),
                                  row(person.qid, "Q10", "thema:architektur"), row("Q4122", "Q11", "politik")], "x")
    tl = build_timeline("Q4122", res)
    assert tl.has_fields
    by_id = {e.id: e for e in tl.entries}
    assert by_id[person.id].field == "religion" and by_id[building.id].field == ""
    assert all(e.field == "" for e in tl.entries if e.kind == "stadt" or e.group == "zugehoerigkeit")
    with use_lang("de"):
        items = {i["id"]: i for i in vis_items(tl.entries, True, by_theme=True)}
    # Farbe nach Thema: Religion vor Architektur (spezifischer)
    assert "thema-religion" in items[person.id]["className"]
    assert "rgba(112,72,196," in items[person.id]["style"]
    assert "Themen: Architektur &amp; Denkmäler, Religion" in items[person.id]["title"]
    assert "thema-sonstiges" in items[building.id]["className"].split()
    # Zugehörigkeit (Rahmen) bleibt in der Spurfarbe
    assert not any("thema-" in i.get("className", "") for i in items.values() if i["group"] == "zugehoerigkeit")
    for item in items.values():  # vis zerlegt Inline-Styles an ":" und ";"
        assert all(d.count(":") == 1 for d in item.get("style", "").split(";") if d.strip())
    # ohne Themen unverändert
    assert not any("thema-" in i.get("className", "") for i in vis_items(tl.entries, True))
    assert "thema-religion" in vis_groups(tl.entries, by_theme=True)[0]["content"]
    assert "thema-religion" not in vis_groups(tl.entries)[0]["content"]


def test_sport_group_is_always_arts_and_sports():
    res = results("wolfenbuettel")
    person = next(e for e in build_timeline("Q4122", res).entries if e.kind == "person")
    res["sportler"] = SparqlResult([{
        "item": {"value": ENTITY + person.qid}, "occ": {"value": ENTITY + "Q1"},
        "athlet": {"value": "true"}, "sport": {"value": "true"}}], "x")
    res["felder"] = SparqlResult([row(person.qid, "Q10", "politik")], "x")
    moved = next(e for e in build_timeline("Q4122", res).entries if e.qid == person.qid and e.group == "sport")
    assert (moved.field, moved.fields) == ("kunstsport", ("kunstsport", "politik"))
