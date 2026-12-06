"""Landessprache als Rückfall: Folgeabfrage "lokal" für Städte in Frankreich, Italien, Dänemark."""

from stadtgeschichte.wikidata import (
    ENTITY,
    SparqlResult,
    apply_local,
    build_timeline,
    fetch_local,
    load_query,
    local_candidates,
    local_language,
)


def uri(q):
    return {"type": "uri", "value": ENTITY + q}


def lit(v):
    return {"type": "literal", "value": v}


STAMMDATEN = SparqlResult([
    {"field": lit("self"), "value": uri("Q130994"), "valueLabel": lit("Colmar")},
    {"field": lit("P17"), "value": uri("Q142"), "valueLabel": lit("Frankreich")},
], "test")

BAUWERKE = SparqlResult([
    # nur französisch beschriftet: Grundabfrage liefert kein Label
    {"item": uri("Q100"), "p571": lit("1859-01-01T00:00:00Z"), "p571p": lit("9")},
    # deutsches Label, aber kein Artikel de/en/tr
    {"item": uri("Q101"), "itemLabel": lit("Dominikanerkloster"), "p571": lit("1260-01-01T00:00:00Z"),
     "p571p": lit("9")},
    # vollständig: kein Kandidat
    {"item": uri("Q102"), "itemLabel": lit("Martinsmünster"), "dewiki": lit("https://de.wikipedia.org/wiki/M"),
     "p571": lit("1235-01-01T00:00:00Z"), "p571p": lit("9")},
], "test")

LOKAL = SparqlResult([
    {"item": uri("Q100"), "label": lit("Ancien hôpital"), "description": lit("bâtiment"),
     "wiki": lit("https://fr.wikipedia.org/wiki/Ancien_h%C3%B4pital")},
    {"item": uri("Q101"), "label": lit("Couvent des Dominicains"),
     "wiki": lit("https://fr.wikipedia.org/wiki/Couvent")},
], "test")


def test_language_from_country():
    assert local_language(STAMMDATEN) == "fr"
    de = SparqlResult([{"field": lit("P17"), "value": uri("Q183")}], "test")
    assert local_language(de) == "" and local_language(None) == ""


def test_candidates_lack_label_or_article():
    assert local_candidates({"bauwerke": BAUWERKE}) == ["Q100", "Q101"]


def test_apply_fills_only_gaps_and_keeps_cached_rows():
    before = [dict(r) for r in BAUWERKE.rows]
    rows = apply_local({"bauwerke": BAUWERKE.rows}, LOKAL.rows)["bauwerke"]
    assert rows[0]["itemLabel"]["value"] == "Ancien hôpital" and rows[0]["frwiki"]["value"].startswith("https://fr.")
    assert rows[1]["itemLabel"]["value"] == "Dominikanerkloster"  # deutsches Label bleibt
    assert "frwiki" in rows[1] and "frwiki" not in rows[2]
    assert BAUWERKE.rows == before  # Cache-Inhalt unverändert


def test_timeline_links_local_wikipedia():
    tl = build_timeline("Q130994", {"stammdaten": STAMMDATEN, "bauwerke": BAUWERKE, "lokal": LOKAL})
    by_qid = {e.qid: e for e in tl.entries}
    assert by_qid["Q100"].label == "Ancien hôpital"
    assert by_qid["Q100"].wiki_url.startswith("https://fr.wikipedia.org/")
    assert by_qid["Q101"].label == "Dominikanerkloster" and by_qid["Q101"].has_wikipedia
    assert by_qid["Q102"].wiki_url == "https://de.wikipedia.org/wiki/M"


def test_query_and_language_check():
    q = load_query("lokal", values="wd:Q100", lang="it")
    assert 'FILTER(LANG(?label) = "it")' in q and "<https://it.wikipedia.org/>" in q

    class Client:
        def __init__(self):
            self.queries = []

        def sparql(self, query, **kw):
            self.queries.append(query)
            return SparqlResult([], "test")

    c = Client()
    fetch_local([f"Q{i}" for i in range(1, 900)], "fr", c)
    assert len(c.queries) == 3  # Häppchen zu 400
    import pytest
    with pytest.raises(ValueError):
        fetch_local(["Q1"], "de\" } DROP", c)
