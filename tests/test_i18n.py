"""Sprachauswahl: Vollständigkeit der Übersetzungen, Datumsangaben, Daten aus Wikidata."""

import ast
import string
from pathlib import Path

import pytest

from stadtgeschichte.i18n import LANGUAGES, TEXTS, capitalize, format_int, tr, use_lang
from stadtgeschichte.timeline import (
    GROUPS,
    LANE_LABELS,
    PRECISION_WORDS,
    VERTICAL_LANE_LABELS,
    to_interval,
    vis_items,
)
from stadtgeschichte.wikidata import (
    _PERSON_RELATIONS,
    _ZUGEHOERIGKEIT_PREFIX,
    CATEGORIES,
    COUNTRIES,
    build_timeline,
    countries_phrase,
    load_query,
    wiki_url,
)

from test_parse import results

ROOT = Path(__file__).parent.parent
# Nur in Übersetzungen verwendete Platzhalter, die der Aufrufer zusätzlich übergibt
EXTRA_FIELDS = {"suffix", "ordinal"}
# Wörter, die in allen Sprachen gleich bleiben
SAME_IN_ALL = {"Wikipedia"}


def _literals(node: ast.expr):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    elif isinstance(node, ast.IfExp):
        yield from _literals(node.body)
        yield from _literals(node.orelse)


def used_texts() -> set[str]:
    found = set()
    for path in [ROOT / "app.py", *(ROOT / "stadtgeschichte").glob("*.py")]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "tr" and node.args:
                found.update(_literals(node.args[0]))
    return found


def test_every_text_is_translated():
    tables = [GROUPS, LANE_LABELS, VERTICAL_LANE_LABELS, PRECISION_WORDS, CATEGORIES, COUNTRIES, _PERSON_RELATIONS, _ZUGEHOERIGKEIT_PREFIX]
    needed = used_texts() | {v for table in tables for v in table.values() if v}
    assert sorted(needed - set(TEXTS) - SAME_IN_ALL) == []


def _fields(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


@pytest.mark.parametrize("german", sorted(TEXTS))
def test_placeholders_match(german):
    for translated in TEXTS[german]:
        assert translated
        assert _fields(translated) <= _fields(german) | EXTRA_FIELDS
        # nichts Wesentliches vergessen (die deutsche Ordnungszahl {n} heißt englisch {ordinal})
        assert _fields(german) - {"n"} <= _fields(translated)


@pytest.mark.parametrize("time, precision, en, tr_", [
    ("+1754-03-03T00:00:00Z", 11, "3 March 1754", "3 Mart 1754"),
    ("+1754-00-00T00:00:00Z", 8, "1750s", "1750'li yıllar"),
    ("+1790-00-00T00:00:00Z", 8, "1790s", "1790'lı yıllar"),
    ("+1800-00-00T00:00:00Z", 8, "1800s", "1800'lü yıllar"),
    ("+1750-00-00T00:00:00Z", 7, "18th century", "18. yüzyıl"),
    ("+1050-00-00T00:00:00Z", 7, "11th century", "11. yüzyıl"),
    ("-0011-00-00T00:00:00Z", 9, "12 BC", "MÖ 12"),
    ("-3500-00-00T00:00:00Z", 6, "4th millennium BC", "MÖ 4. binyıl"),
])
def test_dates(time, precision, en, tr_):
    with use_lang("en"):
        assert to_interval(time, precision)[2] == en
    with use_lang("tr"):
        assert to_interval(time, precision)[2] == tr_


def test_helpers_and_default_language():
    assert tr("Zeitstrahl") == "Zeitstrahl"
    assert format_int(52000) == "52.000"
    with use_lang("en"):
        assert format_int(52000) == "52,000"
        assert countries_phrase() == "Germany, Austria, Denmark, France, Italy or Turkey"
        assert wiki_url("de", "en", "Q1", "tr") == "en"
    with use_lang("tr"):
        assert countries_phrase(["Q183", "Q40", "Q43"], conj="und") == "Almanya, Avusturya ve Türkiye"
        assert countries_phrase(["Q142", "Q38", "Q35"]) == "Fransa, İtalya veya Danimarka"
        assert wiki_url("de", "en", "Q1", "tr") == "tr"
        assert wiki_url("de", "", "Q1", "") == "de"
        assert capitalize("ikamet yeri") == "İkamet yeri"
    with use_lang("xx"):  # unbekannt -> Deutsch
        assert tr("Zeitstrahl") == "Zeitstrahl"


@pytest.mark.parametrize("lang, labels, types", [
    ("de", "?l_de, ?l_mul, ?l_en, ?l_tr, ?l_fr, ?l_it, ?l_da", "?tl_de, ?tl_en, ?tl_tr, ?tl_fr, ?tl_it, ?tl_da"),
    ("en", "?l_en, ?l_mul, ?l_de, ?l_tr, ?l_fr, ?l_it, ?l_da", "?tl_en, ?tl_de, ?tl_tr, ?tl_fr, ?tl_it, ?tl_da"),
    ("tr", "?l_tr, ?l_mul, ?l_en, ?l_de, ?l_fr, ?l_it, ?l_da", "?tl_tr, ?tl_en, ?tl_de, ?tl_fr, ?tl_it, ?tl_da"),
])
def test_query_label_order(lang, labels, types):
    with use_lang(lang):
        query = load_query("bauwerke", qid="Q4122")
        search = load_query("suche", values="wd:Q4122", countries="wd:Q183")
    assert f"COALESCE({labels}) AS ?itemLabel" in query
    assert f"COALESCE({types}) AS ?typeLabel" in query
    assert search.count('""') >= 2 and '"") AS ?adminLabel' in search  # Leerwert bleibt am Ende


@pytest.mark.parametrize("lang", [code for code in LANGUAGES if code != "de"])
def test_timeline_in_other_language(lang):
    with use_lang(lang):
        tl = build_timeline("Q4122", results("wolfenbuettel"))
        texts = " ".join(f"{e.date_label} {e.group_title}" for e in tl.entries)
        vis_items(tl.entries, compact_buildings=True)
    for german in ("seit ", "Bauwerke", "März", "Jahrhundert", "Lebensdaten", "Zugehörigkeit"):
        assert german not in texts
    assert tl.city.history_url.startswith("https://")
