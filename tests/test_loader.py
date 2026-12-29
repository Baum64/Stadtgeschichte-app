"""Paralleles Laden im Hintergrund in zwei Stufen."""

import threading

import pytest

from stadtgeschichte import loader as loader_module
from stadtgeschichte.loader import BASE_ORDER, COMPLETE, EARLY, FIRST, FIRST_STAGE, MAIN, WAITING, Loader
from stadtgeschichte.wikidata import SparqlResult, WikidataError


# Großstadt: mit wenigen Bauwerken an der Stadt lohnt die Bezirkssuche
BIG_CITY = [{"stmt": {"value": "s1"}, "value": {"value": "500000"},
             "time": {"value": "+2020-01-01T00:00:00Z"}, "prec": {"value": "9"}}]


class Fake:
    """Ersetzt die Abfragefunktionen; Kategorien in ``hold`` warten auf ``release``."""

    def __init__(self, monkeypatch, hold=(), fail=(), population=BIG_CITY):
        self.hold, self.fail, self.population = set(hold), set(fail), population
        self.calls, self.release = [], threading.Event()
        monkeypatch.setattr(loader_module, "fetch_category", lambda q, name, c: self.run(name))
        for name, attr in (("vorgaenger", "fetch_predecessors"), ("bezirke", "fetch_districts"),
                           ("bauwerke_bezirke", "fetch_district_buildings"), ("sportler", "fetch_athletes"),
                           ("felder", "fetch_fields"), ("bekanntheit", "fetch_fame"), ("serien", "fetch_series"),
                           ("bauwerke_undatiert", "fetch_undated")):
            monkeypatch.setattr(loader_module, attr, lambda *a, name=name: self.run(name))

    def run(self, name):
        self.calls.append(name)
        if name in self.hold:
            assert self.release.wait(5)
        if name in self.fail:
            raise WikidataError("kaputt")
        return SparqlResult(self.population if name == "einwohner" else [], "fake")


def wait_until(condition):
    pause = threading.Event()
    for _ in range(500):
        if condition():
            return
        pause.wait(0.01)
    pytest.fail("Bedingung nicht erreicht")


def test_first_stage_does_not_wait_for_slow_buildings(monkeypatch):
    fake = Fake(monkeypatch, hold={"bauwerke"})
    job = Loader(client=None).job("Q1", (), "de")
    wait_until(lambda: job.stage() == FIRST)
    results, errors, stage = job.view()
    assert stage == FIRST and not errors and set(FIRST_STAGE) <= set(results) and "bauwerke" not in results
    fake.release.set()
    assert job.wait(5)
    results, errors, stage = job.view()
    assert stage == COMPLETE and not errors
    # Folgeabfragen: Bezirke wegen weniger Bauwerke, Sportler und Fachgebiete zum Schluss
    assert {*BASE_ORDER, "bauwerke_undatiert", "bezirke", "bauwerke_bezirke", "sportler", "felder",
            "bekanntheit"} == set(results)
    assert set(fake.calls[-3:]) == {"sportler", "felder", "bekanntheit"}


def test_early_view_if_a_first_stage_query_hangs(monkeypatch):
    fake = Fake(monkeypatch, hold={"zugehoerigkeit"})
    monkeypatch.setattr(loader_module, "FIRST_STAGE_PATIENCE", 3600)
    job = Loader(client=None).job("Q1", (), "de")
    wait_until(lambda: "stammdaten" in fake.calls)
    assert job.stage() == WAITING
    monkeypatch.setattr(loader_module, "FIRST_STAGE_PATIENCE", 0)
    wait_until(lambda: job.stage() == EARLY)
    assert "zugehoerigkeit" not in job.view()[0]
    fake.release.set()
    assert job.wait(5) and "zugehoerigkeit" in job.view()[0]


def test_view_stays_the_same_within_a_stage(monkeypatch):
    fake = Fake(monkeypatch, hold={"bauwerke", "vorgaenger"})
    job = Loader(client=None).job("Q1", (), "de")
    wait_until(lambda: job.stage() == FIRST)
    first = set(job.view()[0])
    fake.hold.discard("vorgaenger")
    assert set(job.view()[0]) == first
    fake.release.set()
    assert job.wait(5)
    assert set(job.view()[0]) > first


def test_errors_stay_per_query_and_are_not_cached(monkeypatch):
    fake = Fake(monkeypatch, fail={"personen", "bezirke"})
    loader = Loader(client=None)
    job = loader.job("Q1", (), "de")
    assert job.wait(5)
    results, errors, _ = job.view()
    assert set(errors) == {"personen", "bauwerke_bezirke"} and "bauwerke" in results
    assert loader.job("Q1", (), "de") is job  # nicht bei jedem Klick neu versuchen
    job.ended -= loader_module.ERROR_TTL
    fake.calls.clear()
    again = loader.job("Q1", (), "de")
    assert again is not job and again.wait(5)
    assert sorted(fake.calls) == ["bezirke", "personen"]  # alles andere kommt aus dem Cache


