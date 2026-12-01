"""Stadtgeschichte – Streamlit-App: Geschichte einer Stadt in Deutschland, Österreich oder der Türkei
als Zeitstrahl mit Fakten aus Wikidata.

Start: ``streamlit run app.py``
"""

from __future__ import annotations

import dataclasses
import html
import json
import logging

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

from stadtgeschichte import __version__
from stadtgeschichte.felder import FIELD_GROUPS, FIELDS, NO_FIELD_COLOR, NO_FIELD_TITLE
from stadtgeschichte.i18n import (
    DEFAULT_LANGUAGE,
    LANGUAGE_ORDER,
    LANGUAGES,
    format_int,
    set_lang,
    tr,
    use_lang,
)
from stadtgeschichte.timeline import (
    GROUPS,
    Entry,
    Timeline,
    iso,
    iso_to_ms,
    precision_word,
    vis_groups,
    POPULATION_AXIS_MARGIN,
    POPULATION_ITEM_ID,
    POPULATION_ITEM_MARGIN,
    cubic_interpolate,
    vis_items,
    vis_population_item,
    year_label,
)
from stadtgeschichte.wikidata import (
    CATEGORIES,
    QID_RE,
    City,
    Config,
    SparqlResult,
    WikidataClient,
    WikidataError,
    build_timeline,
    countries_phrase,
    district_qids,
    endpoint_name,
    fetch_athletes,
    fetch_category,
    fetch_district_buildings,
    fetch_districts,
    fetch_fields,
    field_candidates,
    fetch_series,
    person_candidates,
    OPTIONAL_CATEGORIES,
    fetch_predecessors,
    needs_district_search,
    predecessor_qids,
    PREDECESSOR_CATEGORIES,
    search_cities,
    series_candidates,
)

# Sprache: beim ersten Aufruf aus ?lang=…, danach aus der Auswahl oben auf der Seite.
if "lang" not in st.session_state:
    requested = st.query_params.get("lang", "").lower()
    st.session_state["lang"] = requested if requested in LANGUAGES else DEFAULT_LANGUAGE
LANG: str = st.session_state["lang"]
set_lang(LANG)

st.set_page_config(page_title=tr("Stadtgeschichte"), page_icon=":material/history_edu:", layout="wide")

# Anfragen an Wikidata (Endpunkt, Status, Dauer) in der Konsole protokollieren
_log = logging.getLogger("stadtgeschichte")
if not _log.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
    _log.addHandler(_handler)
    _log.setLevel(logging.INFO)

CACHE_TTL = 24 * 3600
EXAMPLES = {"Wolfenbüttel": "Q4122", "Steyr": "Q260320", "Mainz": "Q1720", "Izmir": "Q35997"}


# --------------------------------------------------------------------------------------
# Zeitstrahl-Komponente
# --------------------------------------------------------------------------------------


def _vis_component():
    """Die Komponente aus ``streamlit-vis-timeline``, ohne deren Python-Wrapper.

    ``st_timeline()`` importiert ``pkg_resources`` (in aktuellen setuptools entfernt, in
    einem frischen venv nicht vorhanden) und schreibt bei jedem Aufruf CSS in das
    installierte Paket. Die deklarierte Komponente selbst funktioniert; das Frontend
    meldet die ID des angeklickten Eintrags zurück.
    """
    from streamlit_timeline import _component_func

    return _component_func


def vis_timeline(items: list[dict], groups: list[dict], options: dict, key: str) -> str | None:
    value = _vis_component()(
        items=json.dumps(items), groups=json.dumps(groups), options=json.dumps(options),
        key=key, default=None,
    )
    return value if isinstance(value, str) else None


# vis-timeline wertet das Mausrad nur im Eintragsbereich aus. Dieses Skript (in einem
# unsichtbaren iframe derselben Herkunft) leitet Rad-Ereignisse über der Zeitachse dorthin
# weiter, damit man auch direkt auf der Achse zoomen kann.
_AXIS_WHEEL_JS = """
<script>
(function () {
  const doc = window.parent.document;
  function hook() {
    for (const f of doc.querySelectorAll('iframe[title="streamlit_timeline.st_timeline"]')) {
      let d; try { d = f.contentDocument; } catch (e) { continue; }
      if (!d) continue;
      for (const panel of d.querySelectorAll('.vis-panel.vis-top, .vis-panel.vis-bottom')) {
        if (panel.dataset.wheelZoom) continue;
        panel.dataset.wheelZoom = '1';
        panel.addEventListener('wheel', function (e) {
          const center = d.querySelector('.vis-panel.vis-center');
          if (!center) return;
          e.preventDefault();
          // wheelDeltaX/Y (veraltet, Chrome) mitgeben: vis liest zuerst wheelDelta, und
          // Chrome berechnet es für künstliche Ereignisse sonst mit falschem Vorzeichen.
          center.dispatchEvent(new WheelEvent('wheel', {
            deltaX: e.deltaX, deltaY: e.deltaY, deltaMode: e.deltaMode,
            wheelDeltaX: e.wheelDeltaX, wheelDeltaY: e.wheelDeltaY,
            clientX: e.clientX, clientY: center.getBoundingClientRect().top + 5,
            ctrlKey: e.ctrlKey, shiftKey: e.shiftKey, altKey: e.altKey, metaKey: e.metaKey,
            bubbles: true, cancelable: true,
          }));
        }, {passive: false});
      }
    }
  }
  hook();
  setInterval(hook, 1000);
})();
</script>
"""


