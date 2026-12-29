"""Parsing gegen gespeicherte SPARQL-Antworten (offline).

Die Fixtures sind echte Antworten für Wolfenbüttel (Q4122) und Mainz (Q1720), abgerufen
am 29.11.2026, siehe tests/fixtures/README.md. Ändert sich Wikidata, bleiben die Tests
stabil, weil sie nur die gespeicherten Antworten lesen.
"""

import json
import math
from pathlib import Path

import pytest

from stadtgeschichte.timeline import DateValue, make_entry, vis_groups, vis_items
from stadtgeschichte.wikidata import (
    CATEGORIES,
    Config,
    SparqlResult,
    build_timeline,
    load_query,
    parse_einwohner,
    parse_search,
    search_cities,
)

FIXTURES = Path(__file__).parent / "fixtures"


def rows(name: str) -> list[dict]:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))["results"]["bindings"]


def results(prefix: str, names=CATEGORIES) -> dict[str, SparqlResult]:
    out = {}
    for name in names:
        path = FIXTURES / f"{prefix}_{name}.json"
        if path.exists():
            out[name] = SparqlResult(rows=rows(f"{prefix}_{name}"), endpoint="fixture")
    return out


@pytest.fixture(scope="module")
def wolfenbuettel():
    return build_timeline("Q4122", results("wolfenbuettel"))


def by_label(tl, label):
    found = [e for e in tl.entries if e.label == label]
    assert found, f"{label!r} fehlt"
    return found[0]


# --- Stammdaten -----------------------------------------------------------------------


def test_city_info(wolfenbuettel):
    c = wolfenbuettel.city
    assert c.label == "Wolfenbüttel"
    assert c.description == "Stadt in Niedersachsen"
    assert c.country_label == "Deutschland"
    assert c.admin_labels == ["Landkreis Wolfenbüttel"]
    assert c.image_file == "August II-Marktplatz Wolfenbuettel.jpg"
    assert c.image_url.startswith("https://commons.wikimedia.org/wiki/Special:FilePath/August%20II")
    assert c.image_page_url == "https://commons.wikimedia.org/wiki/File:August_II-Marktplatz_Wolfenbuettel.jpg"
    assert c.commons_category == "Wolfenbüttel"
    assert c.coord == pytest.approx((52.1622, 10.5369), abs=1e-3)
    assert c.wiki_url == "https://de.wikipedia.org/wiki/Wolfenb%C3%BCttel"
    # Kein P2184 bei Wolfenbüttel -> Abschnitt "Geschichte" im Stadtartikel
    assert c.history_url == c.wiki_url + "#Geschichte"


def test_mainz_history_article_and_bce_founding():
    tl = build_timeline("Q1720", results("mainz"))
    assert tl.city.history_url == "https://de.wikipedia.org/wiki/Geschichte_der_Stadt_Mainz"
    founding = by_label(tl, "Gründung von Mainz")
    assert (founding.start, founding.date_label, founding.shape) == ("-0011-01-01", "12 v. Chr.", "point")
    assert founding.start_year == -11


def test_mainz_p793_events_use_item_dates():
    tl = build_timeline("Q1720", results("mainz"))
    sieges = [e for e in tl.entries if e.kind == "ereignis_an"]
    assert len(sieges) == 5
    e = by_label(tl, "Belagerung von Mainz 1689")
    # Beginn und Ende am Ereignis-Item (keine Qualifikatoren) -> Intervall
    assert (e.start, e.end, e.shape) == ("1689-06-01", "1689-09-08", "range")
    assert e.wiki_url.startswith("https://de.wikipedia.org/")


# --- Kategorien -----------------------------------------------------------------------


