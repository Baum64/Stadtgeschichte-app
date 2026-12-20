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
from stadtgeschichte import wikidata, wikipedia
from stadtgeschichte.segments import DISPLAY_ORDER, THEME_COLORS
from stadtgeschichte.wikidata import City, SparqlResult
from stadtgeschichte.wikipedia import ImageInfo, Summary

IMAGE = ImageInfo("https://upload.wikimedia.org/x/480px-a.jpg", "https://commons.wikimedia.org/wiki/File:A.jpg",
                  "CC BY-SA 3.0", "https://creativecommons.org/licenses/by-sa/3.0/", "User:Brunswyk")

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
                 "fetch_fields", "fetch_fame", "fetch_undated"):
        monkeypatch.setattr(loader_module, attr, lambda *a: SparqlResult([], "fixture"))
    monkeypatch.setattr(wikidata, "search_cities",
                        lambda text, client=None: [WOLFENBUETTEL] if text.upper() == "Q4122" else [])
    # Wikipedia/Commons: feste Antworten statt Netz
    monkeypatch.setattr(wikipedia, "fetch_image_info", lambda file, http, api=None, width=480: IMAGE)
    monkeypatch.setattr(wikipedia, "fetch_summary", lambda url, http: Summary(
        "Schloss Wolfenbüttel", "Das Schloss ist das zweitgrößte erhaltene Schloss in Niedersachsen.", url, "de",
        "Wolfenbuettel Schloss (2006).jpg"))
    st.cache_resource.clear()
    st.cache_data.clear()

    def run(secrets: dict | None = None, **params) -> AppTest:
        at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
        # Unabhängig von einer lokalen .streamlit/secrets.toml: ohne Keys, außer der Test gibt welche vor
        for section, values in {"europeana": {"wskey": ""}, **(secrets or {})}.items():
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
    assert at.get("button_group"), "Umschalter Zeitstrahl/Karte/Tabelle fehlt"
    # Standardansicht: Zeitstrahl, keine Eintragstabelle (nur die Datenlage)
    assert all("Eintrag" not in d.value.columns for d in at.dataframe)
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
    assert hints and "Themen" in hints[0] and "429" not in hints[0]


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
    assert "europeana hinterlegt" in captions and "ddb" not in captions
    page = " ".join(str(getattr(el, "value", "")) for el in at.main) + " ".join(c.value for c in at.caption)
    assert key not in page


def test_table_view_from_url(run_app):
    at = run_app(qid="Q4122", ansicht="tabelle")
    table = at.dataframe[0].value
    assert len(table) > 50 and "Eintrag" in table.columns
    assert "TimelineJS-Export (JSON)" in [b.label for b in at.get("download_button")]


def test_map_view_loads_coordinates_only_when_opened(run_app, monkeypatch):
    asked = []

    def coords(qids, client=None):
        asked.append(len(qids))
        # Schloss Wolfenbüttel in der Stadt, ein Ausreißer in Berlin (wird weggelassen)
        return {q: ((52.1626, 10.5316) if i % 2 else (52.52, 13.40)) for i, q in enumerate(qids)}

    monkeypatch.setattr(wikidata, "fetch_coordinates", coords)
    run_app(qid="Q4122")
    assert asked == []  # Zeitstrahl: keine Koordinatenabfrage
    at = run_app(qid="Q4122", ansicht="karte")
    assert asked and asked[0] > 10
    chart = at.get("plotly_chart")
    assert chart, "Karte fehlt"
    caption = next(c.value for c in at.caption if "Koordinaten in Wikidata" in c.value)
    assert "OpenStreetMap" in caption