def enable_axis_wheel_zoom() -> None:
    components.html(_AXIS_WHEEL_JS, height=0)


# --------------------------------------------------------------------------------------
# Daten (gecacht)
# --------------------------------------------------------------------------------------


def _secrets() -> dict:
    try:
        return dict(st.secrets.get("wikidata", {}))
    except Exception:  # keine secrets.toml vorhanden
        return {}


@st.cache_resource
def get_client() -> WikidataClient:
    return WikidataClient(Config.from_mapping(_secrets()))


# ``lang`` gehört zum Cache-Schlüssel: Namen und Beschreibungen hängen von der Sprache ab.
@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_search(text: str, lang: str) -> list[City]:
    with use_lang(lang):
        return search_cities(text, get_client())


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_category(qid: str, name: str, lang: str) -> SparqlResult:
    with use_lang(lang):
        return fetch_category(qid, name, get_client())


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_series(qids: tuple[str, ...], lang: str) -> SparqlResult:
    with use_lang(lang):
        return fetch_series(list(qids), get_client())


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_athletes(qids: tuple[str, ...], lang: str) -> SparqlResult:
    with use_lang(lang):
        return fetch_athletes(list(qids), get_client())


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_districts(qid: str, lang: str) -> SparqlResult:
    with use_lang(lang):
        return fetch_districts(qid, get_client())


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_district_buildings(qids: tuple[str, ...], lang: str) -> SparqlResult:
    with use_lang(lang):
        return fetch_district_buildings(list(qids), get_client())


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_fields(qids: tuple[str, ...], lang: str) -> SparqlResult:
    with use_lang(lang):
        return fetch_fields(list(qids), get_client())


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_predecessors(qid: str, lang: str) -> SparqlResult:
    with use_lang(lang):
        return fetch_predecessors(qid, get_client())


def load_timeline(qid: str, optional: tuple[str, ...] = ()) -> Timeline:
    """Lädt jede Kategorie einzeln (einzeln gecacht); Fehler bleiben pro Kategorie.

    Kategorien aus ``OPTIONAL_CATEGORIES`` (Bürgermeister, Sport) nur, wenn in ``optional``.
    """
    results: dict[str, SparqlResult] = {}
    errors: dict[str, str] = {}
    bar = st.progress(0.0, text=tr("Lade Daten aus Wikidata …"))
    for i, (name, title) in enumerate(CATEGORIES.items()):
        if name in OPTIONAL_CATEGORIES and name not in optional:
            continue
        bar.progress(i / len(CATEGORIES), text=tr("Lade {title} …", title=tr(title)))
        try:
            results[name] = cached_category(qid, name, LANG)
        except WikidataError as e:
            errors[name] = str(e)
    if "sport" in results:
        bar.progress(1.0, text=tr("Lade Serien wiederkehrender Sportereignisse …"))
        try:
            results["serien"] = cached_series(tuple(series_candidates(results["sport"].rows)), LANG)
        except WikidataError:
            pass  # Serien werden trotzdem zusammengefasst, nur ohne Serienartikel
    if needs_district_search(results.get("bauwerke")):  # nur bei wenigen Bauwerken an der Stadt
        bar.progress(1.0, text=tr("Lade Bauwerke der Stadtbezirke …"))
        try:
            results["bezirke"] = cached_districts(qid, LANG)
            results["bauwerke_bezirke"] = cached_district_buildings(
                tuple(district_qids(results["bezirke"].rows)), LANG)
        except WikidataError as e:
            errors["bauwerke_bezirke"] = str(e)
    bar.progress(1.0, text=tr("Suche Vorgängersiedlungen …"))
    try:
        results["vorgaenger"] = cached_predecessors(qid, LANG)
    except WikidataError as e:
        errors["vorgaenger"] = str(e)
    else:
        for pre in predecessor_qids(results["vorgaenger"].rows):
            for name in PREDECESSOR_CATEGORIES:
                bar.progress(1.0, text=tr("Lade {title} der Vorgängersiedlung {qid} …",
                                          title=tr(CATEGORIES[name]), qid=pre))
                try:
                    results[f"{name}@{pre}"] = cached_category(pre, name, LANG)
                except WikidataError as e:
                    errors[f"{name}@{pre}"] = str(e)
    bar.progress(1.0, text=tr("Suche Sportler unter den Personen …"))
    try:
        results["sportler"] = cached_athletes(tuple(person_candidates(results)), LANG)
    except WikidataError as e:
        errors["sportler"] = str(e)
    bar.progress(1.0, text=tr("Lade Fachgebiete …"))
    try:
        results["felder"] = cached_fields(tuple(field_candidates(results)), LANG)
    except WikidataError as e:
        errors["felder"] = str(e)
    bar.empty()
    return build_timeline(qid, results, errors)


