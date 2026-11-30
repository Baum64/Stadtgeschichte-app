"""Sportler werden von den Personen getrennt und mit den Sportereignissen gezeigt."""

from stadtgeschichte.wikidata import SparqlResult, athlete_qids, build_timeline, person_candidates

from test_parse import results

ENTITY = "http://www.wikidata.org/entity/"


def jobs(person, *occupations):
    """Zeilen wie aus sportler.rq; je Beruf "athlet", "sport" (z. B. Trainer) oder "andere"."""
    return [{
        "item": {"value": ENTITY + person},
        "occ": {"value": f"{ENTITY}Q{n}"},
        "athlet": {"value": "true" if kind == "athlet" else "false"},
        "sport": {"value": "false" if kind == "andere" else "true"},
    } for n, kind in enumerate(occupations, 1)]


def test_who_counts_as_athlete():
    rows = (jobs("Q1", "athlet")
            + jobs("Q2", "athlet", "sport", "andere")      # Fußballer, Trainer, Politiker
            + jobs("Q3", "athlet", "andere")               # genau die Hälfte
            + jobs("Q4", "athlet", "andere", "andere")     # nebenbei Schachspieler
            + jobs("Q5", "sport"))                         # nur Trainer
    assert athlete_qids(rows) == {"Q1", "Q2", "Q3"}


def test_athletes_move_to_sport_group():
    res = results("wolfenbuettel")
    before = build_timeline("Q4122", res)
    person = next(e for e in before.entries if e.group == "personen")
    assert person.qid in person_candidates(res)
    res["sportler"] = SparqlResult(jobs(person.qid, "athlet"), "fixture")
    after = build_timeline("Q4122", res)
    moved = [e for e in after.entries if e.kind == "person" and e.group == "sport"]
    assert [e.qid for e in moved] == [person.qid]
    assert moved[0].type_label.startswith("Sportler · ")
    count = lambda tl: sum(e.group == "personen" for e in tl.entries)
    assert count(after) == count(before) - 1
