"""Bildquellen (Europeana, DDB, Commons) offline: Antworten wie beim Probeaufruf, ohne echte Keys."""

import json

import pytest

from stadtgeschichte.http import CachedClient, FileCache
from stadtgeschichte.sources import ImageQuery, Page, license_label, phrases, to_page, year_label
from stadtgeschichte.sources import commons, ddb, europeana
from stadtgeschichte.timeline import Entry
from stadtgeschichte.wikidata import SparqlResult, fetch_images
from stadtgeschichte.wikipedia import ImageInfo, fetch_image_infos
from test_http import Response, Session

KEY = "testkey123"  # erfundener Key: darf nirgends außer im Header auftauchen


def client(script, tmp_path):
    session = Session(script)
    http = CachedClient("Test/1 (test@example.org)", cache=FileCache(tmp_path / "c.sqlite"), session=session,
                        sleep=lambda s: None)
    http.register_secret(KEY)
    return http, session


@pytest.mark.parametrize("url, label", [
    ("http://creativecommons.org/publicdomain/mark/1.0/", "PD"),
    ("http://creativecommons.org/publicdomain/zero/1.0/", "CC0"),
    ("http://creativecommons.org/licenses/by/4.0/", "CC BY 4.0"),
    ("http://creativecommons.org/licenses/by-sa/3.0/de/", "CC BY-SA 3.0 DE"),
    ("http://creativecommons.org/licenses/by-nc-sa/4.0/", ""),  # nicht kommerziell: nicht frei
    ("http://creativecommons.org/licenses/by-nd/4.0/", ""),
    ("http://rightsstatements.org/vocab/InC/1.0/", ""),
    ("", ""),
])
def test_only_open_licenses_get_a_label(url, label):
    assert license_label(url) == label


def test_helpers():
    assert year_label(1826, 1875) == "1826–1875" and year_label(1759, 1759) == "1759" and year_label(None, None) == ""
    assert phrases(ImageQuery(("Trinitatiskirche", 'Wolfen"büttel'))) == '"Trinitatiskirche" AND "Wolfen büttel"'
    page = to_page({"total": 3, "next": "c2", "pictures": [
        {"source": "ddb", "id": "X", "title": "T", "thumb_url": "u", "page_url": "p", "license": "CC0",
         "segments": ["medien", "archive"]}], "counts": {"archive": 2, "museen": 3}})
    # Cache von vor 0.3.1: Medien und Archive gehören heute zu Museen
    assert page.pictures[0].segments == ("museen",) and page.next == "c2"
    assert page.counts == {"museen": 5}
    json.dumps({"total": 3, "pictures": []})  # gecachte Form ist JSON


# --------------------------------------------------------------------------------------
# Europeana
# --------------------------------------------------------------------------------------

EU_FACETS = {"totalResults": 1444, "facets": [{"name": "DATA_PROVIDER", "fields": [
    {"label": "Rijksmuseum", "count": 171}, {"label": "Deutsche Fotothek", "count": 22},
    {"label": "Leipzig University Library", "count": 55}]}]}
EU_ITEMS = {"totalResults": 2, "nextCursor": "AoE2", "items": [
    {"id": "/90402/RP_P_OB_48_521", "title": ["Portret van Lodewijk Ernst, hertog van Brunswijk-Wolfenbüttel"],
     "edmPreview": ["https://api.europeana.eu/thumbnail/v2/url.json?uri=x&type=IMAGE"],
     "rights": ["http://creativecommons.org/publicdomain/mark/1.0/"], "dataProvider": ["Rijksmuseum"],
     "provider": ["Rijksmuseum"], "year": ["1759"], "type": "IMAGE",
     "guid": f"https://www.europeana.eu/item/90402/RP_P_OB_48_521?utm_campaign={KEY}",
     "edmIsShownAt": ["http://hdl.handle.net/10934/RM0001.COLLECT.126221"],
     "dcCreator": ["http://d-nb.info/gnd/1", "Peter Schenk"]},
    {"id": "/1/ohne_lizenz", "title": ["Geschützt"], "edmPreview": ["https://x"], "type": "IMAGE",
     "rights": ["http://rightsstatements.org/vocab/InC/1.0/"], "guid": f"https://x?utm_campaign={KEY}"},
]}


