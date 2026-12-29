"""Stadtgeschichte – Streamlit-App: Geschichte einer Stadt in Europa, der Türkei,
Nordafrika, Kanada, Indien, Korea oder Japan als Zeitstrahl mit Fakten aus Wikidata.

Start: ``streamlit run app.py``
"""

from __future__ import annotations

import dataclasses
import html
import json
import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from stadtgeschichte import __version__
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
    GROUP_COLORS,
    GROUPS,
    MORE_PREFIX,
    THEMED_GROUPS,
    THIN_GROUPS,
    Entry,
    Timeline,
    iso,
    iso_to_ms,
    precision_word,
    thin_out,
    vis_groups,
    vis_more_items,
    POPULATION_AXIS_MARGIN,
    POPULATION_ITEM_ID,
    POPULATION_ITEM_MARGIN,
    cubic_interpolate,
    vis_items,
    vis_population_item,
    year_label,
)
from stadtgeschichte import naehe, snapshot
from stadtgeschichte.http import FileCache, SourceError
from stadtgeschichte.snapshot import EXAMPLES
from stadtgeschichte.loader import COMPLETE, WAITING, LoadJob, Loader
from stadtgeschichte.segments import DISPLAY_ORDER, THEME_COLORS, TITLES
from stadtgeschichte.segments import count as count_segments
from stadtgeschichte.segments import matches as segment_matches
from stadtgeschichte.sources import ImageQuery, Page, Picture
from stadtgeschichte.sources import commons as commons_source
from stadtgeschichte.sources import ddb as ddb_source
from stadtgeschichte.sources import europeana as europeana_source
from stadtgeschichte.wikipedia import (
    COMMONS_API,
    TEXT_LICENSE,
    ImageInfo,
    Summary,
    fetch_image_info,
    fetch_image_infos,
    fetch_summary,
    wiki_api,
)
from stadtgeschichte.wikidata import (
    CATEGORIES,
    MAP_GROUPS,
    MAP_RADIUS_KM,
    OPTIONAL_CATEGORIES,
    QID_RE,
    City,
    Config,
    WikidataClient,
    WikidataError,
    build_timeline,
    countries_phrase,
    distance_km,
    endpoint_name,
    fetch_coordinates,
    fetch_images,
    fetch_place_dates,
    friendly_error,
    search_cities,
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
# ?debug=1: technische Bedienelemente (z. B. Cache leeren). Nicht für normale Besucher, weil
# "Daten neu laden" den Cache für alle Sitzungen leert und viele Abfragen auslöst.
DEBUG = st.query_params.get("debug", "") == "1"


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


# Zwei Ergänzungen für den Zeitstrahl, als Skript in einem praktisch unsichtbaren iframe
# derselben Herkunft (``st.iframe`` mit HTML-Text), das den Zeitstrahl-iframe erreicht:
#
# 1. Mausrad über der Zeitachse: vis-timeline wertet das Rad nur im Eintragsbereich aus;
#    das Skript leitet es dorthin weiter, damit man auch direkt auf der Achse zoomen kann.
# 2. Scrollleiste am rechten Rand: vis-timeline setzt sie bei ``verticalScroll`` in die
#    Spaltenbeschriftung links (CSS ``direction: rtl`` an ``.vis-left``). Das Skript blendet
#    sie dort aus und legt eine eigene Leiste über den rechten Rand des Eintragsbereichs.
#    Beide sind über ``scrollTop`` der linken Spalte gekoppelt: vis hört auf deren
#    ``scroll``-Ereignis (``_setScrollTop``) und setzt sie selbst bei Rad und Ziehen
#    (``dom.left.parentNode.scrollTop``), so bleibt alles in beide Richtungen gleich.
_TIMELINE_JS = """
<script>
(function () {
  const doc = window.parent.document;
  const WHEEL = __WHEEL__;
  const CSS = '.vis-left.vis-panel.vis-vertical-scroll{scrollbar-width:none;}' +
              '.vis-left.vis-panel.vis-vertical-scroll::-webkit-scrollbar{display:none;}' +
              '.stadt-scroll{position:absolute; right:0; width:14px; overflow-x:hidden; overflow-y:auto;' +
              ' z-index:3; background:rgba(255,255,255,0.6);}' +
              '.stadt-scroll > div{width:1px;}';
  function scrollbar(d) {
    const root = d.querySelector('.vis-timeline');
    const left = d.querySelector('.vis-panel.vis-left');
    const center = d.querySelector('.vis-panel.vis-center');
    if (!root || !left || !center) return;
    if (!d.getElementById('stadt-scroll-css')) {
      const style = d.createElement('style');
      style.id = 'stadt-scroll-css';
      style.textContent = CSS;
      d.head.appendChild(style);
    }
    let bar = root.querySelector('.stadt-scroll');
    if (!bar) {
      bar = d.createElement('div');
      bar.className = 'stadt-scroll';
      bar.appendChild(d.createElement('div'));
      root.appendChild(bar);
      // Gleiche Höhe und gleicher Inhalt: beide Seiten erreichen dieselben Werte, die
      // Gleichheitsprüfung beendet das gegenseitige Setzen.
      bar.addEventListener('scroll', function () {
        const l = d.querySelector('.vis-panel.vis-left');
        if (l && l.scrollTop !== bar.scrollTop) l.scrollTop = bar.scrollTop;
      });
      bar.sync = function () {
        const l = d.querySelector('.vis-panel.vis-left');
        if (l && bar.scrollTop !== l.scrollTop) bar.scrollTop = l.scrollTop;
      };
    }
    if (!left.dataset.stadtScroll) {
      left.dataset.stadtScroll = '1';
      left.addEventListener('scroll', function () { bar.sync(); });
    }
    // Lage und Höhe wie der Eintragsbereich; nur sichtbar, wenn es etwas zu scrollen gibt
    const needed = left.classList.contains('vis-vertical-scroll') && left.scrollHeight > left.clientHeight + 1;
    bar.style.display = needed ? 'block' : 'none';
    if (!needed) return;
    bar.style.top = left.offsetTop + 'px';
    bar.style.height = left.clientHeight + 'px';
    bar.firstChild.style.height = left.scrollHeight + 'px';
    bar.sync();
  }
  function wheel(d) {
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
  function hook() {
    for (const f of doc.querySelectorAll('iframe[title="streamlit_timeline.st_timeline"]')) {
      let d; try { d = f.contentDocument; } catch (e) { continue; }
      if (!d) continue;
      try { scrollbar(d); } catch (e) { /* Zeitstrahl noch nicht aufgebaut */ }
      if (WHEEL) wheel(d);
    }
  }
  hook();
  setInterval(hook, 500);
})();
</script>
"""


def enhance_timeline(wheel: bool) -> None:
    # st.iframe statt des veralteten st.components.v1.html (laut Streamlit "removed after
    # 2026-06-01"). Höhe 0 ist nicht erlaubt; 1 px fällt nicht auf. Nur fester Text, keine
    # Eingaben von außen (st.iframe führt HTML-Text mit Zugriff auf die Seite aus).
    st.iframe(_TIMELINE_JS.replace("__WHEEL__", "true" if wheel else "false"), height=1, tab_index=-1)


# --------------------------------------------------------------------------------------
# Daten (gecacht)
# --------------------------------------------------------------------------------------


def _secrets(section: str = "wikidata") -> dict:
    try:
        return dict(st.secrets.get(section, {}))
    except Exception:  # keine secrets.toml vorhanden
        return {}


def _file_cache() -> FileCache | None:
    """Datei-Cache laut ``[cache]`` in den Secrets: ``path``, ``max_mb``, ``enabled``.

    Standard: an, ``~/.cache/stadtgeschichte/http.sqlite`` (oder ``$STADTGESCHICHTE_CACHE``),
    256 MiB. Auf Streamlit Cloud überlebt er Neustarts der App, aber keinen Neuaufbau.
    """
    settings = _secrets("cache")
    if settings.get("enabled", True) is False:
        return None
    return FileCache(settings.get("path") or None, max_bytes=int(settings.get("max_mb", 256)) * 1024 * 1024)


# Keys der Datenquellen: Abschnitt -> Name des Eintrags in den Secrets
# Die DDB braucht keinen Key mehr (Suchindex der API 2.0, siehe sources/ddb.py)
SOURCE_KEYS = {"europeana": "wskey"}


def source_key(source: str) -> str:
    """API-Key einer Quelle aus den Secrets ("" wenn keiner hinterlegt ist). Nie anzeigen oder loggen."""
    return str(_secrets(source).get(SOURCE_KEYS[source], "")).strip()


@st.cache_resource
def get_client() -> WikidataClient:
    client = WikidataClient(Config.from_mapping(_secrets()), cache=_file_cache())
    for source in SOURCE_KEYS:  # Keys aus allen Fehlermeldungen schwärzen
        client.http.register_secret(source_key(source))
    # Beispielstädte aus dem Repo in den Datei-Cache (einmal je Prozess; neuere Einträge bleiben)
    snapshot.load_all(client.http.cache)
    return client


# ``lang`` gehört zum Cache-Schlüssel: Namen und Beschreibungen hängen von der Sprache ab.
@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_search(text: str, lang: str) -> list[City]:
    with use_lang(lang):
        return search_cities(text, get_client())


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_summary(url: str) -> Summary | None:
    return fetch_summary(url, get_client().http)


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_image(file: str, api: str = COMMONS_API, width: int = 480) -> ImageInfo | None:
    return fetch_image_info(file, get_client().http, api, width)


@st.cache_resource
def get_loader() -> Loader:
    """Lädt im Hintergrund und cacht die Abfragen (gemeinsam für alle Sitzungen)."""
    return Loader(get_client())


# Namen der Abfragen, die keine eigene Kategorie sind
STEP_TITLES = {
    "serien": "Sportereignisse", "bezirke": "Bauwerke der Stadtbezirke",
    "bauwerke_bezirke": "Bauwerke der Stadtbezirke", "vorgaenger": "Vorgängersiedlungen",
    "sportler": "Sportler-Erkennung", "felder": "Themen", "lokal": "Namen in der Landessprache",
    "bekanntheit": "Bekanntheit (Wikipedia-Sprachversionen)",
    "bauwerke_undatiert": "Bauwerke ohne Datum (Karte)",
    "ddb_objekte": "Prüfung der DDB-Links",
}


def step_title(name: str, predecessors=()) -> str:
    """Titel einer Abfrage, auch zu Vorgängersiedlungen ("bauwerke@Q16869"): mit deren Namen,
    wenn ``predecessors`` (aus ``city.predecessors``) ihn kennt."""
    base, _, pre = name.partition("@")
    title = tr(STEP_TITLES.get(base, CATEGORIES.get(base, base)))
    if not pre:
        return title
    label = next((lbl for q, lbl, *_ in predecessors if q == pre), "")
    return (tr("{title} der Vorgängersiedlung {name}", title=title, name=label) if label
            else tr("{title} (Vorgängersiedlung)", title=title))


def loading_text(job: LoadJob, text: str) -> tuple[float, str]:
    fraction, running = job.progress()
    titles = ", ".join(dict.fromkeys(step_title(n) for n in running))
    return fraction, f"{text} {titles} …" if titles else f"{text} …"


def wait_for_first_stage(job: LoadJob) -> None:
    if job.stage() > WAITING:
        return
    bar = st.progress(0.0, text=tr("Lade Daten aus Wikidata …"))
    while job.stage() == WAITING:
        fraction, text = loading_text(job, tr("Lade Daten aus Wikidata:"))
        bar.progress(fraction, text=text)
        time.sleep(0.25)
    bar.empty()


@st.fragment(run_every=1.0)
def loading_status(job: LoadJob, lang: str, shown: int) -> None:
    """Fortschritt beim Nachladen; baut die Seite neu auf, sobald die nächste Stufe da ist."""
    set_lang(lang)  # Läufe nur des Fragments setzen die Sprache nicht selbst
    if job.stage() > shown:
        st.rerun()
    fraction, text = loading_text(job, tr("Erste Ergebnisse. Es wird noch geladen:"))
    st.progress(fraction, text=text)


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


def image_with_credit(info: ImageInfo) -> None:
    """Bild immer mit Urheber, Lizenz und Link zur Dateiseite (Quelle)."""
    st.image(info.thumb_url, width="stretch")
    license_md = md_link(info.license, info.license_url) if info.license_url else info.license
    source = md_link(tr("Dateiseite"), info.page_url)
    st.caption(tr("Bild: {artist} · {license} · {source}", artist=info.artist, license=license_md, source=source)
               if info.artist else tr("Bild: {license} · {source}", license=license_md, source=source))


def set_qid(qid: str) -> None:
    st.query_params["qid"] = qid
    for key in ("von", "bis"):  # Zeitraum gehört zur vorigen Stadt
        st.query_params.pop(key, None)


def url_period() -> tuple[int, int] | None:
    """Zeitraum aus ?von=…&bis=… oder None."""
    try:
        start, end = int(st.query_params["von"]), int(st.query_params["bis"])
    except (KeyError, ValueError):
        return None
    return (start, end) if start <= end else None


NO_THEMES = "-"  # in der URL: alle Themen abgewählt


def themes_from_url() -> list[str]:
    """Gezeigte Themen aus ?themen=a,b; ohne Parameter alle, "-" = keine."""
    raw = st.query_params.get("themen")
    if raw is None:
        return list(DISPLAY_ORDER)
    return [k for k in DISPLAY_ORDER if k in raw.split(",")]


def themes_changed() -> None:
    """Klick in der Legende: Abwahl merken; nur Abweichungen von „alle“ in die URL.

    Die Legende zeigt nur Themen, die in der Stadt vorkommen. Abgewählte, die (noch) nicht
    vorkommen, bleiben abgewählt (``themen_aus``), etwa während des Ladens.
    """
    offered = set(st.session_state.get("themen_angebot", ()))
    picked = set(st.session_state.get("themen") or [])
    off = (set(st.session_state.get("themen_aus", ())) - offered) | (offered - picked)
    st.session_state["themen_aus"] = off
    chosen = [k for k in DISPLAY_ORDER if k not in off]
    if len(chosen) == len(DISPLAY_ORDER):
        st.query_params.pop("themen", None)
    else:
        st.query_params["themen"] = ",".join(chosen) or NO_THEMES


def period_changed(key: str, low: int, high: int) -> None:
    """Nur eigene Änderungen am Regler kommen in die URL (nicht das Zuschneiden beim Laden)."""
    start, end = st.session_state[key]
    if (start, end) == (low, high):
        st.query_params.pop("von", None)
        st.query_params.pop("bis", None)
    else:
        st.query_params.update(von=str(start), bis=str(end))


def language_changed() -> None:
    st.query_params["lang"] = st.session_state["lang"]
    # Die Trefferliste hängt von der Sprache ab: Bliebe der Suchtext stehen, könnte ihr
    # erster Treffer die gerade angezeigte Stadt ersetzen.
    if st.query_params.get("qid"):
        st.session_state["suchtext"] = ""


def stable_slider(label: str, name: str, low: int, high: int, initial, requested=None, **kwargs):
    """Schieberegler, dessen Grenzen sich zwischen den Ladestufen ändern dürfen.

    Neue Grenzen ergeben ein neues Widget. Hatte man selbst etwas eingestellt, bleibt es
    (in den neuen Grenzen) erhalten, sonst gilt wieder ``initial``. ``requested`` (z. B. aus
    der URL) gilt wie eine eigene Einstellung, bis man den Regler selbst bewegt; bei
    weiteren Grenzen wird wieder davon ausgegangen, nicht vom zugeschnittenen Wert.
    """
    def clamp(v):
        return tuple(map(clamp, v)) if isinstance(v, tuple) else max(low, min(high, v))

    memo = st.session_state.get(f"regler:{name}")
    if memo is None or memo["bounds"] != (low, high):
        untouched = memo is None or memo["value"] == memo["start"]
        wanted = (memo or {}).get("requested", requested) if untouched else None
        changed = memo is not None and memo["value"] != memo["initial"]
        start = clamp(wanted) if wanted is not None else clamp(memo["value"]) if changed else initial
        memo = {"bounds": (low, high), "initial": initial, "start": start, "value": start, "requested": wanted}
        st.session_state[f"regler:{name}"] = memo
    memo["value"] = st.slider(label, min_value=low, max_value=high, value=memo["start"],
                              key=f"{name}:{low}:{high}", **kwargs)
    return memo["value"]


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
        st.warning(tr("Die Suche ist gerade nicht möglich: {error}", error=friendly_error(str(e))))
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
                  qid=qid, countries=COUNTRY_TEXT, error=friendly_error(str(e))))
    check = None