def test_buildings_as_intervals_until_today(wolfenbuettel):
    hab = by_label(wolfenbuettel, "Herzog August Bibliothek")
    assert (hab.group, hab.start, hab.ongoing, hab.date_label) == ("bauwerke", "1572-01-01", True, "seit 1572")
    assert hab.wiki_url == "https://de.wikipedia.org/wiki/Herzog_August_Bibliothek"
    schloss = by_label(wolfenbuettel, "Schloss Wolfenbüttel")
    assert schloss.start == "1283-01-01"
    closed = by_label(wolfenbuettel, "Kollegiatstift Beatae Mariae Virginis")
    assert (closed.start, closed.end, closed.date_label) == ("1561-01-01", "1618-12-31", "1561 – 1618")


def test_fuzzy_century_entry_is_interval(wolfenbuettel):
    fuzzy = [e for e in wolfenbuettel.entries if e.fuzzy]
    assert fuzzy, "mindestens ein Eintrag mit Jahrhundert-Genauigkeit erwartet"
    epitaph = by_label(wolfenbuettel, "Epitaph für Paul Francke")
    assert (epitaph.precision, epitaph.start, epitaph.shape) == (7, "1601-01-01", "range")
    assert epitaph.date_label == "seit 17. Jahrhundert"


def test_affiliation_bars(wolfenbuettel):
    zug = {e.label: e for e in wolfenbuettel.entries if e.group == "zugehoerigkeit"}
    assert set(zug) == {"Fürstentum Braunschweig-Wolfenbüttel", "Herzogtum Braunschweig", "Landkreis Wolfenbüttel"}
    f = zug["Fürstentum Braunschweig-Wolfenbüttel"]
    assert (f.start, f.end, f.date_label) == ("1269-01-01", "1814-12-31", "1269 – 1814")
    assert zug["Herzogtum Braunschweig"].date_label == "1814 – 1918"
    lk = zug["Landkreis Wolfenbüttel"]
    assert lk.ongoing and lk.date_label == "seit 1941"
    # P17 Deutschland und P1376/P36 ohne Datum erscheinen nicht
    assert wolfenbuettel.stats["zugehoerigkeit"].found == 8
    assert wolfenbuettel.stats["zugehoerigkeit"].dated == 3


def test_mayor_via_position_held(wolfenbuettel):
    mayors = [e for e in wolfenbuettel.entries if e.kind == "buergermeister"]
    assert [m.label for m in mayors] == ["Ivica Lukanić"]  # Thomas Pink hat kein Datum
    m = mayors[0]
    assert (m.group, m.type_label) == ("personen", "Bürgermeister")  # keine eigene Spur
    assert (m.start, m.ongoing, m.precision, m.date_label) == ("2021-11-01", True, 11, "seit 1. November 2021")


def test_events_in_city_without_conferences(wolfenbuettel):
    events = [e for e in wolfenbuettel.entries if e.kind == "ereignis_in"]
    assert len(events) == 10
    battle = by_label(wolfenbuettel, "Schlacht bei Wolfenbüttel")
    assert (battle.start, battle.shape, battle.date_label) == ("1641-06-29", "point", "29. Juni 1641")
    # nur englischer Artikel -> en.wikipedia
    assert battle.wiki_url.startswith("https://en.wikipedia.org/")
    assert not any("Konferenz" in e.type_label or "Workshop" in e.type_label for e in events)


def test_links_prefer_de_then_en_then_wikidata(wolfenbuettel):
    for e in wolfenbuettel.entries:
        assert e.wikidata_url == f"https://www.wikidata.org/wiki/{e.qid}"
        if e.has_wikipedia:
            assert e.wiki_url.startswith(("https://de.wikipedia.org/", "https://en.wikipedia.org/"))
        else:
            assert e.wiki_url == e.wikidata_url
    assert any(e.wiki_url.startswith("https://de.") for e in wolfenbuettel.entries)
    assert any(not e.has_wikipedia for e in wolfenbuettel.entries)


def test_population(wolfenbuettel):
    pop = wolfenbuettel.population
    assert len(pop) == 9
    assert pop[0][1:] == (51569, "31. Dezember 2013")
    assert pop[-1][1:] == (52511, "31. Dezember 2025")
    assert [p[0] for p in pop] == sorted(p[0] for p in pop)