def test_europeana_search_key_only_in_header_and_never_cached(tmp_path):
    http, session = client({europeana.API: [Response(data=EU_FACETS), Response(data=EU_ITEMS)]}, tmp_path)
    page = europeana.search(ImageQuery(("Wolfenbüttel",), (1700, 1799)), KEY, http, rows=12)
    assert page.total == 2 and page.next == "AoE2" and len(page.pictures) == 1
    p = page.pictures[0]
    assert (p.license, p.year, p.provider, p.creator, p.segments) == ("PD", "1759", "Rijksmuseum", "Peter Schenk",
                                                                      ("museen",))
    assert p.page_url == "https://hdl.handle.net/10934/RM0001.COLLECT.126221"
    assert p.portal_url == "https://www.europeana.eu/item/90402/RP_P_OB_48_521"
    assert page.counts == {"museen": 193, "bibliotheken": 55}  # Medien zählen zu Museen
    for _method, _url, kw in session.calls:
        assert kw["headers"] == {"X-Api-Key": KEY}
        assert KEY not in json.dumps(kw["params"])
        assert kw["params"]["reusability"] == "open"
        assert "YEAR:[1700 TO 1799]" in kw["params"]["qf"] and "TYPE:IMAGE" in kw["params"]["qf"]
    assert KEY not in repr(page)
    assert all(KEY not in json.dumps(e) for e in http.cache.export())
    # zweiter Aufruf: aus dem Datei-Cache
    again = europeana.search(ImageQuery(("Wolfenbüttel",), (1700, 1799)), KEY, http, rows=12)
    assert again == page and len(session.calls) == 2


def test_europeana_theme_filter():
    providers = ["Rijksmuseum", "Deutsche Fotothek", "Stadtverein"]
    assert europeana.theme_filter(frozenset(), providers) == ""
    assert europeana.theme_filter(frozenset({"museen"}), providers) == \
        'DATA_PROVIDER:("Rijksmuseum" OR "Deutsche Fotothek") OR TYPE:(3D OR SOUND OR VIDEO)'
    assert europeana.theme_filter(frozenset({"sonstiges"}), providers) == 'DATA_PROVIDER:("Stadtverein")'
    assert europeana.theme_filter(frozenset({"politik"}), providers) == "-"  # nichts passt


def test_europeana_politics_only_returns_empty_page_with_counts(tmp_path):
    http, session = client({europeana.API: [Response(data=EU_FACETS)]}, tmp_path)
    page = europeana.search(ImageQuery(("Wolfenbüttel",), themes=frozenset({"politik"})), KEY, http)
    assert page.pictures == () and page.counts and len(session.calls) == 1


# --------------------------------------------------------------------------------------
# DDB
# --------------------------------------------------------------------------------------

DDB_DOC = {
    "id": "JVWPY2ZN3WZALSU6U2DUKI2OAFUN6HBB", "label": ["Wolfenbüttel"], "sector_fct": "sec_02",
    "dataprovider_fct": ["Herzog August Bibliothek Wolfenbüttel"],
    "license": ["http://creativecommons.org/licenses/by-sa/3.0/de/"], "begin_time": [666569], "end_time": [684830],
    "caption_2": ["Urheber*in: Wehrt, August; Wehrt, August (Herstellung) / Rechtewahrnehmung: HAB"],
    "preview_store": '<preview> <title>Wolfenbüttel</title> <thumbnail href="87d2aaee-c198-401e-a8ab-7d41e9647707"/>'
                     ' </preview>',
}
DDB_RESPONSE = {"response": {"numFound": 30, "docs": [
    DDB_DOC,
    {**DDB_DOC, "id": "NC", "license": ["http://creativecommons.org/licenses/by-nc-sa/4.0/"]},
    {**DDB_DOC, "id": "OHNEBILD", "preview_store": "<preview/>"},
]}, "facet_counts": {"facet_fields": {"sector_fct": ["sec_02", 39202, "sec_06", 856, "sec_07", 7, "sec_05", 0]}}}


def test_ddb_days_match_probe():
    assert ddb.day(1826) == 666569 and ddb.day(1875, end=True) == 684830
    assert ddb.year_of(666569) == 1826 and ddb.year_of(684830) == 1875
    assert ddb.day(-500) == ddb.day(1)  # vor Christus: nicht darstellbar, ab Jahr 1


def test_ddb_search_parses_and_pages(tmp_path):
    http, session = client({ddb.API: [Response(data=DDB_RESPONSE), Response(data=DDB_RESPONSE)]}, tmp_path)
    page = ddb.search(ImageQuery(("Wolfenbüttel",), (1700, 1799), frozenset({"bibliotheken"})), http, rows=12)
    assert [p.id for p in page.pictures] == ["JVWPY2ZN3WZALSU6U2DUKI2OAFUN6HBB"]  # NC und ohne Vorschau fehlen
    p = page.pictures[0]
    assert p.thumb_url == ("https://iiif.deutsche-digitale-bibliothek.de/image/2/"
                           "87d2aaee-c198-401e-a8ab-7d41e9647707/full/!320,320/0/default.jpg")
    assert (p.license, p.year, p.creator, p.segments) == ("CC BY-SA 3.0 DE", "1826–1875", "Wehrt, August",
                                                         ("bibliotheken",))
    assert p.page_url == "https://www.deutsche-digitale-bibliothek.de/item/JVWPY2ZN3WZALSU6U2DUKI2OAFUN6HBB"
    assert page.counts == {"bibliotheken": 39202, "museen": 856, "sonstiges": 7}
    assert page.next == 12 and page.total == 30
    facets, items = (kw["params"] for _m, _u, kw in session.calls)
    assert facets["rows"] == 0 and "sector_fct:(sec_02)" not in facets["fq"]
    assert "sector_fct:(sec_02)" in items["fq"] and "type_fct:mediatype_002" in items["fq"]
    assert any(f.startswith("begin_time:[* TO 657") for f in items["fq"])
    assert any("by-nc" not in f and "publicdomain/zero" in f for f in items["fq"])
    assert "headers" not in session.calls[0][2] or not session.calls[0][2]["headers"]  # kein Key