def test_map_shows_undated_buildings_only_on_the_map(run_app, monkeypatch):
    uri = lambda q: {"value": f"http://www.wikidata.org/entity/{q}"}
    undated = [{"item": uri("Q142842486"), "itemLabel": {"value": "Hauptfriedhof Wolfenbüttel"},
                "coord": {"value": "Point(10.55108 52.16218)"}},
               {"item": uri("Q18816477"), "itemLabel": {"value": "Oker in Wolfenbüttel"},
                "coord": {"value": "Point(10.53 52.16)"}}]
    monkeypatch.setattr(loader_module, "fetch_undated", lambda qid, c: SparqlResult(undated, "fixture"))
    monkeypatch.setattr(loader_module, "fetch_fields", lambda qids, c=None: SparqlResult(
        [{"item": uri("Q142842486"), "x": uri("Q39614"), "tag": {"value": "thema:architektur"}}], "fixture"))
    monkeypatch.setattr(wikidata, "fetch_coordinates", lambda qids, client=None: {})
    at = run_app(qid="Q4122", ansicht="karte")
    figure = json.loads(at.get("plotly_chart")[0].proto.spec)
    traces = {t["name"]: t for t in figure["data"]}
    assert list(traces) == ["Bauwerke ohne Datum"]  # der Fluss hat kein Thema
    assert traces["Bauwerke ohne Datum"]["customdata"] == ["undatiert:Q142842486"]
    assert any("1 Bauwerke ohne Gründungs- oder Abrissdatum" in c.value for c in at.caption)
    # nicht in der Tabelle (die zeigt nur datierte Einträge)
    table = run_app(qid="Q4122", ansicht="tabelle").dataframe[0].value
    assert not table.apply(lambda row: row.astype(str).str.contains("Hauptfriedhof").any(), axis=1).any()


def test_view_switch_writes_url(run_app):
    at = run_app(qid="Q4122")
    at.get("button_group")[0].set_value("tabelle").run()
    assert at.query_params["ansicht"] == ["tabelle"] or at.query_params["ansicht"] == "tabelle"
    assert any("Eintrag" in d.value.columns for d in at.dataframe)


def test_city_image_always_with_license_and_source(run_app):
    at = run_app(qid="Q4122")
    credit = next(c.value for c in at.caption if c.value.startswith("Bild:"))
    assert "User:Brunswyk" in credit and "CC BY-SA 3.0" in credit and "commons.wikimedia.org" in credit


def test_city_image_without_license_is_only_a_link(run_app, monkeypatch):
    monkeypatch.setattr(wikipedia, "fetch_image_info", lambda *a, **k: None)
    at = run_app(qid="Q4122")
    assert not at.get("imgs") and not any(c.value.startswith("Bild:") for c in at.caption)
    assert any("Bild bei Wikimedia Commons" in m.value for m in at.markdown)


def test_detail_card_with_wikipedia_summary(run_app):
    at = run_app(qid="Q4122", ansicht="tabelle")
    table = at.dataframe[0].value
    row = next(i for i, url in enumerate(table["Artikel"]) if "de.wikipedia.org" in str(url))
    # Zeile auswählen wie im Browser
    from streamlit.testing.v1.element_tree import Dataframe  # noqa: F401
    at.session_state[at.dataframe[0].key] = {"selection": {"rows": [row], "columns": []}}
    at.run()
    texts = " ".join(m.value for m in at.markdown)
    assert "zweitgrößte erhaltene Schloss" in texts
    captions = " ".join(c.value for c in at.caption)
    assert "CC BY-SA 4.0" in captions and "Bild: User:Brunswyk" in captions


def test_period_from_url_and_back(run_app):
    full = run_app(qid="Q4122", ansicht="tabelle")
    total = len(full.dataframe[0].value)
    at = run_app(qid="Q4122", ansicht="tabelle", von="1700", bis="1800")
    slider = next(s for s in at.slider if s.label == "Zeitraum (Jahre)")
    assert tuple(slider.value) == (1700, 1800)
    assert 0 < len(at.dataframe[0].value) < total
    # Regler selbst bewegen: URL folgt
    slider.set_value((1750, 1800)).run()
    assert at.query_params["von"] in ("1750", ["1750"])


def test_display_options_in_popover_not_sidebar(run_app):
    at = run_app(qid="Q4122")
    assert "Handy-Ansicht" not in [t.label for t in at.sidebar.toggle]
    assert "Handy-Ansicht" in [t.label for t in at.toggle]
    assert any(s.label == "Dichte: Einträge je Spur und Zeitabschnitt" for s in at.select_slider)
    # Sport filtert man über die Themen; kein Schalter „Nur mit Wikipedia“ mehr
    labels = [c.label for c in at.checkbox]
    assert not any("Sport" in label or "Wikipedia" in label for label in labels)
    assert next(s for s in at.select_slider if s.label.startswith("Dichte")).value == 10