def test_population_qlever_format_is_identical():
    """QLever liefert Zahlen als 51569.0 und Daten ohne "+"; Ergebnis muss gleich sein."""
    a, _ = parse_einwohner(rows("wolfenbuettel_einwohner"))
    b, _ = parse_einwohner(rows("wolfenbuettel_einwohner_qlever"))
    assert a == b


def test_stats_summary(wolfenbuettel):
    s = wolfenbuettel.stats
    assert s["ereignisse_an"].found == 0
    assert (s["ereignisse_in"].found, s["ereignisse_in"].dated) == (9, 9)
    assert (s["sport"].found, s["sport"].dated) == (1, 1)
    assert (s["bauwerke"].found, s["bauwerke"].dated) == (43, 43)
    assert s["bauwerke"].precisions[7] == 1
    assert s["einwohner"].dated == 9


def test_ids_unique_and_sorted(wolfenbuettel):
    ids = [e.id for e in wolfenbuettel.entries]
    assert len(ids) == len(set(ids))
    years = [e.start_year for e in wolfenbuettel.sorted_entries()]
    assert years == sorted(years)
    assert wolfenbuettel.year_range()[0] == math.floor(min(e.start_year for e in wolfenbuettel.entries))


# --- Duplikate, Fehler ----------------------------------------------------------------


def _row(item, label, **dates):
    r = {"item": {"type": "uri", "value": f"http://www.wikidata.org/entity/{item}"},
         "itemLabel": {"type": "literal", "value": label}}
    for col, (t, p) in dates.items():
        r[col] = {"type": "literal", "value": t}
        r[col + "p"] = {"type": "literal", "value": str(p)}
    return r


def test_duplicates_from_events_and_buildings_are_merged():
    res = {
        "ereignisse_in": SparqlResult([_row("Q1", "Fest", p585=("+1900-05-01T00:00:00Z", 11))], "x"),
        "bauwerke": SparqlResult([_row("Q1", "Fest", p571=("+1900-01-01T00:00:00Z", 9)),
                                  _row("Q2", "Turm", p571=("+1300-01-01T00:00:00Z", 7))], "x"),
    }
    tl = build_timeline("Q9", res)
    assert sorted(e.id for e in tl.entries) == ["bauwerk:Q2", "ereignis_in:Q1"]


def test_errors_are_kept_per_category():
    tl = build_timeline("Q4122", results("wolfenbuettel", ["stammdaten", "bauwerke"]),
                        errors={"zugehoerigkeit": "Zeitüberschreitung nach 60 s"})
    assert tl.errors == {"zugehoerigkeit": "Zeitüberschreitung nach 60 s"}
    assert tl.city.label == "Wolfenbüttel"
    assert {e.group for e in tl.entries} == {"bauwerke"}


def test_broken_category_does_not_break_timeline():
    bad = SparqlResult([{"stmt": {"value": "x"}, "start": {"value": "kaputt"}, "startp": {"value": "9"}}], "x")
    tl = build_timeline("Q4122", {**results("wolfenbuettel", ["stammdaten"]), "zugehoerigkeit": bad})
    assert "zugehoerigkeit" in tl.errors


# --- Suche ----------------------------------------------------------------------------


class FakeClient:
    """Liefert gespeicherte Antworten statt HTTP."""

    config = Config()

    def search_entities(self, text, limit=20):
        return json.loads((FIXTURES / "wolfenbuettel_wbsearch.json").read_text())["search"]

    def sparql(self, query):
        assert "wd:Q4122" in query
        return SparqlResult(rows("wolfenbuettel_suche"), "fixture")