def test_ddb_theme_filter():
    assert ddb.theme_filter(frozenset()) == ""
    assert ddb.theme_filter(frozenset({"museen"})) == "sector_fct:(sec_01 OR sec_05 OR sec_06)"
    assert ddb.theme_filter(frozenset({"religion"})) == "-"


# --------------------------------------------------------------------------------------
# Commons
# --------------------------------------------------------------------------------------


def entry(qid, label, segments=()):
    return Entry(id=qid, label=label, description="", kind="bauwerk", start="1700-01-01", end=None, precision=9,
                 date_label="seit 1700", wiki_url="", wikidata_url="", group="bauwerke", qid=qid, segments=segments)


def test_commons_pictures_once_per_file_and_only_with_license():
    info = ImageInfo("https://thumb/x.jpg", "https://commons.wikimedia.org/wiki/File:X.jpg", "CC BY-SA 4.0",
                     "https://creativecommons.org/licenses/by-sa/4.0", "User:A")
    entries = [entry("Q1", "Schloss", ("architektur",)), entry("Q2", "Kopie"), entry("Q3", "Ohne Lizenz")]
    pics = commons.pictures(entries, {"Q1": "X.jpg", "Q2": "X.jpg", "Q3": "Y.jpg"}, {"X.jpg": info})
    assert len(pics) == 1
    p = pics[0]
    assert (p.source, p.title, p.year, p.license, p.creator, p.segments) == (
        "commons", "Schloss", "seit 1700", "CC BY-SA 4.0", "User:A", ("architektur",))


def test_fetch_image_infos_maps_normalized_titles(tmp_path):
    api = "https://commons.wikimedia.org/w/api.php"
    data = {"query": {"normalized": [{"from": "File:A_b.jpg", "to": "File:A b.jpg"}], "pages": [
        {"title": "File:A b.jpg", "imageinfo": [{"thumburl": "https://t/a.jpg", "descriptionurl": "https://c/A",
                                                 "extmetadata": {"LicenseShortName": {"value": "CC0"}}}]},
        {"title": "File:C.jpg", "imageinfo": [{"thumburl": "https://t/c.jpg", "descriptionurl": "https://c/C",
                                               "extmetadata": {}}]},
    ]}}
    http, session = client({api: [Response(data=data)]}, tmp_path)
    infos = fetch_image_infos(["A_b.jpg", "C.jpg", "A_b.jpg"], http)
    assert list(infos) == ["A_b.jpg"] and infos["A_b.jpg"].license == "CC0"
    assert session.calls[0][2]["params"]["titles"] == "File:A_b.jpg|File:C.jpg"


def test_fetch_images_from_p18():
    class FakeClient:
        def __init__(self):
            self.calls = []

        def sparql(self, query, prefer=""):
            self.calls.append(query)
            uri = "http://www.wikidata.org/entity/"
            return SparqlResult([
                {"item": {"value": uri + "Q1"},
                 "image": {"value": "http://commons.wikimedia.org/wiki/Special:FilePath/Schloss%20W.jpg"}},
                {"item": {"value": uri + "Q1"}, "image": {"value": "http://commons.wikimedia.org/wiki/Special:"
                                                                    "FilePath/Zweites.jpg"}},
            ], "fake")

    fake = FakeClient()
    assert fetch_images(["Q1", "Q2", "kaputt"], fake) == {"Q1": "Schloss W.jpg"}
    assert "VALUES ?item { wd:Q1 wd:Q2 }" in fake.calls[0] and "wdt:P18" in fake.calls[0]
    assert fetch_images([], fake) == {} and len(fake.calls) == 1


def test_page_default():
    assert Page().pictures == () and Page().next is None


def test_ddb_existing_items_in_batches_and_cached(tmp_path):
    ids = [f"{i:032d}" for i in range(ddb.ID_BATCH + 1)]
    http, session = client({ddb.API: [Response(200, {"response": {"docs": [{"id": ids[0]}]}}),
                                      Response(200, {"response": {"docs": []}})]}, tmp_path)
    assert ddb.existing_items([*ids, "../x"], http) == {ids[0]}
    assert ddb.existing_items(ids, http) == {ids[0]}  # aus dem Cache: keine weitere Anfrage
    assert len(session.calls) == 2