def test_optional_category_reuses_cached_queries(monkeypatch):
    fake = Fake(monkeypatch)
    loader = Loader(client=None)
    assert loader.job("Q1", (), "de").wait(5)
    fake.calls.clear()
    assert loader.job("Q1", ("sport",), "de").wait(5)
    assert sorted(fake.calls) == ["serien", "sport"]
    loader.clear()
    fake.calls.clear()
    assert loader.job("Q1", (), "de").wait(5) and "stammdaten" in fake.calls


def test_queries_that_cannot_start_are_errors(monkeypatch):
    """Lässt sich eine Abfrage nicht starten (z. B. Thread-Pool beim Herunterfahren), darf der
    Job nicht als "fertig ohne Fehler" gelten, sonst bliebe das Ergebnis 24 h im Cache."""
    Fake(monkeypatch)
    loader = Loader(client=None)
    loader.queries._pool.shutdown()
    job = loader.job("Q1", (), "de")
    assert job.wait(5)
    results, errors, stage = job.view()
    assert stage == COMPLETE and not results
    assert set(BASE_ORDER) <= set(errors) and "RuntimeError" in errors["stammdaten"]


def test_diagnostics_per_query(monkeypatch):
    fake = Fake(monkeypatch, fail={"personen"})
    loader = Loader(client=None)
    job = loader.job("Q1", (), "de")
    assert job.wait(5)
    steps = {s.name: s for s in job.diagnostics()}
    assert set(BASE_ORDER) <= set(steps)
    assert not steps["personen"].ok and steps["personen"].error == "kaputt"
    assert steps["stammdaten"].ok and steps["stammdaten"].endpoint == "fake"
    fake.calls.clear()
    again = loader.job("Q1", ("sport",), "de")  # andere Auswahl: neuer Job, Abfragen aus dem Speicher
    assert again.wait(5)
    steps = {s.name: s for s in again.diagnostics()}
    assert steps["stammdaten"].cache == loader_module.MEMORY and steps["stammdaten"].seconds == 0
    assert steps["sport"].cache != loader_module.MEMORY


def test_main_stage_before_follow_ups(monkeypatch):
    fake = Fake(monkeypatch, hold={"felder"})
    job = Loader(client=None).job("Q1", (), "de")
    wait_until(lambda: job.stage() == MAIN)
    assert set(BASE_ORDER) <= set(job.view()[0]) and "felder" not in job.view()[0]
    fake.release.set()
    assert job.wait(5) and job.view()[2] == COMPLETE


def test_small_town_skips_district_search(monkeypatch):
    fake = Fake(monkeypatch, population=[])  # keine Einwohnerzahl
    assert Loader(client=None).job("Q1", (), "de").wait(5)
    assert "bezirke" not in fake.calls


def test_local_names_only_for_cities_outside_de_at_tr(monkeypatch):
    fake = Fake(monkeypatch)
    local_calls = []
    monkeypatch.setattr(loader_module, "fetch_local",
                        lambda qids, langs, c: local_calls.append(langs) or SparqlResult([], "fake"))
    job = Loader(client=None).job("Q1", (), "de")
    assert job.wait(5) and "lokal" not in job.view()[0] and local_calls == []

    france = [{"field": {"value": "P17"}, "value": {"value": "http://www.wikidata.org/entity/Q142"}}]
    monkeypatch.setattr(loader_module, "fetch_category", lambda q, name, c: SparqlResult(
        france if name == "stammdaten" else fake.population if name == "einwohner" else [], "fake"))
    job = Loader(client=None).job("Q2", (), "de")
    assert job.wait(5) and "lokal" in job.view()[0] and local_calls == [("fr",)]


def test_retry_drops_only_finished_jobs_with_errors(monkeypatch):
    fake = Fake(monkeypatch, fail={"personen"})
    loader = Loader(client=None)
    job = loader.job("Q1", (), "de")
    assert job.wait(5) and "personen" in job.view()[1]
    calls = len(fake.calls)
    assert loader.retry("Q1", (), "de")
    fake.fail.clear()
    again = loader.job("Q1", (), "de")
    assert again is not job and again.wait(5) and not again.view()[1]
    # nur die fehlgeschlagene Abfrage ging neu hinaus, der Rest kam aus dem Speicher
    assert fake.calls[calls:] == ["personen"]
    assert not loader.retry("Q1", (), "de")  # ohne Fehler: nichts zu tun


def test_ddb_items_are_checked_only_if_present(monkeypatch):
    fake, asked = Fake(monkeypatch), []
    item = [{"item": {"value": "http://www.wikidata.org/entity/Q5"}, "ddbItem": {"value": "A" * 32}}]
    monkeypatch.setattr(loader_module, "fetch_undated", lambda *a: SparqlResult(item, "fake"))
    monkeypatch.setattr(loader_module, "fetch_ddb_items", lambda ids, c: asked.append(ids) or SparqlResult([], "ddb"))
    job = Loader(client=None).job("Q1", (), "de")
    assert job.wait(5) and asked == [["A" * 32]] and "ddb_objekte" in job.view()[0]
    assert "ddb_objekte" not in fake.calls