if check == []:
    st.error(tr(
        "{qid} ist laut Wikidata keine Stadt oder Siedlung in {countries} "
        "(geprüft: Staat P17 mit bestem Rang und ohne Enddatum, Klasse P31/P279* = menschliche Siedlung oder Gemeinde).",
        qid=qid, countries=COUNTRY_TEXT,
    ))
    st.stop()

# Sport wird immer mitgeladen; gefiltert wird über das Thema „Sport“, nicht über die Spur.
OPTIONAL = tuple(OPTIONAL_CATEGORIES)
job = get_loader().job(qid, OPTIONAL, LANG)
wait_for_first_stage(job)
results, errors, stage = job.view()
complete = stage == COMPLETE
tl = build_timeline(qid, results, errors)
city = tl.city

def retry_failed() -> None:
    get_loader().retry(qid, OPTIONAL, LANG)


# Fehlt eine Kategorie, fehlt ein Teil des Zeitstrahls: Warnung. Folgeabfragen (Fachgebiete,
# Sportler-Erkennung, Bezirke, Vorgänger) ergänzen nur: ein unauffälliger Hinweis. Die
# technischen Fehlertexte stehen nur in der Diagnose (?debug=1).
minor = [name for name in tl.errors if name not in CATEGORIES]
major = [name for name in tl.errors if name not in minor]
if major:
    with st.container(border=True):
        for name in major:
            st.markdown(":material/warning: " + tr(
                "**{title}** konnte nicht geladen werden. {error}",
                title=step_title(name, city.predecessors), error=friendly_error(tl.errors[name])))
        if complete:
            st.button(tr("Erneut versuchen"), icon=":material/refresh:", on_click=retry_failed,
                      help=tr("Fragt nur die fehlenden Teile neu ab."))