def themed_fields(qids, client=None):
    """Jedes dritte Item: Thema Religion (wie fetch_fields: item, x, tag)."""
    uri = lambda q: {"value": f"http://www.wikidata.org/entity/{q}"}
    return SparqlResult([{"item": uri(q), "x": uri("Q16970"), "tag": {"value": "thema:religion"}}
                         for q in qids[::3]], "fixture")


def theme_pills(at):
    """Die Legende über dem Inhalt ist der Themenfilter (nicht mehr in der Sidebar)."""
    assert not any(b.key == "themen" for b in at.sidebar.get("button_group"))
    return next(b for b in at.main.get("button_group") if b.key == "themen")


def test_theme_legend_is_the_filter(run_app, monkeypatch):
    monkeypatch.setattr(loader_module, "fetch_fields", themed_fields)
    full = run_app(qid="Q4122", ansicht="tabelle")
    total = full.dataframe[0].value
    assert "Themen" in total.columns
    pills = theme_pills(full)
    # nur Themen, die in der Stadt vorkommen (mit Trefferzahl); alle gewählt
    offered = list(pills.value)
    assert offered == [k for k in DISPLAY_ORDER if k in offered] and len(pills.options) == len(offered)
    # Sport wird immer geladen und über sein Thema gefiltert
    assert {"religion", "sonstiges", "sport"} <= set(offered)
    assert pills.options[offered.index("religion")].startswith("Religion · ")
    # Farben je Pill über CSS (Index der Pill -> Themenfarbe)
    css = "".join(h.proto.body for h in full.get("html"))
    i = offered.index("religion")
    assert f':nth-of-type({i + 1})::before{{background:{THEME_COLORS["religion"]}' in css
    at = run_app(qid="Q4122", ansicht="tabelle", themen="religion,quatsch")
    assert theme_pills(at).value == ["religion"]  # Unbekanntes aus der URL wird ignoriert
    table = at.dataframe[0].value
    assert 0 < len(table) < len(total)
    assert any("Religion" in t for t in table["Themen"])
    none = run_app(qid="Q4122", ansicht="tabelle", themen="-")
    assert theme_pills(none).value == []
    assert len(none.dataframe[0].value) < len(table)
    assert not any("Religion" in t for t in none.dataframe[0].value["Themen"])


def test_theme_click_writes_url_and_keeps_absent_themes(run_app, monkeypatch):
    monkeypatch.setattr(loader_module, "fetch_fields", themed_fields)
    at = run_app(qid="Q4122", ansicht="tabelle")
    assert "themen" not in at.query_params
    offered = list(theme_pills(at).value)
    theme_pills(at).set_value([k for k in offered if k != "religion"]).run()
    rest = [k for k in DISPLAY_ORDER if k != "religion"]
    assert at.query_params["themen"] in (",".join(rest), rest)
    assert not any("Religion" in t for t in at.dataframe[0].value["Themen"])
    assert theme_pills(at).value == [k for k in offered if k != "religion"]
    # alle angebotenen ab: Themen ohne Einträge bleiben gewählt (für die Bilder)
    theme_pills(at).set_value([]).run()
    absent = [k for k in DISPLAY_ORDER if k not in offered]
    assert at.query_params["themen"] in (",".join(absent), absent)
    theme_pills(at).set_value(offered).run()
    assert "themen" not in at.query_params


def fake_picture(source, n):
    from stadtgeschichte.sources import Picture
    return Picture(source, f"{source}{n}", f"{source} Bild {n} [*Titel*]", f"https://thumb/{source}/{n}.jpg",
                   f"https://objekt/{source}/{n}", "CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/",
                   provider=f"Datengeber {source}", year="1759", segments=("museen",))