# --------------------------------------------------------------------------------------
# Hilfen
# --------------------------------------------------------------------------------------


def md_link(text: str, url: str) -> str:
    return f"[{text.replace('[', '(').replace(']', ')')}](<{url}>)"


def wiki_name(url: str) -> str:
    if url.startswith("https://de.wikipedia.org/"):
        return tr("Wikipedia (deutsch)")
    if url.startswith("https://en.wikipedia.org/"):
        return tr("Wikipedia (englisch)")
    if url.startswith("https://tr.wikipedia.org/"):
        return tr("Wikipedia (türkisch)")
    return "Wikidata"


ARCHIVE_NAMES = {
    "Europeana": "Europeana",
    "DDB": "Deutsche Digitale Bibliothek",
    "Europeana-Suche": "Suche in Europeana",
    "DDB-Suche": "Suche in der DDB",
}


def archive_md(links) -> str:
    """Europeana/DDB-Links als Markdown; direkte Einträge vor Suchen."""
    ordered = sorted(links, key=lambda nl: nl[0].endswith("-Suche"))
    return " · ".join(md_link(tr(ARCHIVE_NAMES.get(n, n)), u) for n, u in ordered)


def set_qid(qid: str) -> None:
    st.query_params["qid"] = qid


def language_changed() -> None:
    st.query_params["lang"] = st.session_state["lang"]
    # Die Trefferliste hängt von der Sprache ab: Bliebe der Suchtext stehen, könnte ihr
    # erster Treffer die gerade angezeigte Stadt ersetzen.
    if st.query_params.get("qid"):
        st.session_state["suchtext"] = ""


def is_phone() -> bool:
    """Handy laut User-Agent ("Mobi" steht bei Android-Handys und iPhones, nicht bei Tablets)."""
    try:
        return "Mobi" in (st.context.headers.get("User-Agent") or "")
    except Exception:  # z. B. ohne Browser-Sitzung (Tests)
        return False


# Schmale Bildschirme: weniger Rand und kleinere Überschriften, damit der Zeitstrahl Platz hat.
_SMALL_SCREEN_CSS = """
<style>
@media (max-width: 640px) {
  [data-testid="stMainBlockContainer"] { padding: 3.5rem 0.75rem 3rem; }
  [data-testid="stMainBlockContainer"] h1 { font-size: 1.9rem; }
  [data-testid="stMainBlockContainer"] h2 { font-size: 1.5rem; }
  [data-testid="stMainBlockContainer"] h3 { font-size: 1.25rem; }
}
</style>
"""


# --------------------------------------------------------------------------------------
# Seite
# --------------------------------------------------------------------------------------

st.html(_SMALL_SCREEN_CSS)
# Handy-Ansicht: beim ersten Aufruf aus dem User-Agent, danach per Schalter in "Anzeige".
if "handy" not in st.session_state:
    st.session_state["handy"] = is_phone()
PHONE: bool = st.session_state["handy"]

st.radio("Sprache / Language / Dil", list(LANGUAGES), format_func=LANGUAGES.get, key="lang",
         horizontal=True, label_visibility="collapsed", on_change=language_changed)
st.title(tr("Stadtgeschichte"))
COUNTRY_TEXT = countries_phrase(get_client().config.countries)
COUNTRY_LIST = countries_phrase(get_client().config.countries, "und")
st.caption(tr("Die Geschichte von Städten in {countries} als Zeitstrahl – mit Fakten aus Wikidata.",
              countries=COUNTRY_LIST))

param = st.query_params.get("qid", "")
qid = param.upper() if QID_RE.match(param) else ""
if param and not qid:
    st.error(tr("„{value}“ ist keine gültige Wikidata-ID (erwartet z. B. Q4122).", value=param))

# --- Suche ----------------------------------------------------------------------------

text = st.text_input(
    tr("Stadt suchen"),
    placeholder=tr("Name einer Stadt in {countries}, z. B. Wolfenbüttel oder Izmir – oder eine QID wie Q4122",
                   countries=COUNTRY_TEXT),
    key="suchtext",
).strip()
if text:
    try:
        cities = cached_search(text, LANG)
    except WikidataError as e:
        st.warning(tr("Die Suche ist gerade nicht möglich: {error}", error=e))
        cities = None
    if cities == []:
        if QID_RE.match(text):
            st.error(tr("{qid} ist laut Wikidata keine Stadt oder Siedlung in {countries}.",
                        qid=text.upper(), countries=COUNTRY_TEXT))
        else:
            st.info(tr("Keine Stadt oder Siedlung in {countries} zu „{text}“ gefunden.",
                       countries=COUNTRY_TEXT, text=text))
    elif cities:
        index = next((i for i, c in enumerate(cities) if c.qid == qid), 0)
        choice = st.selectbox(
            tr("{count} Treffer in {countries}", count=len(cities), countries=COUNTRY_LIST),
            cities, index=index, format_func=lambda c: c.display, key=f"treffer:{text}",
        )
        if choice and choice.qid != qid:
            set_qid(choice.qid)
            st.rerun()