def test_search_wolfenbuettel_first_and_only_de_at():
    cities = search_cities("Wolfenbüttel", FakeClient())
    assert cities[0].qid == "Q4122"
    assert cities[0].country_label == "Deutschland"
    assert cities[0].admin_label == "Landkreis Wolfenbüttel"
    assert "Landkreis Wolfenbüttel" in cities[0].display
    assert all(c.country_qid in ("Q183", "Q40") for c in cities)
    qids = {c.qid for c in cities}
    # Der Landkreis selbst (Q6041) ist keine Siedlung und fehlt
    assert "Q6041" not in qids
    # "Wolfenbüttel" in Paramaribo (Suriname) liefert wbsearchentities mit, der Filter nicht
    assert "Q42363044" in {h["id"] for h in FakeClient().search_entities("Wolfenbüttel")}
    assert "Q42363044" not in qids


def test_parse_search_keeps_search_order():
    r = rows("wolfenbuettel_suche")
    order = [c.qid for c in parse_search(r, ["Q4122"])]
    assert order == ["Q4122"]
    assert parse_search(r, ["Q90"]) == []  # Paris ist nicht in den Treffern



def test_parse_search_drops_municipality_containing_earlier_hit():
    def hit(q, label, admin=""):
        row = {"item": {"value": f"http://www.wikidata.org/entity/{q}"}, "itemLabel": {"value": label},
               "country": {"value": "http://www.wikidata.org/entity/Q219"}}
        if admin:
            row["admin"] = {"value": f"http://www.wikidata.org/entity/{admin}"}
        return row
    # Plowdiw (Stadt, liegt in Q4365146) und die gleichnamige Gemeinde Q4365146
    r = [hit("Q459", "Plowdiw", "Q4365146"), hit("Q4365146", "Plowdiw", "Q1"), hit("Q7", "Plowdiw-Nord")]
    assert [c.qid for c in parse_search(r, ["Q459", "Q4365146", "Q7"])] == ["Q459", "Q7"]
    # steht die Gemeinde vorn, bleiben beide (die Stadt liegt nicht „über“ ihr)
    assert [c.qid for c in parse_search(r, ["Q4365146", "Q459"])] == ["Q4365146", "Q459"]


def test_search_accepts_municipalities():
    q = load_query("suche", values="wd:Q2807", countries="wd:Q29")
    assert "FILTER(?siedlung IN (wd:Q486972, wd:Q15284, wd:Q2261863, wd:Q6754979))" in q

# --- Export und Darstellung -----------------------------------------------------------


def test_timelinejs_export(wolfenbuettel):
    data = wolfenbuettel.to_timelinejs()
    json.dumps(data)  # serialisierbar
    assert data["title"]["text"]["headline"] == "Wolfenbüttel"
    assert data["title"]["media"]["credit"].endswith(">Wikimedia Commons</a>")
    eras = {e["text"]["headline"]: e for e in data["eras"]}
    assert eras["Fürstentum Braunschweig-Wolfenbüttel"]["start_date"] == {"year": 1269}
    assert eras["Fürstentum Braunschweig-Wolfenbüttel"]["end_date"] == {"year": 1814}
    hab = next(ev for ev in data["events"] if "Herzog August Bibliothek" in ev["text"]["headline"])
    assert hab["start_date"] == {"year": 1572}
    assert "end_date" in hab  # bis heute
    assert hab["group"] == "Bauwerke & Institutionen"
    battle = next(ev for ev in data["events"] if "Schlacht bei" in ev["text"]["headline"])
    assert battle["start_date"] == {"year": 1641, "month": 6, "day": 29}
    assert "end_date" not in battle


def test_vis_items(wolfenbuettel):
    items = vis_items(wolfenbuettel.entries)
    by_id = {i["id"]: i for i in items}
    assert by_id["ereignis_in:Q10671411"]["type"] == "point"
    hab = by_id["bauwerk:Q663820"]
    assert hab["type"] == "range" and hab["end"] > hab["start"]
    fuzzy = by_id["bauwerk:Q134703593"]
    assert "dashed" in fuzzy["style"]
    # oben Rahmen und Ereignisse, darunter Bauwerke, Einwohner, Personen
    assert [g["id"] for g in vis_groups(wolfenbuettel.entries, ("einwohner",))] == [
        "zugehoerigkeit", "ereignisse", "sport", "bauwerke", "einwohner", "personen"]


