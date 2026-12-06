"""Themen (segments.py): Zuordnung aus Wikidata-Klassen, Filter, Zählung, Europeana-Facetten."""

import pytest

from stadtgeschichte.i18n import TEXTS, use_lang
from stadtgeschichte.segments import (
    OTHER,
    SEGMENT_ROOTS,
    SEGMENTS,
    TITLES,
    count,
    entry_segments,
    europeana_counts,
    europeana_segment,
    matches,
    parse_segments,
    tag,
)
from stadtgeschichte.wikidata import CLASS_ROOTS, SparqlResult, build_timeline, fetch_fields

from test_felder import FakeClient, row
from test_parse import results

QID = r"^Q[1-9][0-9]*$"


def test_segment_definitions_are_consistent():
    import re

    for seg in SEGMENTS.values():
        assert seg.title in TEXTS, f"Titel ohne Übersetzung: {seg.title}"
        assert all(re.match(QID, q) for q in (*seg.occupations, *seg.types))
        assert len(set(seg.types)) == len(seg.types) and len(set(seg.occupations)) == len(seg.occupations)
    assert TITLES[OTHER] in TEXTS and OTHER not in SEGMENTS
    # Die Wurzelabfrage fragt alle Themenwurzeln mit ab
    assert SEGMENT_ROOTS <= set(CLASS_ROOTS)


def test_parse_segments_keeps_segment_order_and_ignores_field_tags():
    # Snapshots von vor 0.3.1 enthalten noch "archive" und "medien": heute Museen
    assert parse_segments([row("Q5", "Q1", tag("archive")), row("Q5", "Q2", tag("medien"))]) == {"Q5": ("museen",)}
    rows = [row("Q1", "Q10", tag("religion")), row("Q1", "Q11", tag("architektur")),
            row("Q1", "Q10", "religion"),  # Fachgebiet, kein Thema
            row("Q2", "Q12", tag("unbekannt")), row("Q3", "Q13", tag("sport"))]
    assert parse_segments(rows) == {"Q1": ("architektur", "religion"), "Q3": ("sport",)}


def test_entry_segments_add_fixed_themes_per_track():
    assert entry_segments("personen", ()) == ()
    assert entry_segments("buergermeister", ()) == ("politik",)
    assert entry_segments("personen", ("bildung",), kind="buergermeister") == ("politik", "bildung")
    assert entry_segments("zugehoerigkeit", ("museen",)) == ("museen", "politik")
    assert entry_segments("sport", ("bildung", "sport")) == ("bildung", "sport")


@pytest.mark.parametrize("segments, selected, expected", [
    ((), set(), True),
    (("religion",), set(), True),
    (("religion",), {"religion", "sport"}, True),
    (("religion",), {"sport"}, False),
    ((), {"sport"}, False),
    ((), {OTHER}, True),
    (("religion",), {OTHER}, False),
])
def test_matches(segments, selected, expected):
    assert matches(segments, selected) is expected


def test_count_puts_entries_without_theme_under_other():
    c = count([("religion", "architektur"), ("religion",), ()])
    assert c == {"religion": 2, "architektur": 1, OTHER: 1}


def test_fetch_fields_emits_theme_tags_and_heritage():
    # Q1 Theologe (Beruf unter Kleriker), Q2 Kirchengebäude (Typ), Q3 nur Denkmalstatus
    classes = [("Q1", "P106", "Q900"), ("Q2", "P31", "Q16970"), ("Q3", "P1435", "Q999")]
    supers = {"Q900": ["Q2259532"], "Q16970": ["Q16970", "Q811979"]}
    client = FakeClient(classes, supers)
    res = fetch_fields(["Q1", "Q2", "Q3"], client)
    # Denkmalstatus-Werte brauchen keine Oberklassen
    assert "wd:Q999" not in client.calls[1]
    assert parse_segments(res.rows) == {"Q1": ("religion",), "Q2": ("architektur", "religion"),
                                        "Q3": ("architektur",)}


def test_entries_get_segments_in_build_timeline():
    res = results("wolfenbuettel")
    plain = build_timeline("Q4122", res)
    assert all(e.segments == () for e in plain.entries if e.group in ("personen", "bauwerke") and e.kind != "buergermeister")
    person = next(e for e in plain.entries if e.kind == "person")
    res["felder"] = SparqlResult([row(person.qid, "Q10", tag("bildung")), row(person.qid, "Q10", "wissenschaft"),
                                  row("Q4122", "Q11", tag("politik"))], "x")
    tl = build_timeline("Q4122", res)
    by_id = {e.id: e for e in tl.entries}
    assert by_id[person.id].segments == ("bildung",)
    assert all(e.segments == () for e in tl.entries if e.kind == "stadt")
    assert all("politik" in e.segments for e in tl.entries if e.kind == "buergermeister")
    with use_lang("en"):
        assert by_id[person.id].segment_titles == "Education & science"
    other = next(e for e in tl.entries if e.kind != "stadt" and not e.segments)
    assert other.segment_titles == "Sonstiges"


@pytest.mark.parametrize("data_provider, provider, type_, expected", [
    # Namen wie im Probeaufruf (Europeana liefert englische Namen)
    ("Herzog August Library", "", "TEXT", "bibliotheken"),
    ("State Archives of Baden-Württemberg", "Archives Portal Europe", "TEXT", "museen"),
    ("Deutsche Fotothek", "Deutsche Digitale Bibliothek", "IMAGE", "museen"),
    ("Leipzig University Library", "", "TEXT", "bibliotheken"),  # Bibliothek vor Bildung
    ("Albertina", "", "IMAGE", "museen"),
    ("Media library of Art and Visual History of Humboldt University of Berlin", "", "IMAGE", "museen"),
    ("Unbekannt e.V.", "Archives Portal Europe", "IMAGE", "museen"),  # Fach-Aggregator als Rückfall
    ("Unbekannt e.V.", "German Digital Library", "IMAGE", OTHER),  # allgemeiner Aggregator zählt nicht
    ("Unbekannt e.V.", "Deutsche Digitale Bibliothek", "TEXT", "bibliotheken"),  # aber TYPE
    ("Unbekannt e.V.", "", "SOUND", "museen"),
    ("Unbekannt e.V.", "", "IMAGE", OTHER),
])
def test_europeana_segment(data_provider, provider, type_, expected):
    assert europeana_segment(data_provider, provider, type_) == expected


def test_europeana_counts_from_data_provider_facet():
    facets = [
        {"name": "TYPE", "fields": [{"label": "IMAGE", "count": 99}]},
        {"name": "DATA_PROVIDER", "fields": [
            {"label": "Herzog August Library", "count": 1200},
            {"label": "Deutsche Fotothek", "count": 300},
            {"label": "Stadtverein", "count": 7},
        ]},
    ]
    assert europeana_counts(facets) == {"bibliotheken": 1200, "museen": 300, OTHER: 7}
    assert europeana_counts([]) == {}