if not qid:
    st.write(tr("Beispiele:"))
    if PHONE:  # nebeneinander mit Umbruch statt vier Zeilen untereinander
        with st.container(horizontal=True):
            for name, q in EXAMPLES.items():
                st.button(name, on_click=set_qid, args=(q,))
    else:
        cols = st.columns(len(EXAMPLES) + 3)
        for col, (name, q) in zip(cols, EXAMPLES.items()):
            col.button(name, on_click=set_qid, args=(q,), width="stretch")
    st.stop()

# --- Stadt prüfen (auch bei direkt aufgerufener URL ?qid=…) -----------------------------

try:
    check = cached_search(qid, LANG)
except WikidataError as e:
    st.warning(tr("Konnte nicht prüfen, ob {qid} in {countries} liegt: {error}",
                  qid=qid, countries=COUNTRY_TEXT, error=e))
    check = None
if check == []:
    st.error(tr(
        "{qid} ist laut Wikidata keine Stadt oder Siedlung in {countries} "
        "(geprüft: Staat P17 mit bestem Rang und ohne Enddatum, Klasse P31/P279* = menschliche Siedlung).",
        qid=qid, countries=COUNTRY_TEXT,
    ))
    st.stop()

# Optionale Kategorien nur laden, wenn ihr Schalter in der Sidebar an ist (Standard: aus).
LOAD_KEYS = {name: f"lade:{name}" for name in OPTIONAL_CATEGORIES}
tl = load_timeline(qid, tuple(n for n, key in LOAD_KEYS.items() if st.session_state.get(key, False)))
city = tl.city

def error_title(key: str) -> str:
    """Kategorie-Name für Warnungen, auch für Abfragen zu Vorgängersiedlungen ("bauwerke@Q16869")."""
    if "@" in key:
        name, pre = key.split("@", 1)
        label = next((lbl for q, lbl, *_ in city.predecessors if q == pre), pre)
        return tr("{title} der Vorgängersiedlung {name}", title=tr(CATEGORIES.get(name, name)), name=label)
    return tr({"vorgaenger": "Vorgängersiedlungen", "sportler": "Sportler-Erkennung",
               "bauwerke_bezirke": "Bauwerke der Stadtbezirke", "felder": "Fachgebiete"}.get(key, CATEGORIES.get(key, key)))


for name, msg in tl.errors.items():
    st.warning(tr("**{title}** konnte nicht geladen werden. {error}", title=error_title(name), error=msg),
               icon=":material/warning:")

# --- Kopf -----------------------------------------------------------------------------

if PHONE:  # Bild zugeklappt, sonst schiebt es den Zeitstrahl eine Bildschirmhöhe nach unten
    head = st.container()
    pic = st.expander(tr("Bild"), icon=":material/image:") if city.image_url else st.container()
else:
    head, pic = st.columns([3, 2], gap="large")