def test_building_arrows():
    def entry(**dates):
        return make_entry(id="bauwerk:Q1", label="Turm", description="", kind="bauwerk", group="bauwerke",
                          wiki_url="u", wikidata_url="u", **dates)

    y1500, y1900 = DateValue("+1500-00-00T00:00:00Z", 9), DateValue("+1900-00-00T00:00:00Z", 9)
    closed, ongoing, only_end = entry(start=y1500, end=y1900), entry(start=y1500), entry(end=y1900)

    assert vis_items([only_end])[0]["className"] == "bau-ende"
    assert vis_items([ongoing])[0]["className"] == "bau-balken bau-von"

    # Beginn und Ende bekannt: immer ein einziger Balken, auch in der Kompaktansicht
    for compact in (False, True):
        [item] = vis_items([closed], compact_buildings=compact)
        assert (item["type"], item["className"]) == ("range", "bau-balken bau-von bau-bis")
        assert item["end"] > item["start"]
    # bis heute: in der Kompaktansicht nur der Startpfeil
    [item] = vis_items([ongoing], compact_buildings=True)
    assert (item["type"], item["className"]) == ("point", "bau-start")
    assert "<style>" in vis_groups([closed])[0]["content"]


def test_vertical_lane_labels():
    e = make_entry(id="bauwerk:Q1", label="Turm", description="", kind="bauwerk", group="bauwerke",
                   wiki_url="u", wikidata_url="u", start=DateValue("+1500-00-00T00:00:00Z", 9))
    wide = vis_groups([e], ("einwohner",))
    tall = vis_groups([e], ("einwohner",), vertical=True)
    assert "writing-mode" not in "".join(g["content"] for g in wide)
    assert "writing-mode:vertical-rl" in tall[0]["content"]
    assert wide[0]["content"].startswith("Bauwerke & Institutionen<style>")
    assert tall[0]["content"].startswith("Bauwerke<style>")
    assert [g["id"] for g in wide] == ["bauwerke", "einwohner"]


def test_all_items_use_compact_rows(wolfenbuettel):
    for item in vis_items(wolfenbuettel.entries):
        assert item["style"].endswith("font-size:12px; line-height:12px;")
        assert "background-color" in item["style"] or item["type"] == "point"  # volle Balken


def test_wikipedia_badge_only_with_article(wolfenbuettel):
    items = {i["id"]: i for i in vis_items(wolfenbuettel.entries)}
    assert 'href="https://de.wikipedia.org/wiki/Herzog_August_Bibliothek" target="_blank"' in items["bauwerk:Q663820"]["content"]
    battle = items["ereignis_in:Q10671411"]  # nur englischer Artikel
    assert 'href="https://en.wikipedia.org/' in battle["content"] and "Wikipedia (englisch)" in battle["content"]
    no_article = next(e for e in wolfenbuettel.entries if not e.has_wikipedia)
    assert "W↗" not in items[no_article.id]["content"]


# --- Europeana / DDB ------------------------------------------------------------------


def test_city_archive_links(wolfenbuettel):
    links = dict(wolfenbuettel.city.links)
    assert links["Europeana"] == "https://data.europeana.eu/place/167"
    assert links["DDB-Suche"] == "https://www.deutsche-digitale-bibliothek.de/searchresults?query=%22Wolfenb%C3%BCttel%22"


