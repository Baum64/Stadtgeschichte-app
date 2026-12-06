"""Die ganze App offline durchlaufen (``streamlit.testing.v1.AppTest``).

Statt Wikidata liefern die Fixtures für Wolfenbüttel die Antworten: Die Abfragefunktionen
im Loader und die Stadtsuche werden ersetzt. ``app.py`` importiert sie bei jedem Durchlauf
neu aus den Modulen, deshalb greift ``monkeypatch`` auf Modulebene.
"""

import json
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

    def run(**params) -> AppTest:
        at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
        for key, value in params.items():
            at.query_params[key] = value
        at.run()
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