with head:
    st.header(city.label)
    if city.description:
        st.write(city.description)
    where = ", ".join([*city.admin_labels, city.country_label] if city.country_label else city.admin_labels)
    if where:
        st.caption(where)
    links = []
    if city.wiki_url:
        links.append(md_link(wiki_name(city.wiki_url), city.wiki_url))
    links.append(md_link("Wikidata", city.wikidata_url))
    if city.commons_category:
        links.append(md_link(tr("Commons-Kategorie"),
                             "https://commons.wikimedia.org/wiki/Category:" + city.commons_category.replace(" ", "_")))
    if city.coord:
        lat, lon = city.coord
        links.append(md_link(tr("Karte"), f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=13/{lat}/{lon}"))
    st.markdown(" · ".join(links))
    if city.links:
        st.markdown(tr("**Archive:** {links}", links=archive_md(city.links)))
    if city.history_url:
        st.markdown(tr("**Mehr zur Geschichte:** {link}", link=md_link(city.history_label, city.history_url)))
    if city.predecessors:
        pre_md = " · ".join(md_link(lbl, url) + (f" ({dates})" if dates else "") for _q, lbl, url, dates in city.predecessors)
        st.markdown(tr("**Vorgängersiedlungen:** {links}", links=pre_md))
with pic:
    if city.image_url:
        st.image(city.image_url, width="stretch")
        st.caption(tr("Bild: {file} – Quelle: {source} (Lizenz siehe Dateiseite)",
                      file=md_link(city.image_file, city.image_page_url),
                      source=md_link("Wikimedia Commons", city.image_page_url)))

# --- Sidebar --------------------------------------------------------------------------

present = [g for g in GROUPS if any(e.group == g for e in tl.entries)]
# Auf dem Handy ist die Sidebar hinter einem kleinen Pfeil versteckt und verdeckt beim Öffnen
# die Seite: dort stehen die Filter stattdessen aufklappbar direkt über dem Zeitstrahl.
filter_box = st.expander(tr("Anzeige und Filter"), icon=":material/tune:") if PHONE else st.sidebar
with filter_box:
    if not PHONE:
        st.header(tr("Anzeige"))
    st.toggle(tr("Handy-Ansicht"), key="handy",
              help=tr("Filter über dem Zeitstrahl statt in der Sidebar, niedrigerer Zeitstrahl, schmalere Tabelle."))
    st.caption(tr("Kategorien"))
    shown = set()
    for g, title in GROUPS.items():
        if g in LOAD_KEYS:  # Spur = Kategorie, die erst beim Einschalten geladen wird
            label = "↳ " + tr(title) if g == "sport" else tr(title)
            help_text = tr("Wird erst beim Einschalten aus Wikidata geladen "
                           "(verkürzt die normale Ladezeit).")
            if g == "sport":
                help_text = tr("Sportereignisse und Sportler. Sportler erscheinen nur hier, nicht bei den Personen.") + " " + help_text
            if st.checkbox(label, value=False, key=LOAD_KEYS[g], help=help_text):
                shown.add(g)
                if g not in present:
                    st.caption(tr("Keine datierten Einträge in Wikidata."))
        elif g in present and st.checkbox(tr(title), value=True, key=f"grp:{g}"):
            shown.add(g)
    show_pop = bool(tl.population) and st.checkbox(tr("Einwohner"), value=True, key="grp:einwohner")
    only_wiki = st.checkbox(tr("Nur Einträge mit Wikipedia-Artikel"), value=False, key="nur_wikipedia")
    include_pre = any(e.source and e.group != "vorgaenger" for e in tl.entries) and st.checkbox(
        tr("Einträge der Vorgängersiedlungen"), value=True, key="vorgaenger_eintraege",
        help=tr("Ereignisse, Bauwerke und Personen von {names}. In Tooltip und Tabelle mit „Vorgänger: …“ markiert.",
                names=", ".join(lbl for _q, lbl, *_ in city.predecessors)),
    )
    persons = sorted((e for e in tl.entries if e.group == "personen"), key=lambda e: -e.weight)
    top_persons: set[str] = set()
    if "personen" in shown and len(persons) > 5:
        n_persons = st.slider(
            tr("Personen: die bekanntesten"), min_value=5, max_value=len(persons),
            value=min(30, len(persons)), step=5, key=f"personen:{qid}",
            help=tr("Nach Zahl der Wikipedia-Sprachversionen. Weniger Personen = niedrigere Spur."),
        )
        top_persons = {e.id for e in persons[:n_persons]}
    else:
        top_persons = {e.id for e in persons}
    compact_buildings = "bauwerke" in shown and st.checkbox(
        tr("Bauwerke kompakt (Punkt beim Gründungsjahr)"), value=True, key="bauwerke_kompakt",
        help=tr("Balken bis heute brauchen je eine eigene Zeile; Punkte teilen sich Zeilen. "
             "Mit bekanntem Ende bleibt es ein Balken von ▶ bis ◀. "
             "Tooltip, Details und Tabelle zeigen weiter den ganzen Zeitraum. "
             "Nur Jahrzehnt/Jahrhundert bleibt ein Balken."),
    )
    lo, hi = tl.year_range()
    if lo >= hi:
        lo = hi - 1
    period = st.slider(tr("Zeitraum (Jahre)"), min_value=lo, max_value=hi, value=(lo, hi), key=f"zeitraum:{qid}")
    st.caption(tr("{start} bis {end}", start=year_label(period[0]), end=year_label(period[1])))
    st.divider()
    used = sorted({endpoint_name(u) for u in tl.sources.values() if u})
    if used:
        st.caption(tr("Abgefragt über: {names}", names=", ".join(used)))
    if st.button(tr("Daten neu laden"), help=tr("Cache leeren und alles neu aus Wikidata abfragen")):
        st.cache_data.clear()
        st.rerun()
    st.caption(f"{tr('Stadtgeschichte')} {__version__}")


def visible(e: Entry) -> bool:
    return (
        e.group in shown
        and (e.group != "personen" or e.id in top_persons)
        and (include_pre or not e.source or e.group == "vorgaenger")
        and (e.has_wikipedia or not only_wiki)
        and e.start_year < period[1] + 1
        and e.end_year > period[0]
    )


entries = [e for e in tl.sorted_entries() if visible(e)]
by_id = {e.id: e for e in entries}
state = st.session_state.setdefault(f"auswahl:{qid}", {"nonce": 0, "vis": None, "tab": None, "current": None})

# --- Zeitstrahl -----------------------------------------------------------------------

st.subheader(tr("Zeitstrahl"))


def field_legend() -> None:
    """Farbfelder der Fachgebiete; die Namen in normaler Textfarbe."""
    keys = [*FIELDS.values(), (NO_FIELD_TITLE, NO_FIELD_COLOR)]
    chips = "".join(
        '<span style="display:inline-flex; align-items:center; gap:0.35em; white-space:nowrap">'
        f'<span style="width:0.9em; height:0.9em; border-radius:3px; border:1px solid {color};'
        f' background:{color}66"></span>{html.escape(tr(title))}</span>'
        for title, color in keys
    )
    st.html(f'<div style="display:flex; flex-wrap:wrap; gap:0.25em 1.2em; font-size:0.875rem">{chips}</div>')


vis_selected = None
if not tl.entries:
    st.info(tr("Wikidata enthält für diese Stadt keine datierten Einträge in den abgefragten Kategorien."))
elif not entries:
    st.info(tr("Keine Einträge für die gewählten Filter."))
else:
    start_ms = iso_to_ms(iso(period[0]))
    end_ms = iso_to_ms(iso(period[1], 12, 31), end_of_day=True)
    span = max(end_ms - start_ms, 365 * 86_400_000)
    pop_item = vis_population_item(tl.population) if show_pop else None
    # Auf dem Handy niedriger, damit oben/unten Seite zum Weiterscrollen bleibt (Wischen im
    # Zeitstrahl verschiebt den Zeitstrahl, nicht die Seite).
    height = max(260, min(420 if PHONE else 680, 120 + 24 * len(entries) + (96 if pop_item else 0)))
    # Sichtbarer Zeitraum über min/max statt start/end: Mit start/end bleibt diese
    # vis-timeline-Version unsichtbar (visibility: hidden), weil das erste
    # "rangechanged" ausbleibt. Ohne start/end passt vis per fit() in [min, max] ein.
    options = {
        "stack": True,
        "showCurrentTime": True,
        "locale": "de" if LANG == "de" else "en",  # diese vis-Version kennt kein Türkisch
        "editable": False,
        "selectable": True,
        "zoomable": True,
        "moveable": True,
        "verticalScroll": True,
        "height": f"{height}px",
        "orientation": {"axis": "top", "item": "top"},
        "min": start_ms - span // 40,
        "max": end_ms + span // 40,
        "zoomMin": 30 * 86_400_000,
        "groupOrder": "order",
        "tooltip": {"followMouse": True, "overflowMethod": "cap"},
        "margin": {"item": {"horizontal": 2, "vertical": 3}},
        # Jahre ohne führende Nullen ("500" statt "0500"); v. Chr. erscheint astronomisch (-11)
        "format": {"minorLabels": {"year": "Y"}, "majorLabels": {"year": ""}},
    }
    if pop_item:  # feste Maße, damit die Y-Achse zur Kurve passt
        options["margin"]["axis"] = POPULATION_AXIS_MARGIN
        options["margin"]["item"]["vertical"] = POPULATION_ITEM_MARGIN
    if LANG != "en":
        # Die Komponente bringt nur englische Monats- und Tagesnamen mit: sonst Zahlen zeigen.
        options["format"]["minorLabels"].update(month="MM", weekday="D")
        options["format"]["majorLabels"].update(weekday="MM.YYYY", day="MM.YYYY", week="MM.YYYY")
    by_field = tl.has_fields and any(e.group in FIELD_GROUPS for e in entries)
    if by_field:
        field_legend()
    items = vis_items(entries, compact_buildings, by_field)
    if pop_item:
        items.insert(0, pop_item)
    if PHONE:
        # Tooltips erscheinen beim Antippen und bleiben dann über den Einträgen stehen;
        # die Details stehen ohnehin unter dem Zeitstrahl.
        items = [{k: v for k, v in it.items() if k != "title"} for it in items]
    groups = vis_groups(entries, ("einwohner",) if pop_item else (), vertical=PHONE,
                        population=tl.population, by_field=by_field)
    vis_selected = vis_timeline(items, groups, options,
                                key=f"zeitstrahl:{qid}:{LANG}:{state['nonce']}")
    if PHONE:
        st.caption(tr(
            "Zwei Finger: zoomen · Wischen: verschieben · Antippen: Details. Bauwerke: ▶ Beginn, ◀ Ende. "
            "Punkte = genaues Datum; Balken = Zeitraum; hell und gestrichelt = nur Jahrzehnt oder "
            "Jahrhundert bekannt. W↗ = Wikipedia. Einwohner antippen für Diagramm und Tabelle."
        ))
    else:
        enable_axis_wheel_zoom()
        st.caption(tr(
            "Mausrad: zoomen · Ziehen: verschieben (seitlich) bzw. blättern (hoch/runter) · Klick: Details. "
            "Punkte = genaues Datum (Tag, Monat, Jahr); Balken = Zeitraum; "
            "hell und gestrichelt = nur Jahrzehnt oder Jahrhundert bekannt; ausgeblendetes Ende = bis heute. "
            "Bauwerke: ▶ = Beginn (Gründung/Bau), ◀ = Ende (Abriss/Auflösung). "
            "Personen: Balken = Zeit am Wohn-/Wirkungsort, wenn bekannt, sonst Lebensdaten. W↗ = Wikipedia. "
            "Einwohner: Kurve folgt dem Zoom; Werte im Tooltip, Klick für Diagramm und Tabelle."
        ))

# --- Einwohner im Detail ---------------------------------------------------------------


def show_population_detail() -> None:
    """Diagramm (Zeitraum der Messwerte) und Tabelle der Einwohnerzahlen."""
    xs = [p[0] for p in tl.population]
    ys = [p[1] for p in tl.population]
    try:
        cx, cy = cubic_interpolate(xs, ys)
    except ValueError:  # z. B. doppelte Stichtage: dann nur Messwerte verbinden
        cx, cy = xs, ys
    fig = go.Figure([
        go.Scatter(x=cx, y=cy, mode="lines", line={"color": "#2f7ab9", "width": 2},
                   hoverinfo="skip", name=tr("kubisch interpoliert")),
        go.Scatter(x=xs, y=ys, customdata=[p[2] for p in tl.population], mode="markers",
                   marker={"color": "#2f7ab9", "size": 7}, name="Wikidata",
                   hovertemplate=tr("{date}: {value} Einwohner", date="%{customdata}", value="%{y:,.0f}")
                   + "<extra></extra>"),
    ])
    fig.update_xaxes(tickformat="d")
    fig.update_yaxes(title=tr("Einwohner"), rangemode="tozero")
    fig.update_layout(height=260, margin={"l": 10, "r": 10, "t": 10, "b": 10},
                      separators=".," if LANG == "en" else ",.", showlegend=False)
    if PHONE:  # sonst fängt das Diagramm das Wischen ab und die Seite lässt sich nicht scrollen
        fig.update_xaxes(fixedrange=True)
        fig.update_yaxes(fixedrange=True)
    st.plotly_chart(fig, width="stretch", config={"displaylogo": False, "displayModeBar": not PHONE})
    st.dataframe(pd.DataFrame([{tr("Stichtag"): label, tr("Einwohner"): format_int(v)}
                               for _, v, label in tl.population]), hide_index=True)
    st.caption(tr("{count} Einwohnerzahlen in Wikidata (P1082 mit Stichtag P585); "
                  "Punkte = Messwerte, Linie = monotone kubische Interpolation.", count=len(xs)))


# --- Details und Tabelle --------------------------------------------------------------

detail = st.container()

st.subheader(tr("Alle Einträge (chronologisch)"))
table_selected = None
if entries:
    COL_DATE, COL_ENTRY, COL_CATEGORY, COL_TYPE, COL_DESCRIPTION, COL_PRECISION, COL_ARTICLE = (
        tr("Datum"), tr("Eintrag"), tr("Kategorie"), tr("Typ"), tr("Beschreibung"), tr("Genauigkeit"),
        tr("Artikel"))
    COL_FIELD = tr("Fachgebiet")
    df = pd.DataFrame([
        {
            COL_DATE: e.date_label,
            COL_ENTRY: e.label,
            COL_CATEGORY: e.group_title,
            COL_FIELD: e.field_titles,
            COL_TYPE: e.type_label,
            COL_DESCRIPTION: e.description,
            COL_PRECISION: precision_word(e.precision),
            COL_ARTICLE: e.wiki_url,
            "Wikidata": e.wikidata_url,
            # nur direkte Einträge (ID in Wikidata); Suchlinks stehen in den Details
            "Europeana": e.link("Europeana") or None,
            "DDB": e.link("DDB") or None,
            "id": e.id,
        }
        for e in entries
    ])
    event = st.dataframe(
        df,
        hide_index=True,
        placeholder="",
        # Handy: nur die wichtigsten Spalten, der Rest steht in den Details zur angetippten Zeile
        column_order=[COL_DATE, COL_ENTRY, COL_ARTICLE] if PHONE else
                     [COL_DATE, COL_ENTRY, COL_CATEGORY, *([COL_FIELD] if tl.has_fields else []), COL_TYPE,
                      COL_DESCRIPTION, COL_PRECISION, COL_ARTICLE,
                      "Wikidata", "Europeana", "DDB"],
        column_config={
            "Europeana": st.column_config.LinkColumn(
                "Europeana", display_text=tr("Eintrag ↗"),
                help=tr("Europeana-Seite, wenn Wikidata die Europeana-ID (P7704) kennt")),
            "DDB": st.column_config.LinkColumn(
                "DDB", display_text=tr("Eintrag ↗"),
                help=tr("Deutsche Digitale Bibliothek, wenn Wikidata die DDB-ID (P13049/P13081) kennt")),
            COL_ARTICLE: st.column_config.LinkColumn(
                COL_ARTICLE, help=tr("Wikipedia deutsch, sonst englisch, sonst türkisch, sonst Wikidata"),
                display_text=r"https://(?:www\.)?([a-z]+\.wiki[a-z]+)\.org",
            ),
            "Wikidata": st.column_config.LinkColumn("Wikidata", display_text=r"(Q\d+)$"),
        },
        on_select="rerun",
        selection_mode="single-row",
        key=f"tabelle:{qid}:{state['nonce']}",
    )
    rows = event.selection.rows if event and event.selection else []
    if rows:
        table_selected = df.iloc[rows[0]]["id"]
    st.caption(tr("{shown} von {total} Einträgen.", shown=len(entries), total=len(tl.entries)) + " "
               + (tr("Zeile antippen für Details.") if PHONE else tr("Zeile anklicken für Details.")))
    st.download_button(
        tr("TimelineJS-Export (JSON)"),
        data=json.dumps(dataclasses.replace(tl, entries=entries).to_timelinejs(), ensure_ascii=False, indent=2),
        file_name=f"stadtgeschichte_{qid}_timelinejs.json",
        mime="application/json",
        help=tr("Die gefilterten Einträge im TimelineJS3-Format, z. B. für eine statische Seite"),
        icon=":material/download:",
    )

# Welche Auswahl gilt? Die Quelle, die sich in diesem Durchlauf geändert hat.
previous = state["current"]
if vis_selected != state["vis"]:
    state["current"] = vis_selected
elif table_selected != state["tab"]:
    state["current"] = table_selected
state["vis"], state["tab"] = vis_selected, table_selected
current = by_id.get(state["current"] or "")
population_selected = state["current"] == POPULATION_ITEM_ID and bool(tl.population)


def clear_selection() -> None:
    state.update(nonce=state["nonce"] + 1, vis=None, tab=None, current=None)


def entry_detail(e: Entry) -> None:
    extra = tr(" (unscharf)") if e.fuzzy else ""
    st.markdown(tr("**{date}** · Genauigkeit: {precision}", date=e.date_label,
                   precision=precision_word(e.precision)) + extra)
    meta = " · ".join(x for x in (e.group_title, e.type_label) if x)
    st.caption(meta)
    if e.fields:
        st.caption(tr("Fachgebiet: {fields}", fields=e.field_titles))
    if e.description:
        st.write(e.description)
    links = []
    if e.has_wikipedia:
        links.append(md_link(wiki_name(e.wiki_url), e.wiki_url))
    links.append(md_link(f"Wikidata ({e.qid})" if e.qid else "Wikidata", e.wikidata_url))
    st.markdown(" · ".join(links))
    if e.links:
        st.markdown(tr("**Archive:** {links}", links=archive_md(e.links)))


# Handy: neue Auswahl als Overlay, sonst stünden die Details außer Sicht (über der Tabelle,
# unter dem Zeitstrahl). Nur bei einer Änderung öffnen, damit es nicht bei jedem Filter-
# wechsel wieder aufgeht; danach stehen die Details wie am Rechner unter dem Zeitstrahl.
in_dialog = PHONE and state["current"] != previous and bool(current or population_selected)
if in_dialog:
    if current:
        st.dialog(current.label)(lambda: entry_detail(current))()
    else:
        st.dialog(tr("Einwohner von {city}", city=city.label), width="large")(show_population_detail)()

with detail:
    if in_dialog:
        pass
    elif current:
        with st.container(border=True):
            st.markdown(f"### {current.label}")
            entry_detail(current)
            st.button(tr("Auswahl aufheben"), icon=":material/close:", on_click=clear_selection)
    elif population_selected:
        with st.container(border=True):
            st.markdown("### " + tr("Einwohner von {city}", city=city.label))
            show_population_detail()
            st.button(tr("Auswahl aufheben"), icon=":material/close:", key="pop_close", on_click=clear_selection)
    elif entries:
        st.caption(tr("Tippe auf einen Eintrag im Zeitstrahl oder in der Tabelle, um Details zu sehen.") if PHONE
                   else tr("Klicke auf einen Eintrag im Zeitstrahl oder in der Tabelle, um Details zu sehen."))

# --- Datenlage ------------------------------------------------------------------------


def precision_counts(s) -> str:
    return ", ".join(f"{precision_word(p)}: {n}" for p, n in sorted(s.precisions.items(), reverse=True))


def stat_row(category: str, found, dated, precisions: str, source: str) -> dict:
    return {tr("Kategorie"): category, tr("Treffer"): found, tr("mit Datum"): dated,
            tr("Genauigkeiten"): precisions, tr("Quelle"): source}


with st.expander(tr("Datenlage in Wikidata")):
    stat_rows = []
    for name, title in CATEGORIES.items():
        s = tl.stats.get(name)
        stat_rows.append(stat_row(
            tr(title), s.found if s else None, s.dated if s else None, precision_counts(s) if s else "",
            endpoint_name(tl.sources[name]) if name in tl.sources
            else (tr("Fehler") if name in tl.errors else tr("nicht geladen (Schalter in der Sidebar)")),
        ))
    if "vorgaenger" in tl.stats:
        s = tl.stats["vorgaenger"]
        stat_rows.append(stat_row(
            tr("Vorgängersiedlungen"), s.found, s.dated, precision_counts(s),
            endpoint_name(tl.sources.get("vorgaenger", "")),
        ))
        for pre_qid, pre_label, *_ in city.predecessors:
            n = sum(1 for e in tl.entries if e.source == pre_qid and e.group != "vorgaenger")
            stat_rows.append(stat_row(tr("↳ Einträge aus {name}", name=pre_label), n, n, "", ""))
    st.dataframe(pd.DataFrame(stat_rows), hide_index=True)
    st.caption(tr("Treffer ohne Datum (z. B. Zugehörigkeiten ohne Beginn/Ende) erscheinen nicht im Zeitstrahl."))

# --- Fußzeile -------------------------------------------------------------------------

st.divider()
LICENSE_LANG = LANGUAGE_ORDER[LANG][0]
st.caption(tr(
    "Daten: {data} ({cc0}), Texte: {texts} ({ccbysa})",
    data=md_link("Wikidata", "https://www.wikidata.org/"),
    cc0=md_link("CC0", f"https://creativecommons.org/publicdomain/zero/1.0/deed.{LICENSE_LANG}"),
    texts=md_link("Wikipedia", f"https://{LANG}.wikipedia.org/"),
    ccbysa=md_link("CC BY-SA", f"https://creativecommons.org/licenses/by-sa/4.0/deed.{LICENSE_LANG}"),
))
