"""Wikipedia-Zusammenfassungen und Bildangaben (offline, Antworten wie beim Probeaufruf)."""

from stadtgeschichte.http import CachedClient, FileCache
from stadtgeschichte.wikipedia import (
    article_parts,
    fetch_image_info,
    fetch_summary,
    file_name,
    plain_text,
    wiki_api,
)
from test_http import Response, Session

SUMMARY_URL = "https://de.wikipedia.org/api/rest_v1/page/summary/Schloss_Wolfenb%C3%BCttel"
SUMMARY = {
    "type": "standard", "title": "Schloss Wolfenbüttel",
    "extract": "Schloss Wolfenbüttel in Wolfenbüttel ist das zweitgrößte erhaltene Schloss in Niedersachsen.",
    "originalimage": {"source": "https://upload.wikimedia.org/wikipedia/commons/1/18/"
                                "Wolfenbuettel_Schloss_%282006%29.jpg?utm_source=de.wikipedia.org"},
}
IMAGEINFO = {"query": {"pages": [{"title": "Datei:Wolfenbuettel Schloss (2006).jpg", "missing": True, "known": True,
    "imageinfo": [{
        "thumburl": "https://thumb.wikimedia.org/wikipedia/commons/thumb/1/18/x.jpg/500px-x.jpg",
        "descriptionurl": "https://commons.wikimedia.org/wiki/File:Wolfenbuettel_Schloss_(2006).jpg",
        "extmetadata": {
            "Artist": {"value": '<a href="//commons.wikimedia.org/wiki/User:Brunswyk">User:Brunswyk</a>'},
            "LicenseShortName": {"value": "CC BY-SA 3.0"},
            "LicenseUrl": {"value": "http://creativecommons.org/licenses/by-sa/3.0/"},
        }}]}]}}


def client(script, tmp_path):
    session = Session(script)
    return CachedClient("Test/1 (test@example.org)", cache=FileCache(tmp_path / "c.sqlite"), session=session,
                        sleep=lambda s: None), session


def test_article_parts_and_file_names():
    assert article_parts("https://de.wikipedia.org/wiki/Schloss_Wolfenb%C3%BCttel#Geschichte") == (
        "de", "Schloss Wolfenbüttel")
    assert article_parts("https://www.wikidata.org/wiki/Q1") is None
    assert file_name("https://upload.wikimedia.org/wikipedia/commons/1/18/A_%282006%29.jpg?utm_source=x") == "A_(2006).jpg"
    assert file_name("https://thumb.wikimedia.org/wikipedia/commons/thumb/1/18/A.jpg/330px-A.jpg") == "A.jpg"
    assert plain_text('<a href="x">User:&amp;B</a>\n  foto') == "User:&B foto"
    assert plain_text("x" * 300, 10) == "x" * 9 + "…"


def test_summary_is_cached(tmp_path):
    http, session = client({SUMMARY_URL: [Response(data=SUMMARY)]}, tmp_path)
    url = "https://de.wikipedia.org/wiki/Schloss_Wolfenb%C3%BCttel"
    s = fetch_summary(url, http)
    assert s.lang == "de" and "zweitgrößte" in s.extract and s.image_file == "Wolfenbuettel_Schloss_(2006).jpg"
    assert fetch_summary(url, http) == s and len(session.calls) == 1


def test_no_summary_for_disambiguation_or_errors(tmp_path):
    http, _ = client({SUMMARY_URL: [Response(data={**SUMMARY, "type": "disambiguation"}), Response(404, text="x")]},
                     tmp_path)
    url = "https://de.wikipedia.org/wiki/Schloss_Wolfenb%C3%BCttel"
    assert fetch_summary(url, http) is None
    assert fetch_summary("https://www.wikidata.org/wiki/Q1", http) is None


def test_image_info_with_license(tmp_path):
    api = wiki_api("de")
    http, session = client({api: [Response(data=IMAGEINFO)]}, tmp_path)
    info = fetch_image_info("Wolfenbuettel Schloss (2006).jpg", http, api)
    assert info.license == "CC BY-SA 3.0" and info.license_url.startswith("https://creativecommons.org/")
    assert info.artist == "User:Brunswyk" and info.page_url.startswith("https://commons.wikimedia.org/wiki/File:")
    assert session.calls[0][2]["params"]["titles"] == "File:Wolfenbuettel Schloss (2006).jpg"


def test_image_without_license_is_not_shown(tmp_path):
    no_license = {"query": {"pages": [{"imageinfo": [{"thumburl": "t", "descriptionurl": "d", "extmetadata": {}}]}]}}
    missing = {"query": {"pages": [{"title": "Datei:X.jpg", "missing": True}]}}
    http, _ = client({wiki_api("de"): [Response(data=no_license), Response(data=missing)]}, tmp_path)
    assert fetch_image_info("A.jpg", http, wiki_api("de")) is None
    assert fetch_image_info("X.jpg", http, wiki_api("de")) is None
    assert fetch_image_info("", http) is None
