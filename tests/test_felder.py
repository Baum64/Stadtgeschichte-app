"""Fachgebiete: Zuordnung aus Berufen/Typen und Farben im Zeitstrahl."""

import pytest

from stadtgeschichte.felder import FIELDS, OCCUPATION_ROOTS, TYPE_ROOTS, assign_field, parse_fields
from stadtgeschichte.i18n import use_lang
from stadtgeschichte.timeline import vis_groups, vis_items
from stadtgeschichte.wikidata import (
    QLEVER,
    SparqlResult,
    build_timeline,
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
    def __init__(self):
        self.calls = []

    def sparql(self, query, prefer=""):
        self.calls.append((query, prefer))
        return SparqlResult([], "fake")


def test_fields_query():
    client = FakeClient()
    assert fetch_fields([], client).rows == [] and not client.calls
    fetch_fields(["Q1", "kein } qid"], client)
    query, prefer = client.calls[0]
    assert "VALUES ?item { wd:Q1 }" in query and '(wd:Q901 "wissenschaft")' in query
    assert "{values}" not in query and "{berufe}" not in query and "{typen}" not in query
    assert prefer == QLEVER


def test_entries_get_fields_and_colors():
    res = results("wolfenbuettel")
    plain = build_timeline("Q4122", res)
    assert not plain.has_fields
    qids = field_candidates(res)
    person = next(e for e in plain.entries if e.group == "personen")
    building = next(e for e in plain.entries if e.group == "bauwerke")
    assert {person.qid, building.qid} <= set(qids)
    res["felder"] = SparqlResult([row(person.qid, "Q10", "religion"), row("Q4122", "Q11", "politik")], "x")
    tl = build_timeline("Q4122", res)
    assert tl.has_fields
    by_id = {e.id: e for e in tl.entries}
    assert by_id[person.id].field == "religion" and by_id[building.id].field == ""
    assert all(e.field == "" for e in tl.entries if e.kind == "stadt" or e.group == "zugehoerigkeit")
    with use_lang("de"):
        items = {i["id"]: i for i in vis_items(tl.entries, True, by_field=True)}
    assert "feld-religion" in items[person.id]["className"]
    assert "rgba(106,76,226," in items[person.id]["style"]
    assert "Fachgebiet: Religion" in items[person.id]["title"]
    assert "feld-ohne" in items[building.id]["className"].split()
    for item in items.values():  # vis zerlegt Inline-Styles an ":" und ";"
        assert all(d.count(":") == 1 for d in item.get("style", "").split(";") if d.strip())
    # ohne Fachgebiete unverändert
    assert not any("feld-" in i.get("className", "") for i in vis_items(tl.entries, True))
    assert "feld-religion" in vis_groups(tl.entries, by_field=True)[0]["content"]
    assert "feld-religion" not in vis_groups(tl.entries)[0]["content"]


def test_sport_group_is_always_arts_and_sports():
    res = results("wolfenbuettel")
    person = next(e for e in build_timeline("Q4122", res).entries if e.group == "personen")
    res["sportler"] = SparqlResult([{
        "item": {"value": ENTITY + person.qid}, "occ": {"value": ENTITY + "Q1"},
        "athlet": {"value": "true"}, "sport": {"value": "true"}}], "x")
    res["felder"] = SparqlResult([row(person.qid, "Q10", "politik")], "x")
    moved = next(e for e in build_timeline("Q4122", res).entries if e.qid == person.qid and e.group == "sport")
    assert (moved.field, moved.fields) == ("kunstsport", ("kunstsport", "politik"))