@pytest.fixture
def image_sources(monkeypatch):
    from stadtgeschichte.sources import Page, commons, ddb, europeana

    calls = []

    def eu(query, key, http, cursor="*", rows=24):
        calls.append(("europeana", query, cursor, rows, key))
        start = 0 if cursor == "*" else int(cursor)
        return Page(tuple(fake_picture("europeana", start + i) for i in range(rows)), 100, str(start + rows),
                    {"museen": 80, "bibliotheken": 20})

    def dd(query, http, offset=0, rows=24):
        calls.append(("ddb", query, offset, rows, None))
        return Page(tuple(fake_picture("ddb", offset + i) for i in range(3)), 3, None, {"bibliotheken": 3})

    monkeypatch.setattr(europeana, "search", eu)
    monkeypatch.setattr(ddb, "search", dd)
    monkeypatch.setattr(wikidata, "fetch_images", lambda qids, client=None: {q: f"{q}.jpg" for q in qids[:5]})
    monkeypatch.setattr(wikipedia, "fetch_image_infos",
                        lambda files, http, api=None, width=320: {f: IMAGE for f in files})
    return calls


def test_images_view_without_europeana_key(run_app, image_sources):
    at = run_app(qid="Q4122", ansicht="bilder")
    pills = next(b for b in at.get("button_group") if b.label == "Quellen")
    assert pills.value == ["ddb", "commons"]  # Europeana nur mit Key
    assert {c[0] for c in image_sources} == {"ddb"}
    query = image_sources[0][1]
    assert query.terms == ("Wolfenbüttel",) and query.years is None and query.only_images
    texts = " ".join(m.value for m in at.markdown)
    assert ":violet-badge[DDB]" in texts and ":green-badge[Commons]" in texts
    assert "\\[\\*Titel\\*\\]" in texts  # Titel aus fremden Quellen ohne Markdown-Wirkung
    captions = " ".join(c.value for c in at.caption)
    assert "Lizenz: [CC BY 4.0]" in captions and "Datengeber ddb" in captions and "Zum Objekt" in captions
    assert "Deutsche Digitale Bibliothek nach Themen: Bibliotheken & Drucke 3" in captions


def test_images_view_with_key_pages_and_themes(run_app, image_sources):
    at = run_app(secrets={"europeana": {"wskey": "geheim"}}, qid="Q4122", ansicht="bilder", themen="museen",
                 von="1700", bis="1800")
    eu = [c for c in image_sources if c[0] == "europeana"]
    assert eu and eu[0][4] == "geheim" and eu[0][2] == "*" and eu[0][3] == 8  # 24 Bilder auf 3 Quellen
    query = eu[0][1]
    assert query.years == (1700, 1800) and query.themes == frozenset({"museen"})
    shown = sum(":blue-badge[Europeana]" in m.value for m in at.markdown)
    assert shown == 8
    next(b for b in at.button if b.label == "Mehr laden").click().run()
    eu = [c for c in image_sources if c[0] == "europeana"]
    assert [c[2] for c in eu] == ["*", "8"]  # zweite Seite mit Cursor, DDB ist fertig
    assert sum(":blue-badge[Europeana]" in m.value for m in at.markdown) == 16
    assert "geheim" not in " ".join(m.value for m in [*at.markdown, *at.caption])


def test_detail_card_opens_images_for_entry(run_app, image_sources):
    at = run_app(qid="Q4122", ansicht="tabelle")
    table = at.dataframe[0].value
    row = next(i for i, cat in enumerate(table["Kategorie"]) if cat.startswith("Bauwerke"))
    label = table["Eintrag"][row]
    at.session_state[at.dataframe[0].key] = {"selection": {"rows": [row], "columns": []}}
    at.run()
    next(b for b in at.button if b.label == "Bilder dazu").click().run()
    assert at.query_params["ansicht"] in ("bilder", ["bilder"])
    query = [c for c in image_sources if c[0] == "ddb"][-1][1]
    assert label in query.terms and query.years is None