def test_building_archive_links(wolfenbuettel):
    hab = by_label(wolfenbuettel, "Herzog August Bibliothek")
    assert hab.link("Europeana") == "https://data.europeana.eu/organisation/4441"
    assert hab.link("DDB") == "https://www.deutsche-digitale-bibliothek.de/organization/352XKS2HXYFRLY24AF5Q3N74AEAEAR4X"
    schule = by_label(wolfenbuettel, "Große Schule")
    # keine IDs -> Suche nach dem Namen plus Ort
    assert schule.link("Europeana") == "" and schule.link("DDB") == ""
    assert schule.link("DDB-Suche").endswith("query=%22Gro%C3%9Fe%20Schule%22%20Wolfenb%C3%BCttel")
    # Ort schon im Namen -> nicht doppelt
    schloss = by_label(wolfenbuettel, "Schloss Wolfenbüttel")
    assert schloss.link("Europeana-Suche").endswith("query=%22Schloss%20Wolfenb%C3%BCttel%22")


def test_persons_lane(wolfenbuettel):
    persons = [e for e in wolfenbuettel.entries if e.kind == "person"]
    assert len(persons) == 100
    assert wolfenbuettel.stats["personen"].found == 100
    lessing = by_label(wolfenbuettel, "Gotthold Ephraim Lessing")
    # kein Zeitraum für den Wirkungsort -> Lebensdaten
    assert (lessing.start, lessing.end, lessing.shape) == ("1729-01-22", "1781-02-15", "range")
    assert lessing.date_label == "22. Januar 1729 – 15. Februar 1781"
    assert lessing.type_label == "Wirkungsort"
    assert lessing.link("Europeana") == "https://data.europeana.eu/agent/base/59996"
    assert lessing.link("DDB") == "https://www.deutsche-digitale-bibliothek.de/person/gnd/118572121"
    assert lessing.wiki_url.startswith("https://de.wikipedia.org/")
    leibniz = by_label(wolfenbuettel, "Gottfried Wilhelm Leibniz")
    # Wirkungsort ab 1690 (P937 mit P580), ohne Ende -> bis zum Tod
    assert (leibniz.start, leibniz.end) == ("1690-01-01", "1716-11-14")
    assert leibniz.date_label.startswith("Wirkungsort 1690 – ") and "Lebensdaten 1. Juli 1646" in leibniz.date_label
    walbaum = by_label(wolfenbuettel, "Johann Julius Walbaum")
    assert walbaum.type_label == "geboren hier, Wirkungsort"
    # Bekanntheit = Wikipedia-Sprachversionen; Leibniz vor Lessing
    top = sorted(persons, key=lambda e: -e.weight)
    assert top[0].label == "Gottfried Wilhelm Leibniz" and leibniz.weight > lessing.weight > 0


def test_living_person_open_end(wolfenbuettel):
    alive = [e for e in wolfenbuettel.entries if e.kind == "person" and e.ongoing]
    assert alive and all(e.date_label.startswith("geb. ") for e in alive)


def test_person_archive_links(wolfenbuettel):
    mayor = by_label(wolfenbuettel, "Ivica Lukanić")
    assert [n for n, _ in mayor.links] == ["Europeana-Suche", "DDB-Suche"]
    # Events bekommen keine Archiv-Links (nur Wikipedia)
    assert by_label(wolfenbuettel, "Schlacht bei Wolfenbüttel").links == ()


def test_building_ddb_item_from_row():
    from stadtgeschichte.wikidata import _Item
    item = _Item("Q116523174")
    item.add_row({"itemLabel": {"value": "Fachwerkhaus Marktstraße 11"},
                  "ddbItem": {"value": "YTGDNV3VMH7LST3YKKJ4RBZPRNAIF4NN"}}, [])
    assert dict(item.archive_links("Bensheim"))["DDB"].endswith("/item/YTGDNV3VMH7LST3YKKJ4RBZPRNAIF4NN")


