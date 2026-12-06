"""Die ganze App offline durchlaufen (``streamlit.testing.v1.AppTest``).

Statt Wikidata liefern die Fixtures für Wolfenbüttel die Antworten: Die Abfragefunktionen
im Loader und die Stadtsuche werden ersetzt. ``app.py`` importiert sie bei jedem Durchlauf
neu aus den Modulen, deshalb greift ``monkeypatch`` auf Modulebene.
"""

import json
import time
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from stadtgeschichte import loader as loader_module
from stadtgeschichte import wikidata
from stadtgeschichte.wikidata import City, SparqlResult

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"


def fixture(name: str) -> SparqlResult:
    path = FIXTURES / f"{name}.json"
    rows = json.loads(path.read_text(encoding="utf-8"))["results"]["bindings"] if path.exists() else []
    return SparqlResult(rows=rows, endpoint="fixture")


WOLFENBUETTEL = City("Q4122", "Wolfenbüttel", "Kreisstadt in Niedersachsen", "Q183", "Deutschland",
                     "Landkreis Wolfenbüttel")


@pytest.fixture
def run_app(monkeypatch):
    monkeypatch.setattr(loader_module, "fetch_category", lambda q, name, c: fixture(f"wolfenbuettel_{name}"))
    monkeypatch.setattr(loader_module, "fetch_series", lambda qids, c: fixture("wolfenbuettel_serien"))
    for attr in ("fetch_predecessors", "fetch_districts", "fetch_district_buildings", "fetch_athletes",
                 "fetch_fields"):
        monkeypatch.setattr(loader_module, attr, lambda *a: SparqlResult([], "fixture"))
    monkeypatch.setattr(wikidata, "search_cities",
                        lambda text, client=None: [WOLFENBUETTEL] if text.upper() == "Q4122" else [])
    st.cache_resource.clear()
    st.cache_data.clear()

    def run(secrets: dict | None = None, **params) -> AppTest:
        at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
        for section, values in (secrets or {}).items():
            at.secrets[section] = values
        for key, value in params.items():
            at.query_params[key] = value
        at.run()
        # Der Ladevorgang läuft im Hintergrund weiter (auch mit Fakes ein paar ms): neu
        # ausführen, bis kein Fortschrittsbalken mehr da ist, also alles geladen ist.
        for _ in range(100):
            if not at.get("progress"):
                break
            time.sleep(0.02)
            at.run()
        assert not at.get("progress"), "Laden wurde nicht fertig"
        assert not at.exception, [e.value for e in at.exception]
        return at

    yield run
    st.cache_resource.clear()
    st.cache_data.clear()


def test_start_page_without_city(run_app):
    at = run_app()
    assert at.title[0].value == "Stadtgeschichte"
    assert {b.label for b in at.button} >= {"Wolfenbüttel", "Steyr", "Mainz", "Izmir"}


def test_city_page_renders(run_app):
    at = run_app(qid="Q4122")
    assert at.header[0].value == "Wolfenbüttel"
    assert "Zeitstrahl" in [s.value for s in at.subheader]
    assert not at.warning
    facts = {m.label: m.value for m in at.metric}
    assert "Gründung" not in facts  # Wolfenbüttel hat in Wikidata kein P571: keine leere Kennzahl
    assert "Einwohner" in facts and facts["Einwohner"].replace(".", "").isdigit()
    assert int(facts["Einträge"].replace(".", "")) > 50


def test_debug_tools_only_with_debug(run_app):
    normal = run_app(qid="Q4122")
    assert "Daten neu laden" not in [b.label for b in normal.button]
    assert "Diagnose" not in [e.label for e in normal.expander]
    debug = run_app(qid="Q4122", debug="1")
    assert "Daten neu laden" in [b.label for b in debug.button]
    assert "Diagnose" in [e.label for e in debug.expander]
    panel = next(e for e in debug.expander if e.label == "Diagnose")
    steps = panel.dataframe[0].value
    assert "stammdaten" in " ".join(steps["Abfrage"])
    assert "Fehler" not in set(steps["Herkunft"])  # Fakes liefern ohne Herkunftsangabe


def test_failed_follow_up_is_a_hint_not_a_warning(run_app, monkeypatch):
    def fail(*a):
        raise wikidata.WikidataError("QLever: HTTP 429")

    monkeypatch.setattr(loader_module, "fetch_fields", fail)
    monkeypatch.setattr(loader_module, "fetch_category",
                        lambda q, name, c: fail() if name == "personen" else fixture(f"wolfenbuettel_{name}"))
    at = run_app(qid="Q4122")
    # Kategorie fehlt: Hinweis mit Grund in Alltagssprache, ohne technische Details
    problems = [m.value for m in at.markdown if "konnte nicht geladen werden" in m.value]
    assert len(problems) == 1 and "Personen" in problems[0] and "ausgelastet" in problems[0]
    assert "429" not in problems[0] and "QLever" not in problems[0]
    assert "Erneut versuchen" in [b.label for b in at.button]
    hints = [c.value for c in at.caption if "Gerade nicht verfügbar" in c.value]
    assert hints and "Fachgebiete" in hints[0] and "429" not in hints[0]


def test_snapshots_are_seeded_once_at_start(run_app, monkeypatch):
    from stadtgeschichte import snapshot

    calls = []
    monkeypatch.setattr(snapshot, "load_all", lambda cache: calls.append(cache) or 0)
    run_app(qid="Q4122")
    run_app(qid="Q4122")  # get_client ist gecacht: kein zweites Einspielen
    assert len(calls) == 1 and calls[0] is not None and calls[0].enabled


def test_shipped_snapshots_are_readable_and_cover_the_examples():
    from stadtgeschichte import snapshot

    for qid in snapshot.EXAMPLES.values():
        data = snapshot.read(snapshot.SNAPSHOT_DIR / f"{qid}.json.gz")
        assert data["qid"] == qid and len(data["entries"]) > 10
        # nur Wikidata-Antworten, keine Keys
        assert all(len(e) == 4 for e in data["entries"])


def test_api_key_status_without_revealing_the_key(run_app):
    key = "geheimer-test-key-42"
    at = run_app(secrets={"europeana": {"wskey": key}}, qid="Q4122", debug="1")
    panel = next(e for e in at.expander if e.label == "Diagnose")
    captions = " ".join(c.value for c in panel.caption)
    assert "europeana hinterlegt" in captions and "ddb fehlt" in captions
    page = " ".join(str(getattr(el, "value", "")) for el in at.main) + " ".join(c.value for c in at.caption)
    assert key not in page