if minor:
    st.caption(":material/info: " + tr(
        "Gerade nicht verfügbar: {names}. Beim nächsten Aufruf wird es erneut versucht.",
        names=", ".join(dict.fromkeys(step_title(n, city.predecessors) for n in minor))))

# --- Kopf -----------------------------------------------------------------------------


def key_facts() -> list[tuple[str, str, str]]:
    """Kennzahlen für den Kopf: (Bezeichnung, Wert, Hilfetext)."""
    facts = []
    for prop, title in (("P1249", "Ersterwähnung"), ("P571", "Gründung")):
        e = next((e for e in tl.entries if e.id == f"stadt:{prop}:{qid}"), None)
        if e:
            facts.append((tr(title), e.date_label, tr("laut Wikidata ({prop})", prop=prop)))
    if tl.population:
        _year, value, label = tl.population[-1]
        facts.append((tr("Einwohner"), format_int(value), tr("Stand: {date}", date=label)))
    if tl.entries:
        facts.append((tr("Einträge"), format_int(len(tl.entries)),
                      tr("Datierte Einträge im Zeitstrahl (alle Kategorien)")))
    return facts


if PHONE:  # Bild zugeklappt, sonst schiebt es den Zeitstrahl eine Bildschirmhöhe nach unten
    head = st.container()
    pic = st.expander(tr("Bild"), icon=":material/image:") if city.image_url else st.container()
else:
    head, pic = st.columns([3, 2], gap="large")
with head:
    st.header(city.label)
    if city.description:
        st.write(city.description)
    facts = key_facts()
    if facts:
        with st.container(horizontal=True, gap="medium"):
            for label, value, help_text in facts:
                st.metric(label, value, help=help_text, width="content")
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
    if city.image_file:
        # Nur mit Lizenzangabe zeigen; ohne (API gestört) bleibt der Link zur Dateiseite
        info = cached_image(city.image_file, COMMONS_API, 480 if PHONE else 800)
        if info:
            image_with_credit(info)
        else:
            st.markdown(md_link(tr("Bild bei Wikimedia Commons"), city.image_page_url))

if not complete:
    loading_status(job, LANG, stage)

# --- Sidebar --------------------------------------------------------------------------

present = [g for g in GROUPS if any(e.group == g for e in tl.entries)]
# Auf dem Handy ist die Sidebar hinter einem kleinen Pfeil versteckt und verdeckt beim Öffnen
# die Seite: dort stehen die Filter stattdessen aufklappbar direkt über dem Zeitstrahl.
filter_box = st.expander(tr("Anzeige und Filter"), icon=":material/tune:") if PHONE else st.sidebar
with filter_box:
    if not PHONE:
        st.header(tr("Filter"))
    st.caption(tr("Kategorien"))
    shown = set()
    for g, title in GROUPS.items():
        if g == "sport":  # kein eigener Schalter: Sport filtert man über die Themen
            shown.add(g)
        elif g in present and st.checkbox(tr(title), value=True, key=f"grp:{g}"):
            shown.add(g)
    show_pop = bool(tl.population) and st.checkbox(tr("Einwohner"), value=True, key="grp:einwohner")
    include_pre = any(e.source and e.group != "vorgaenger" for e in tl.entries) and st.checkbox(
        tr("Einträge der Vorgängersiedlungen"), value=True, key="vorgaenger_eintraege",
        help=tr("Ereignisse, Bauwerke und Personen von {names}. In Tooltip und Tabelle mit „Vorgänger: …“ markiert.",
                names=", ".join(lbl for _q, lbl, *_ in city.predecessors)),
    )
    lo, hi = tl.year_range()
    if lo >= hi:
        lo = hi - 1
    period = stable_slider(tr("Zeitraum (Jahre)"), f"zeitraum:{qid}", lo, hi, (lo, hi), requested=url_period(),
                           on_change=period_changed, args=(f"zeitraum:{qid}:{lo}:{hi}", lo, hi))
    st.caption(tr("{start} bis {end}", start=year_label(period[0]), end=year_label(period[1])))
    st.divider()
    used = sorted({endpoint_name(u) for u in tl.sources.values() if u})
    if used:
        st.caption(tr("Abgefragt über: {names}", names=", ".join(used)))
    if DEBUG and st.button(tr("Daten neu laden"), help=tr("Cache leeren und alles neu aus Wikidata abfragen")):
        st.cache_data.clear()
        get_loader().clear()
        if get_client().http.cache:
            get_client().http.cache.clear()
        st.rerun()
    st.caption(f"{tr('Stadtgeschichte')} {__version__}")


# --- Ansicht und Darstellung (Zeile über dem Inhalt) ------------------------------------

VIEWS = {
    "zeitstrahl": ("Zeitstrahl", ":material/view_timeline:"),
    "karte": ("Karte", ":material/map:"),
    "tabelle": ("Tabelle", ":material/table_rows:"),
    "bilder": ("Bilder", ":material/photo_library:"),
    "naehe": ("In der Nähe", ":material/near_me:"),
}
# URL-Abgleich von Hand (?ansicht=karte): bind="query-params" schriebe mit format_func die
# übersetzte Beschriftung samt Icon in die URL statt des Schlüssels.
if "ansicht" not in st.session_state:
    st.session_state["ansicht"] = st.query_params.get("ansicht") if st.query_params.get("ansicht") in VIEWS \
        else "zeitstrahl"


def view_changed() -> None:
    if st.session_state.get("ansicht", "zeitstrahl") == "zeitstrahl":
        st.query_params.pop("ansicht", None)
    else:
        st.query_params["ansicht"] = st.session_state["ansicht"]