def test_only_confirmed_ddb_items_are_linked():
    good, dead = "A" * 32, "YTGDNV3VMH7LST3YKKJ4RBZPRNAIF4NN"
    row = lambda q, i: {"item": {"value": f"http://www.wikidata.org/entity/{q}"}, "itemLabel": {"value": q + " Haus"},
                        "p571": {"value": "1800-01-01T00:00:00Z"}, "p571p": {"value": "9"}, "ddbItem": {"value": i}}
    data = {"bauwerke": SparqlResult([row("Q1", good), row("Q2", dead)], "")}
    checked = {**data, "ddb_objekte": SparqlResult([{"id": {"value": good}}], "")}
    links = {e.qid: dict(e.links) for e in build_timeline("Q4122", checked).entries}
    assert links["Q1"]["DDB"].endswith("/item/" + good) and "DDB-Suche" not in links["Q1"]
    assert "DDB" not in links["Q2"] and "DDB-Suche" in links["Q2"]
    # ohne Prüfung (noch nicht fertig oder gescheitert): nur die Suche
    assert all("DDB" not in dict(e.links) for e in build_timeline("Q4122", data).entries)


def test_archive_links_rules():
    from stadtgeschichte.wikidata import archive_links
    assert archive_links("Gotthold Ephraim Lessing", europeana="agent/base/59996", ddb_person="118572121") == (
        ("Europeana", "https://data.europeana.eu/agent/base/59996"),
        ("DDB", "https://www.deutsche-digitale-bibliothek.de/person/gnd/118572121"),
    )
    item = "YTGDNV3VMH7LST3YKKJ4RBZPRNAIF4NN"
    item_url = "https://www.deutsche-digitale-bibliothek.de/item/" + item
    # DDB-Objekt (P4948) ersetzt die Suche; eine Institution geht vor
    assert dict(archive_links("X", ddb_item=item)).get("DDB") == item_url
    assert "DDB-Suche" not in dict(archive_links("X", ddb_item=item))
    assert dict(archive_links("X", ddb_org="ABC", ddb_item=item))["DDB"].endswith("/organization/ABC")
    assert "DDB" not in dict(archive_links("X", ddb_item="../x"))
    assert archive_links("Q123") == ()  # ohne Label keine Suche
    assert archive_links("X", search=False) == ()
    # ungültige IDs werden nicht in URLs eingesetzt
    assert [n for n, _ in archive_links("X", europeana="javascript:alert(1)", ddb_org="../x")] == [
        "Europeana-Suche", "DDB-Suche"]


def test_vis_items_escape_html():
    res = {"bauwerke": SparqlResult([_row("Q1", "<script>alert(1)</script>", p571=("+1900-01-01T00:00:00Z", 9))], "x")}
    item = vis_items(build_timeline("Q9", res).entries)[0]
    assert "<script>" not in item["content"] and "<script>" not in item["title"]
    assert "&lt;script&gt;" in item["content"]


def test_persons_in_two_steps():
    """Auswahl der bekanntesten Personen, dann Details nur für diese (personen.rq mit VALUES)."""
    from stadtgeschichte.wikidata import ENTITY, fetch_category

    class Client:
        def __init__(self, chosen):
            self.chosen, self.queries = chosen, []

        def sparql(self, query, prefer=""):
            self.queries.append(query)
            if "LIMIT 100" in query:
                return SparqlResult([{"item": {"value": ENTITY + q}} for q in self.chosen], "fake")
            return SparqlResult([{"item": {"value": ENTITY + "Q7"}}], "fake")

    client = Client(["Q7", "Q8"])
    res = fetch_category("Q4122", "personen", client)
    assert len(client.queries) == 2 and len(res.rows) == 1
    assert "wdt:P19 wd:Q4122" in client.queries[0] and "GROUP BY ?item" in client.queries[0]
    details = client.queries[1]
    assert "VALUES ?item { wd:Q7 wd:Q8 }" in details and "wdt:P19 wd:Q4122" in details
    assert "{values}" not in details and "LIMIT" not in details
    nobody = Client([])
    assert fetch_category("Q4122", "personen", nobody).rows == [] and len(nobody.queries) == 1