NEARBY = [
    ("Marienkirche (Wolfenbüttel)", 49.0, "Q3", 1608, None),
    ("Schloss Wolfenbüttel", 480.0, "Q2", 1283, None),
    ("Abgerissenes Tor", 300.0, "Q5", 1600, 1800),
    ("Wolfenbüttel", 4.0, "Q4122", None, None),  # die Stadt selbst
    *[(f"Haus {i}", 1000.0 + i * 100, f"Q9{i}", None, None) for i in range(40)],
]


@pytest.fixture
def nearby(monkeypatch):
    from stadtgeschichte import naehe

    calls = []

    def fake(lat, lon, lang, http):
        calls.append((lat, lon, lang))
        return sorted((naehe.Place(t, f"https://de.wikipedia.org/wiki/{t.replace(' ', '_')}", 52.16, 10.53, d, q)
                       for t, d, q, _s, _e in NEARBY), key=lambda p: p.dist)  # wie fetch_nearby

    monkeypatch.setattr(naehe, "fetch_nearby", fake)
    uri = "http://www.wikidata.org/"
    rows = [{"item": {"value": uri + "entity/" + q}, "prop": {"value": uri + "prop/direct/" + p},
             "jahr": {"value": str(y)}} for _t, _d, q, s, e in NEARBY for p, y in (("P571", s), ("P576", e)) if y]
    monkeypatch.setattr(wikidata, "fetch_place_dates", lambda qids, client=None: rows)
    return calls


def test_nearby_view_around_city(run_app, nearby):
    at = run_app(qid="Q4122", ansicht="naehe")
    assert nearby and nearby[0][2] == "de"
    assert not any(b.key == "themen" for b in at.get("button_group"))  # filtert nicht nach Themen
    table = at.dataframe[0].value
    assert "Wolfenbüttel" not in list(table["Ort"])  # Mittelpunkt nicht als Treffer
    assert list(table["Ort"][:2]) == ["Marienkirche (Wolfenbüttel)", "Abgerissenes Tor"]
    # Mittelpunkt immer die Stadt, keine Auswahl für Fußweg oder anderen Ort
    assert [t.key for t in at.text_input] == ["suchtext"]  # nur die Stadtsuche, keine Ortssuche
    assert not [b for b in at.get("button_group") if b.label in ("Mittelpunkt", "Fußweg")]
    assert set(at.query_params) <= {"qid", "ansicht", "lang"}
    # „Was stand hier um …?“ ist standardmäßig an (1750)
    assert next(t for t in at.toggle if t.label == "Was stand hier um …?").value is True
    caption = next(c.value for c in at.caption if "im Umkreis von" in c.value)
    assert "2,5 km" in caption and "um 1750" in caption and "Standort wird nicht abgefragt" in caption
    assert set(at.dataframe[0].value["Ort"]) == {"Marienkirche (Wolfenbüttel)", "Schloss Wolfenbüttel",
                                                 "Abgerissenes Tor"}
    next(s for s in at.slider if s.label == "Zeitpunkt (Jahr)").set_value(1900).run()
    assert "Abgerissenes Tor" not in set(at.dataframe[0].value["Ort"])
    # ausgeschaltet: alle im Umkreis (2,5 km: nur 19 im Radius, also die 25 nächsten)
    next(t for t in at.toggle if t.label == "Was stand hier um …?").set_value(False).run()
    assert len(at.dataframe[0].value) == 25




def test_click_on_more_marker_narrows_period(run_app, monkeypatch):
    """Klick auf „+N weitere“ im Zeitstrahl: Zeitraum-Filter springt auf den Abschnitt."""
    import streamlit_timeline

    seen = []

    def component(items, groups, options, key, default=None):
        items = json.loads(items)
        seen.append(items)
        markers = [i["id"] for i in items if i["id"].startswith("mehr:")]
        return markers[0] if markers and len(seen) == 1 else None

    monkeypatch.setattr(streamlit_timeline, "_component_func", component)
    at = run_app(qid="Q4122")
    marker = next(i for i in seen[0] if i["id"].startswith("mehr:"))
    _, _, start, end = marker["id"].split(":")
    slider = next(s for s in at.slider if s.label == "Zeitraum (Jahre)")
    assert tuple(slider.value) == (int(start), int(end))
    assert at.query_params["von"] in (start, [start])
    assert not at.warning