HELP_PHONE = (
    "Zwei Finger: zoomen · Wischen: verschieben · Antippen: Details. Bauwerke: ▶ Beginn, ◀ Ende. "
    "Punkte = genaues Datum; Balken = Zeitraum; hell und gestrichelt = nur Jahrzehnt oder "
    "Jahrhundert bekannt. W↗ = Wikipedia. Einwohner antippen für Diagramm und Tabelle."
)
HELP_DESKTOP = (
    "Mausrad: zoomen · Ziehen: verschieben (seitlich) bzw. blättern (hoch/runter) · Klick: Details. "
    "Punkte = genaues Datum (Tag, Monat, Jahr); Balken = Zeitraum; "
    "hell und gestrichelt = nur Jahrzehnt oder Jahrhundert bekannt; ausgeblendetes Ende = bis heute. "
    "Bauwerke: ▶ = Beginn (Gründung/Bau), ◀ = Ende (Abriss/Auflösung). "
    "Personen: Balken = Zeit am Wohn-/Wirkungsort, wenn bekannt, sonst Lebensdaten. W↗ = Wikipedia. "
    "Einwohner: Kurve folgt dem Zoom; Werte im Tooltip, Klick für Diagramm und Tabelle."
)

THEME_HELP = (
    "Legende = Filter: Ein Thema anklicken blendet seine Einträge in Zeitstrahl, Karte, Tabelle und "
    "Bildern aus, ein zweiter Klick wieder ein. Ein Eintrag mit mehreren Themen bleibt, solange eines davon "
    "gewählt ist; die Farbe richtet sich nach dem spezifischsten. Zugehörigkeit, Vorgänger und Einwohner "
    "bleiben immer. Grundlage: Berufe, Typen und Denkmalstatus in Wikidata."
)
THEMED_VIEWS = ("zeitstrahl", "karte", "tabelle", "bilder")


def theme_css(offered: list[str]) -> str:
    """Pills der Legende so gefärbt wie die Einträge im Zeitstrahl: gewählt mit Rahmen in der
    Themenfarbe und derselben Tönung (30 %) dahinter, dunkler Text, Farbfeld vor dem Namen;
    abgewählt weiß, blass, mit leerem Feld.

    Die Pills sind Geschwister-Buttons in der Reihenfolge von ``offered`` und werden über ihre
    Position gewählt (``:nth-of-type``). Eine id tragen sie im DOM nicht: Streamlit gibt zwar
    eine an, react-aria entfernt sie (Streamlit 1.67/1.68). Gewählte Pills (``data-selected``)
    färbt Streamlit auch bei Hover/Fokus in der Akzentfarbe, daher ``!important``."""
    pill = '.st-key-themen button[data-variant="pills"]'
    css = (f"{pill}::before{{content:'';display:inline-block;width:0.8em;height:0.8em;border-radius:3px;"
           f"margin-right:0.45em;border:1.5px solid;flex:none}}"
           f"{pill}{{color:#222 !important}}"
           f"{pill}:not([data-selected]){{opacity:0.55;background:#fff !important}}"
           f"{pill}:not([data-selected])::before{{background:transparent !important}}")
    for i, key in enumerate(offered):
        color = THEME_COLORS[key]
        r, g, b = (int(color[j:j + 2], 16) for j in (1, 3, 5))
        nth = f"{pill}:nth-of-type({i + 1})"
        css += (f"{nth}{{border-color:{color} !important}}"
                f"{nth}[data-selected]{{background:rgba({r},{g},{b},0.3) !important}}"
                f"{nth}[data-selected]:is([data-hovered],[data-focus-visible])"
                f"{{background:rgba({r},{g},{b},0.45) !important}}"
                f"{nth}::before{{background:{color};border-color:{color}}}")
    return f"<style>{css}</style>"


def theme_legend_filter() -> None:
    """Legende über dem Inhalt, zugleich Filter: die Themen der Stadt mit Trefferzahl."""
    if not tl.has_fields:
        if not complete:
            st.caption(tr("Themen werden noch zugeordnet …"))
        return
    counts = count_segments([e.segments for e in tl.entries if e.group in THEMED_GROUPS])
    offered = [k for k in DISPLAY_ORDER if counts.get(k)]
    if not offered:
        return
    # Wert aus der gemerkten Abwahl, damit neu dazukommende Themen (beim Laden) gewählt erscheinen
    st.session_state["themen_angebot"] = offered
    st.session_state["themen"] = [k for k in offered if k not in deselected]
    st.html(theme_css(offered))
    st.pills(
        tr("Themen"), offered, selection_mode="multi", key="themen", on_change=themes_changed,
        format_func=lambda k: f"{tr(TITLES[k])} · {format_int(counts[k])}", label_visibility="collapsed",
    )


# Dichte im Zeitstrahl: je Spur und Zeitabschnitt (ein Zwanzigstel des Zeitraums) höchstens so
# viele Einträge, die bekanntesten zuerst; 0 = alle. Karte, Tabelle und Export zeigen alles.
DENSITY_OPTIONS = (3, 6, 10, 15, 25, 0)
DENSITY_DEFAULT = 10
density = DENSITY_DEFAULT
compact_buildings = True
with st.container(horizontal=True, vertical_alignment="center", gap="small"):
    view = st.segmented_control(
        tr("Ansicht"), list(VIEWS), required=True, key="ansicht", on_change=view_changed,
        format_func=lambda v: f"{VIEWS[v][1]} {tr(VIEWS[v][0])}", label_visibility="collapsed",
    ) or "zeitstrahl"
    with st.popover(tr("Darstellung"), icon=":material/tune:"):
        st.toggle(tr("Handy-Ansicht"), key="handy",
                  help=tr("Filter über dem Zeitstrahl statt in der Sidebar, niedrigerer Zeitstrahl, schmalere Tabelle."))
        if "bauwerke" in shown:
            compact_buildings = st.checkbox(
                tr("Bauwerke kompakt (Punkt beim Gründungsjahr)"), value=True, key="bauwerke_kompakt",
                help=tr("Balken bis heute brauchen je eine eigene Zeile; Punkte teilen sich Zeilen. "
                        "Mit bekanntem Ende bleibt es ein Balken von ▶ bis ◀. "
                        "Tooltip, Details und Tabelle zeigen weiter den ganzen Zeitraum. "
                        "Nur Jahrzehnt/Jahrhundert bleibt ein Balken."),
            )
        if view == "zeitstrahl" and shown & set(THIN_GROUPS):
            density = st.select_slider(
                tr("Dichte: Einträge je Spur und Zeitabschnitt"), DENSITY_OPTIONS, value=DENSITY_DEFAULT,
                key="dichte", format_func=lambda n: str(n) if n else tr("alle"),
                help=tr("Der Zeitraum wird in 20 gleich breite Abschnitte geteilt. Je Spur und Abschnitt "
                        "erscheinen die bekanntesten Einträge (nach Zahl der Wikipedia-Sprachversionen), "
                        "der Rest als „+N weitere“. Ein Klick darauf grenzt den Zeitraum ein: Die "
                        "Abschnitte werden schmaler, es erscheinen mehr. Karte und Tabelle zeigen alles."),
            )
    if view == "zeitstrahl":
        with st.popover(tr("Bedienung"), icon=":material/help:"):
            st.markdown(tr(HELP_PHONE if PHONE else HELP_DESKTOP).replace(" · ", "  \n").replace("; ", "  \n"))
            st.markdown(tr(THEME_HELP))

# --- Themen: Legende über dem Inhalt ist zugleich der Filter -------------------------------
# Alle gewählt; ein Klick blendet ein Thema in Zeitstrahl, Karte, Tabelle und Bildern aus.
# Abweichung in der URL (?themen=…). Gefiltert wird erst, wenn die Themen zugeordnet sind
# (sonst stünde alles unter „Sonstiges“).
if "themen_aus" not in st.session_state:
    st.session_state["themen_aus"] = set(DISPLAY_ORDER) - set(themes_from_url())
deselected: set[str] = set(st.session_state["themen_aus"])
chosen_themes = set(DISPLAY_ORDER) - deselected
all_themes = not deselected
if view in THEMED_VIEWS:
    theme_legend_filter()


def visible(e: Entry) -> bool:
    return (
        e.group in shown
        and (include_pre or not e.source or e.group == "vorgaenger")
        # Themen erst filtern, wenn sie zugeordnet sind (sonst stünde alles unter „Sonstiges“)
        and (all_themes or not tl.has_fields or e.group not in THEMED_GROUPS
             or segment_matches(e.segments, chosen_themes, empty_means_all=False))
        and e.start_year < period[1] + 1
        and e.end_year > period[0]
    )


entries = [e for e in tl.sorted_entries() if visible(e)]
by_id = {e.id: e for e in entries}
# Nur auf der Karte: Bauwerke ohne Datum (Spur und Themen wie oben, ohne Zeitraum)
undated = [(e, p) for e, p in tl.undated
           if e.group in shown and (all_themes or segment_matches(e.segments, chosen_themes, empty_means_all=False))]
undated_by_id = {e.id: e for e, _ in undated}
state = st.session_state.setdefault(f"auswahl:{qid}", {"nonce": 0, "current": None, "seen": {}, "view": None})
# Zeitstrahl, Karte und Tabelle werden je Ladestufe neu aufgebaut (sonst zeigte eine
# ausgewählte Tabellenzeile danach auf einen anderen Eintrag). Die Auswahl selbst bleibt.
if state.get("stage", stage) != stage:
    state["seen"] = {}
state["stage"] = stage

def empty_hint() -> bool:
    """Hinweis, wenn nichts anzuzeigen ist (für alle Ansichten gleich). Rückgabe: ob leer."""
    if not tl.entries and not complete:
        st.info(tr("Der Zeitstrahl erscheint, sobald Daten da sind."))
    elif not tl.entries:
        st.info(tr("Wikidata enthält für diese Stadt keine datierten Einträge in den abgefragten Kategorien."))
    elif not entries:
        st.info(tr("Keine Einträge für die gewählten Filter."))
    else:
        return False
    return True


def show_timeline() -> str | None:
    if empty_hint():
        return None
    start_ms = iso_to_ms(iso(period[0]))
    end_ms = iso_to_ms(iso(period[1], 12, 31), end_of_day=True)
    span = max(end_ms - start_ms, 365 * 86_400_000)
    pop_item = vis_population_item(tl.population) if show_pop else None
    # Dichte: nur die bekanntesten je Spur und Abschnitt, die Auswahl bleibt immer sichtbar
    shown_entries, hidden = thin_out(entries, period[0], period[1] + 1, density, keep={state["current"] or ""})
    # Auf dem Handy niedriger, damit oben/unten Seite zum Weiterscrollen bleibt (Wischen im
    # Zeitstrahl verschiebt den Zeitstrahl, nicht die Seite).
    rows = len(shown_entries) + len(hidden)
    height = max(260, min(420 if PHONE else 680, 120 + 24 * rows + (96 if pop_item else 0)))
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
    by_theme = tl.has_fields and any(e.group in THEMED_GROUPS for e in shown_entries)
    items = vis_items(shown_entries, compact_buildings, by_theme) + vis_more_items(hidden)
    if pop_item:
        items.insert(0, pop_item)
    if PHONE:
        # Tooltips erscheinen beim Antippen und bleiben dann über den Einträgen stehen;
        # die Details stehen ohnehin unter dem Zeitstrahl.
        items = [{k: v for k, v in it.items() if k != "title"} for it in items]
    groups = vis_groups(shown_entries, ("einwohner",) if pop_item else (), vertical=PHONE,
                        population=tl.population, by_theme=by_theme)
    selected = vis_timeline(items, groups, options, key=f"zeitstrahl:{qid}:{LANG}:{stage}:{state['nonce']}")
    enhance_timeline(wheel=not PHONE)
    legend = tr("▶ Beginn · ◀ Ende · Balken = Zeitraum · hell und gestrichelt = unscharf · W↗ = Wikipedia")
    if hidden:
        legend += " · " + tr("+N weitere = weniger bekannte Einträge (Klick grenzt den Zeitraum ein; "
                             "alle: „Darstellung“ → Dichte)")
    st.caption(legend)
    return selected


def zoom_to_more(marker_id: str) -> None:
    """Klick auf „+N weitere“: Zeitraum-Filter auf den Abschnitt setzen, neu aufbauen."""
    try:
        start, end = (int(x) for x in marker_id.rsplit(":", 2)[1:])
    except ValueError:
        return
    start, end = max(lo, start), min(hi, end)
    if start >= end:
        return
    st.query_params.update(von=str(start), bis=str(end))
    # Regler neu anlegen: ohne eigene Einstellung gilt der Zeitraum aus der URL
    st.session_state.pop(f"regler:zeitraum:{qid}", None)
    st.session_state.pop(f"zeitraum:{qid}:{lo}:{hi}", None)
    state.update(nonce=state["nonce"] + 1, seen={})
    st.rerun()


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_coordinates(qids: tuple[str, ...]) -> dict[str, tuple[float, float]]:
    return fetch_coordinates(list(qids), get_client())


def map_zoom(points: list[tuple[float, float]]) -> float:
    """Zoomstufe, bei der alle Punkte ungefähr ins Bild passen."""
    lats, lons = [p[0] for p in points], [p[1] for p in points]
    extent = max(max(lats) - min(lats), (max(lons) - min(lons)) * 0.6, 0.004)
    return max(3.0, min(15.0, math.log2(360 / extent) - 1.2))


def show_map() -> str | None:
    if not undated and empty_hint():
        return None
    placed = [e for e in entries if e.group in MAP_GROUPS and e.qid]
    center = city.coord
    near = [(e, p) for e, p in undated if not center or distance_km(center, p) <= MAP_RADIUS_KM]
    if not placed and not near:
        st.info(tr("Keine Einträge mit Ort für die gewählten Filter."))
        return None
    try:
        with st.spinner(tr("Lade Koordinaten aus Wikidata …")):
            coords = cached_coordinates(tuple(sorted({e.qid for e in placed}))) if placed else {}
    except WikidataError as e:
        st.warning(tr("Die Karte ist gerade nicht verfügbar. {error}", error=friendly_error(str(e))))
        return None
    points = [(e, coords[e.qid]) for e in placed if e.qid in coords
              and (not center or distance_km(center, coords[e.qid]) <= MAP_RADIUS_KM)]
    if not points and not near:
        st.info(tr("Für die gewählten Einträge kennt Wikidata keine Koordinaten."))
        return None
    fig = go.Figure()
    layers = [(tr(GROUPS[g]), [(e, p) for e, p in points if e.group == g], GROUP_COLORS.get(g, "#555555"), 11, 0.85)
              for g in MAP_GROUPS]
    # Ohne Datum: kleiner und blasser, damit die datierten Einträge vorn bleiben
    layers.append((tr("Bauwerke ohne Datum"), near, GROUP_COLORS["bauwerke"], 8, 0.45))
    for name, members, color, size, opacity in layers:
        if not members:
            continue
        fig.add_trace(go.Scattermap(
            lat=[p[0] for _, p in members], lon=[p[1] for _, p in members], mode="markers",
            marker={"size": size, "color": color, "opacity": opacity},
            name=name, customdata=[e.id for e, _ in members],
            text=[f"{html.escape(e.label)}<br>{html.escape(e.date_label)}" for e, _ in members],
            hovertemplate="%{text}<extra></extra>",
        ))
    every = [p for _, p in points + near]
    middle = center or (sum(p[0] for p in every) / len(every), sum(p[1] for p in every) / len(every))
    fig.update_layout(
        map={"style": "carto-positron", "center": {"lat": middle[0], "lon": middle[1]},
             "zoom": map_zoom(every + ([center] if center else []))},
        height=380 if PHONE else 560, margin={"l": 0, "r": 0, "t": 0, "b": 0},
        legend={"orientation": "h", "yanchor": "bottom", "y": 0.01, "xanchor": "left", "x": 0.01,
                "bgcolor": "rgba(255,255,255,0.8)"},
    )
    event = st.plotly_chart(fig, on_select="rerun", selection_mode="points", key=f"karte:{qid}:{stage}:{state['nonce']}",
                            config={"displaylogo": False, "scrollZoom": not PHONE, "displayModeBar": not PHONE})
    st.caption(tr("{shown} von {total} Einträgen mit Ort haben Koordinaten in Wikidata (P625). "
                  "Punkt anklicken für Details. Kartendaten: © OpenStreetMap-Mitwirkende, © CARTO.",
                  shown=len(points), total=len(placed))
               + (" " + tr("Dazu {count} Bauwerke ohne Gründungs- oder Abrissdatum (blasse Punkte), "
                           "die im Zeitstrahl fehlen.", count=len(near)) if near else ""))
    chosen = event.selection.points if event and event.selection else []
    if chosen:
        data = chosen[0].get("customdata")
        return data[0] if isinstance(data, list) else data
    return None


def show_table() -> str | None:
    if empty_hint():
        return None
    COL_DATE, COL_ENTRY, COL_CATEGORY, COL_TYPE, COL_DESCRIPTION, COL_PRECISION, COL_ARTICLE = (
        tr("Datum"), tr("Eintrag"), tr("Kategorie"), tr("Typ"), tr("Beschreibung"), tr("Genauigkeit"),
        tr("Artikel"))
    COL_THEMES = tr("Themen")
    df = pd.DataFrame([
        {
            COL_DATE: e.date_label,
            COL_ENTRY: e.label,
            COL_CATEGORY: e.group_title,
            COL_THEMES: e.segment_titles if e.kind != "stadt" else "",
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
                     [COL_DATE, COL_ENTRY, COL_CATEGORY, *([COL_THEMES] if tl.has_fields else []), COL_TYPE,
                      COL_DESCRIPTION, COL_PRECISION, COL_ARTICLE,
                      "Wikidata", "Europeana", "DDB"],
        column_config={
            "Europeana": st.column_config.LinkColumn(
                "Europeana", display_text=tr("Eintrag ↗"),
                help=tr("Europeana-Seite, wenn Wikidata die Europeana-ID (P7704) kennt")),
            "DDB": st.column_config.LinkColumn(
                "DDB", display_text=tr("Eintrag ↗"),
                help=tr("Deutsche Digitale Bibliothek, wenn Wikidata die DDB-ID (P13049/P13081/P4948) kennt")),
            COL_ARTICLE: st.column_config.LinkColumn(
                COL_ARTICLE, help=tr("Wikipedia deutsch, sonst englisch, sonst türkisch, sonst Wikidata"),
                display_text=r"https://(?:www\.)?([a-z]+\.wiki[a-z]+)\.org",
            ),
            "Wikidata": st.column_config.LinkColumn("Wikidata", display_text=r"(Q\d+)$"),
        },
        on_select="rerun",
        selection_mode="single-row",
        key=f"tabelle:{qid}:{stage}:{state['nonce']}",
    )
    rows = event.selection.rows if event and event.selection else []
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
    return df.iloc[rows[0]]["id"] if rows else None


# --- Bilder ---------------------------------------------------------------------------

IMAGE_SOURCES = {"europeana": "Europeana", "ddb": "Deutsche Digitale Bibliothek", "commons": "Wikimedia Commons"}
SOURCE_BADGES = {"europeana": ("Europeana", "blue"), "ddb": ("DDB", "violet"), "commons": ("Commons", "green")}


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_entry_images(qids: tuple[str, ...]) -> dict[str, str]:
    return fetch_images(list(qids), get_client())


def image_query(focus: Entry | None, only_images: bool) -> ImageQuery:
    """Stadt im gewählten Zeitraum; Epoche/Stadt mit ihrem Zeitraum; sonst gezielt nach dem Eintrag."""
    # alle gewählt: kein Filter; keines gewählt: ein Platzhalter, auf den keine Quelle passt
    themes = frozenset() if all_themes else frozenset(chosen_themes) or frozenset({NO_THEMES})
    if focus is None:
        years = (int(period[0]), int(period[1])) if tuple(period) != (lo, hi) else None
        return ImageQuery((city.label,), years, themes, only_images)
    if focus.kind == "stadt" or focus.group == "zugehoerigkeit":
        years = (int(focus.start_year), min(int(focus.end_year), date.today().year))
        return ImageQuery((city.label,), years, themes, only_images)
    if focus.group in ("personen", "vorgaenger") or city.label.lower() in focus.label.lower():
        return ImageQuery((focus.label,), None, themes, only_images)
    return ImageQuery((focus.label, city.label), None, themes, only_images)


def load_images(sources: list[str], query: ImageQuery, commons_pool: list[tuple[Entry, str]],
                tokens: dict, rows: int) -> dict[str, Page | str]:
    """Je Quelle eine Seite, parallel. Fehler als Text (Alltagssprache) statt Page."""
    http, eu_key = get_client().http, source_key("europeana")

    def one(source: str) -> Page | str:
        token = tokens.get(source)
        try:
            if source == "europeana":
                return europeana_source.search(query, eu_key, http, token or "*", rows)
            if source == "ddb":
                return ddb_source.search(query, http, token or 0, rows)
            start = token or 0
            chunk = commons_pool[start:start + rows]
            infos = fetch_image_infos([f for _, f in chunk], http)
            pics = commons_source.pictures([e for e, _ in chunk], {e.qid: f for e, f in chunk}, infos)
            following = start + rows
            return Page(tuple(pics), len(commons_pool), following if following < len(commons_pool) else None)
        except SourceError as e:
            return friendly_error(http.redact(str(e)))

    with ThreadPoolExecutor(max_workers=len(sources) or 1) as pool:
        return dict(zip(sources, pool.map(one, sources)))


def md_text(text: str) -> str:
    """Freitext aus fremden Quellen ohne Markdown-Wirkung."""
    return "".join("\\" + c if c in "\\`*_[]<>#|~$:" else c for c in text)


def picture_card(p: Picture) -> None:
    with st.container(border=True):
        st.image(p.thumb_url, width="stretch")
        title = p.title if len(p.title) <= 90 else p.title[:89].rstrip() + "…"
        st.markdown(f"**{md_text(title)}**")
        name, color = SOURCE_BADGES[p.source]
        license_md = md_link(p.license, p.license_url) if p.license_url else md_text(p.license)
        st.markdown(f":{color}-badge[{name}] :gray-badge[{md_text(p.license)}]")
        st.caption(" · ".join(x for x in (md_text(p.year), md_text(p.provider), md_text(p.creator)) if x))
        links = [md_link(tr("Zum Objekt ↗"), p.page_url)]
        if p.portal_url and p.portal_url != p.page_url:
            links.append(md_link(f"{name} ↗", p.portal_url))
        st.caption(" · ".join(links + [tr("Lizenz: {license}", license=license_md)]))


def interleave(lists: list[list[Picture]]) -> list[Picture]:
    """Abwechselnd aus jeder Quelle, damit die Herkunft gemischt ist."""
    out = []
    for i in range(max((len(x) for x in lists), default=0)):
        out.extend(x[i] for x in lists if i < len(x))
    return out


def query_text(q: ImageQuery) -> str:
    what = " + ".join(f"„{t}“" for t in q.terms)
    return f"{what}, {year_label(q.years[0])}–{year_label(q.years[1])}" if q.years else what


def more_images() -> None:
    st.session_state["bilder_mehr"] = True


@st.fragment
def image_grid(query: ImageQuery, sources: list[str], commons_pool: list[tuple[Entry, str]]) -> None:
    """Bildraster: erste Seite beim Öffnen, weitere mit „Mehr laden“ (nur dieser Teil läuft neu)."""
    signature = repr((qid, query, sources, [f for _, f in commons_pool]))
    store = st.session_state.get("bilder")
    if not store or store["signature"] != signature:
        store = st.session_state["bilder"] = {"signature": signature, "pics": {s: [] for s in sources}, "next": {},
                                              "total": {}, "counts": {}, "errors": {}, "loaded": False}
    more = st.session_state.pop("bilder_mehr", False)
    todo = sources if not store["loaded"] else [s for s in sources if more and store["next"].get(s) is not None]
    if todo:
        rows = max(PAGE_ROWS // len(sources), 4)
        with st.spinner(tr("Lade Bilder …")):
            results = load_images(todo, query, commons_pool, {s: store["next"].get(s) for s in todo}, rows)
        for s, res in results.items():
            if isinstance(res, str):
                store["errors"][s] = res
                store["next"][s] = None
                continue
            store["pics"][s].extend(res.pictures)
            store["next"][s] = res.next
            store["total"][s] = res.total
            if res.counts:
                store["counts"][s] = res.counts
        store["loaded"] = True
    totals = " · ".join(f"{IMAGE_SOURCES[s]} {format_int(store['total'].get(s, 0))}" for s in sources
                        if s not in store["errors"])
    st.caption(tr("Bilder zu {what}. Treffer: {totals}", what=query_text(query), totals=totals or "0"))
    for s, msg in store["errors"].items():
        st.caption(tr("{source} ist gerade nicht erreichbar. {error}", source=IMAGE_SOURCES[s], error=msg))
    pictures = interleave([store["pics"][s] for s in sources])
    if not pictures:
        st.info(tr("Keine frei nutzbaren Bilder für diese Auswahl gefunden."))
    columns = 2 if PHONE else 4
    for start in range(0, len(pictures), columns):
        cols = st.columns(columns)
        for col, p in zip(cols, pictures[start:start + columns]):
            with col:
                picture_card(p)
    if any(store["next"].get(s) is not None for s in sources):
        st.button(tr("Mehr laden"), icon=":material/expand_more:", on_click=more_images, key="bilder_mehr_knopf")
    for s in sources:
        counts = store["counts"].get(s)
        if counts:
            parts = [f"{tr(TITLES[k])} {format_int(n)}" for k, n in sorted(counts.items(), key=lambda kv: -kv[1]) if n]
            st.caption(tr("{source} nach Themen: {counts}", source=IMAGE_SOURCES[s], counts=" · ".join(parts)))


PAGE_ROWS = 24


def show_images() -> str | None:
    focus = by_id.get(state["current"] or "")
    with st.container(horizontal=True, vertical_alignment="center", gap="medium"):
        if focus is not None:
            target = st.segmented_control(
                tr("Bilder zu"), ["eintrag", "stadt"], required=True, default="eintrag", key=f"bildfokus:{focus.id}",
                format_func=lambda k: focus.label if k == "eintrag" else tr("{city} im Zeitraum", city=city.label),
            )
            if target == "stadt":
                focus = None
        available = [s for s in IMAGE_SOURCES if s != "europeana" or source_key("europeana")]
        sources = st.pills(tr("Quellen"), available, selection_mode="multi", default=available, key="bildquellen",
                           format_func=lambda s: IMAGE_SOURCES[s]) or []
        only_images = st.toggle(tr("Nur Bilder"), value=True, key="nur_bilder",
                                help=tr("Ohne Texte wie Drucke, Akten und Bücher (Europeana, DDB)."))
    if not sources:
        st.info(tr("Mindestens eine Quelle wählen."))
        return None
    query = image_query(focus, only_images)
    commons_pool: list[tuple[Entry, str]] = []
    if "commons" in sources:
        pool = [focus] if focus is not None else [e for e in entries if e.kind != "stadt"]
        qids = tuple(sorted({e.qid for e in pool if e.qid}))
        try:
            files = cached_entry_images(qids) if qids else {}
        except WikidataError:
            files = {}
        commons_pool = [(e, files[e.qid]) for e in pool if e.qid in files]
    image_grid(query, sources, commons_pool)
    st.caption(tr("Nur frei nachnutzbare Bilder (Public Domain, CC0, CC BY, CC BY-SA). Lizenz und Datengeber "
                  "stehen bei jedem Bild; „Zum Objekt“ führt zum Original beim Datengeber."))
    return None


# --- In der Nähe ---------------------------------------------------------------------


@st.cache_data(ttl=7 * CACHE_TTL, show_spinner=False)
def cached_nearby(lat: float, lon: float, lang: str) -> list[naehe.Place]:
    places = naehe.fetch_nearby(lat, lon, lang, get_client().http)
    rows = fetch_place_dates([p.qid for p in places], get_client())
    return naehe.with_dates(places, naehe.parse_dates(rows))


@st.cache_data(ttl=7 * CACHE_TTL, show_spinner=False)
def circle(center: tuple[float, float], meters: float, steps: int = 72) -> tuple[list[float], list[float]]:
    """Kreis um ``center`` als Linienzug (für die Karte)."""
    lat, lon = center
    dlat = meters / 111_320
    dlon = meters / (111_320 * max(math.cos(math.radians(lat)), 0.01))
    angles = [2 * math.pi * i / steps for i in range(steps + 1)]
    return [lat + dlat * math.sin(a) for a in angles], [lon + dlon * math.cos(a) for a in angles]


def show_nearby() -> str | None:
    """Wikipedia-Artikel im Umkreis der Stadt, mit Jahren aus Wikidata (Localpedia-Idee)."""
    if not city.coord:
        st.info(tr("Für {city} kennt Wikidata keine Koordinaten.", city=city.label))
        return None
    name, point = city.label, city.coord  # Mittelpunkt ist immer die Stadt
    try:
        with st.spinner(tr("Lade Orte aus Wikipedia …")):
            places = cached_nearby(round(point[0], 4), round(point[1], 4), LANG)
    except (SourceError, WikidataError) as e:
        st.warning(tr("„In der Nähe“ ist gerade nicht verfügbar. {error}", error=friendly_error(str(e))))
        return None
    places = [p for p in places if p.qid != qid]  # die Stadt selbst ist der Mittelpunkt
    radius = naehe.RADIUS
    shown = naehe.within(places, radius)
    dated = [p.start for p in shown if p.start is not None]
    year = None
    if dated and st.toggle(tr("Was stand hier um …?"), value=True, key="naehe_zeit",
                           help=tr("Nur Orte mit bekanntem Beginn (Gründung, Bau) und ohne Ende davor.")):
        lo_y, hi_y = min(dated), date.today().year
        if lo_y < hi_y:
            year = st.slider(tr("Zeitpunkt (Jahr)"), lo_y, hi_y, max(lo_y, min(1750, hi_y)), key=f"naehe_jahr:{qid}")
            shown = [p for p in shown if p.standing(year)]
    if not shown:
        st.info(tr("Keine Orte für diese Auswahl."))
        return None

    fig = go.Figure()
    lats, lons = circle(point, radius)
    fig.add_trace(go.Scattermap(lat=lats, lon=lons, mode="lines", line={"color": "#2f7ab9", "width": 1},
                                hoverinfo="skip", showlegend=False))
    by_epoch: dict[tuple[str, str], list[naehe.Place]] = {}
    for p in shown:
        by_epoch.setdefault(p.epoch, []).append(p)
    order = [(t, c) for t, _u, c in naehe.EPOCHS] + [naehe.NO_DATE]
    for epoch in order:
        members = by_epoch.get(epoch, [])
        if not members:
            continue
        fig.add_trace(go.Scattermap(
            lat=[p.lat for p in members], lon=[p.lon for p in members], mode="markers",
            marker={"size": 10, "color": epoch[1], "opacity": 0.85}, name=tr(epoch[0]),
            customdata=[p.title for p in members],
            text=[f"{html.escape(p.title)}<br>{html.escape(p.years)} · {naehe.distance_label(p.dist)}" for p in members],
            hovertemplate="%{text}<extra></extra>",
        ))
    fig.add_trace(go.Scattermap(lat=[point[0]], lon=[point[1]], mode="markers", name=name,
                                marker={"size": 14, "color": "#222222", "symbol": "circle"}, hoverinfo="name"))
    fig.update_layout(
        map={"style": "carto-positron", "center": {"lat": point[0], "lon": point[1]},
             "zoom": map_zoom([(p.lat, p.lon) for p in shown] + [point])},
        height=360 if PHONE else 520, margin={"l": 0, "r": 0, "t": 0, "b": 0},
        legend={"orientation": "h", "yanchor": "bottom", "y": 0.01, "xanchor": "left", "x": 0.01,
                "bgcolor": "rgba(255,255,255,0.8)"},
    )
    event = st.plotly_chart(fig, on_select="rerun", selection_mode="points", key=f"naehe_karte:{qid}",
                            config={"displaylogo": False, "scrollZoom": not PHONE, "displayModeBar": not PHONE})
    when = tr(" um {year}", year=year) if year is not None else ""
    st.caption(tr("{count} Orte{when} im Umkreis von {distance} um {name} (mindestens die 25 nächsten bis 10 km), "
                  "{dated} mit Jahr aus Wikidata. Quelle: Wikipedia-Geosuche. Kartendaten: © OpenStreetMap-Mitwirkende, "
                  "© CARTO. Dein Standort wird nicht abgefragt.",
                  count=len(shown), when=when, distance=naehe.distance_label(radius), name=name,
                  dated=sum(p.start is not None for p in shown)))
    COL_PLACE, COL_DIST, COL_YEARS, COL_DESC, COL_ARTICLE = (tr("Ort"), tr("Entfernung"), tr("Zeit"),
                                                             tr("Beschreibung"), tr("Artikel"))
    df = pd.DataFrame([{COL_PLACE: p.title, COL_DIST: naehe.distance_label(p.dist), COL_YEARS: p.years,
                        COL_DESC: p.description, COL_ARTICLE: p.url} for p in shown])
    table = st.dataframe(
        df, hide_index=True, on_select="rerun", selection_mode="single-row", key=f"naehe_liste:{qid}",
        column_order=[COL_PLACE, COL_DIST, COL_YEARS] if PHONE else [COL_PLACE, COL_DIST, COL_YEARS, COL_DESC,
                                                                     COL_ARTICLE],
        column_config={COL_ARTICLE: st.column_config.LinkColumn(COL_ARTICLE, display_text="Wikipedia ↗")},
    )
    # Auswahl: Klick in Karte oder Liste; Details mit Wikipedia-Zusammenfassung
    chosen = None
    points = event.selection.points if event and event.selection else []
    if points and points[0].get("customdata"):
        data = points[0]["customdata"]
        chosen = data[0] if isinstance(data, list) else data
    rows = table.selection.rows if table and table.selection else []
    if rows:
        chosen = df.iloc[rows[0]][COL_PLACE]
    place = next((p for p in shown if p.title == chosen), None)
    if place:
        with st.container(border=True):
            st.markdown(f"### {md_text(place.title)}")
            st.caption(" · ".join(x for x in (place.years, naehe.distance_label(place.dist), md_text(place.description)) if x))
            summary = cached_summary(place.url)
            if summary:
                st.write(summary.extract)
                st.caption(tr("Text: {article} · {license}", article=md_link(wiki_name(summary.url), summary.url),
                              license=md_link(*TEXT_LICENSE)))
            links = [md_link(wiki_name(place.url), place.url)]
            if place.qid:
                links.append(md_link(f"Wikidata ({place.qid})", f"https://www.wikidata.org/wiki/{place.qid}"))
            st.markdown(" · ".join(links))
    return None


selected = {"zeitstrahl": show_timeline, "karte": show_map, "tabelle": show_table, "bilder": show_images,
            "naehe": show_nearby}[view]()
if view == "zeitstrahl" and isinstance(selected, str) and selected.startswith(MORE_PREFIX):
    zoom_to_more(selected)

# Welche Auswahl gilt? Die der gezeigten Ansicht, wenn sie sich geändert hat. Beim Wechsel
# der Ansicht startet deren Widget leer: das ist keine Änderung, die Auswahl bleibt.
previous = state["current"]
if state["view"] != view:
    state["seen"].pop(view, None)
    state["view"] = view
if view in state["seen"] and selected != state["seen"][view]:
    state["current"] = selected
state["seen"][view] = selected
current = by_id.get(state["current"] or "") or (undated_by_id.get(state["current"] or "") if view == "karte" else None)
population_selected = state["current"] == POPULATION_ITEM_ID and bool(tl.population)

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


# --- Details --------------------------------------------------------------------------


def clear_selection() -> None:
    state.update(nonce=state["nonce"] + 1, seen={}, current=None)


def open_images() -> None:
    st.session_state["ansicht"] = "bilder"
    st.query_params["ansicht"] = "bilder"


def entry_detail(e: Entry) -> None:
    if not e.start:  # Bauwerk ohne Datum, nur auf der Karte
        st.markdown(tr("**Ohne Datum:** Wikidata kennt weder Gründung/Bau (P571) noch Abriss/Auflösung "
                       "(P576), daher nur auf der Karte."))
    else:
        extra = tr(" (unscharf)") if e.fuzzy else ""
        st.markdown(tr("**{date}** · Genauigkeit: {precision}", date=e.date_label,
                       precision=precision_word(e.precision)) + extra)
    meta = " · ".join(x for x in (e.group_title, e.type_label) if x)
    st.caption(meta)
    if e.kind != "stadt" and tl.has_fields:
        st.caption(tr("Themen: {themes}", themes=e.segment_titles))
    summary = image = None
    if e.has_wikipedia:
        with st.spinner(tr("Lade Zusammenfassung aus Wikipedia …")):
            summary = cached_summary(e.wiki_url)
            if summary and summary.image_file:
                image = cached_image(summary.image_file, wiki_api(summary.lang), 480)
    text, side = st.columns([3, 2], gap="medium") if image else (st.container(), None)
    with text:
        if e.description:
            st.write(e.description)
        if summary:
            st.write(summary.extract)
            st.caption(tr("Text: {article} · {license}", article=md_link(wiki_name(summary.url), summary.url),
                          license=md_link(*TEXT_LICENSE)))
        links = []
        if e.has_wikipedia:
            links.append(md_link(wiki_name(e.wiki_url), e.wiki_url))
        links.append(md_link(f"Wikidata ({e.qid})" if e.qid else "Wikidata", e.wikidata_url))
        st.markdown(" · ".join(links))
        if e.links:
            st.markdown(tr("**Archive:** {links}", links=archive_md(e.links)))
        if view != "bilder":
            st.button(tr("Bilder dazu"), icon=":material/photo_library:", on_click=open_images,
                      key=f"bilder_zu:{e.id}", help=tr("Bilder aus Europeana, DDB und Commons zu diesem Eintrag"))
    if side:
        with side:
            image_with_credit(image)


# Handy: neue Auswahl als Overlay, sonst stünden die Details außer Sicht (unter dem
# Zeitstrahl bzw. der Tabelle). Nur bei einer Änderung öffnen, damit es nicht bei jedem
# Filterwechsel wieder aufgeht; danach stehen die Details wie am Rechner darunter.
in_dialog = PHONE and state["current"] != previous and bool(current or population_selected)
if in_dialog:
    if current:
        st.dialog(current.label)(lambda: entry_detail(current))()
    else:
        st.dialog(tr("Einwohner von {city}", city=city.label), width="large")(show_population_detail)()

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
    st.caption(tr("Tippe auf einen Eintrag, um Details zu sehen.") if PHONE
               else tr("Klicke auf einen Eintrag, um Details zu sehen."))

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
        pending = not complete and name not in tl.errors
        stat_rows.append(stat_row(
            tr(title), s.found if s else None, s.dated if s else None, precision_counts(s) if s else "",
            endpoint_name(tl.sources[name]) if name in tl.sources
            else (tr("Fehler") if name in tl.errors else tr("wird geladen …") if pending else ""),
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

# --- Diagnose (nur mit ?debug=1) -------------------------------------------------------

if DEBUG:
    with st.expander(tr("Diagnose"), icon=":material/monitor_heart:", expanded=True):
        st.dataframe(pd.DataFrame([
            {tr("Abfrage"): step_title(s.name) + f" ({s.name})", tr("Herkunft"): (s.cache or "–") if s.ok else tr("Fehler"),
             tr("Dauer (s)"): round(s.seconds, 2), tr("fertig nach (s)"): round(s.finished_after, 2),
             tr("Zeilen"): s.rows, tr("Endpunkt"): endpoint_name(s.endpoint) if s.endpoint else "",
             tr("Fehler"): s.error}
            for s in job.diagnostics()
        ]), hide_index=True)
        http = get_client().http
        st.caption(tr("Letzte Anfragen (ohne Query-Parameter)"))
        st.dataframe(pd.DataFrame([
            {tr("Zeit"): time.strftime("%H:%M:%S", time.localtime(e.at)), tr("Quelle"): e.source,
             tr("Ziel"): e.target, tr("Status"): e.status, tr("Herkunft"): e.cache,
             tr("Dauer (s)"): round(e.seconds, 2), "KiB": round(e.kbytes, 1)}
            for e in reversed(http.events)
        ]), hide_index=True)
        if http.cache and http.cache.enabled:
            count, size = http.cache.stats()
            st.caption(tr("Datei-Cache: {count} Einträge, {mib} MiB", count=count, mib=f"{size / 2**20:.1f}"))
        else:
            st.caption(tr("Datei-Cache aus"))
        st.caption(tr("API-Keys: {keys}", keys=", ".join(
            f"{name} {tr('hinterlegt') if source_key(name) else tr('fehlt')}" for name in SOURCE_KEYS)))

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
