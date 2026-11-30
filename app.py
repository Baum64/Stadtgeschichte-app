"""Stadtgeschichte – Streamlit-App: Geschichte einer Stadt in Deutschland, Österreich oder der Türkei
als Zeitstrahl mit Fakten aus Wikidata.

Start: ``streamlit run app.py``
"""

from __future__ import annotations

import dataclasses
import json
import logging

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

from stadtgeschichte import __version__
from stadtgeschichte.timeline import (
    GROUPS,
    Entry,
    Timeline,
    iso,
    iso_to_ms,
    precision_word,
    vis_groups,
    POPULATION_ITEM_ID,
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
    endpoint_name,
    fetch_category,
    fetch_series,
    OPTIONAL_CATEGORIES,
    fetch_predecessors,
    predecessor_qids,
    PREDECESSOR_CATEGORIES,
    search_cities,
    series_candidates,
)

st.set_page_config(page_title="Stadtgeschichte", page_icon=":material/history_edu:", layout="wide")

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


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_search(text: str) -> list[City]:
    return search_cities(text, get_client())


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_category(qid: str, name: str) -> SparqlResult:
    return fetch_category(qid, name, get_client())


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_series(qids: tuple[str, ...]) -> SparqlResult:
    return fetch_series(list(qids), get_client())


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def cached_predecessors(qid: str) -> SparqlResult:
    return fetch_predecessors(qid, get_client())


def load_timeline(qid: str, optional: tuple[str, ...] = ()) -> Timeline:
    """Lädt jede Kategorie einzeln (einzeln gecacht); Fehler bleiben pro Kategorie.

    Kategorien aus ``OPTIONAL_CATEGORIES`` (Bürgermeister, Sport) nur, wenn in ``optional``.
    """
    results: dict[str, SparqlResult] = {}
    errors: dict[str, str] = {}
    bar = st.progress(0.0, text="Lade Daten aus Wikidata …")
    for i, (name, title) in enumerate(CATEGORIES.items()):
        if name in OPTIONAL_CATEGORIES and name not in optional:
            continue
        bar.progress(i / len(CATEGORIES), text=f"Lade {title} …")
        try:
            results[name] = cached_category(qid, name)
        except WikidataError as e:
            errors[name] = str(e)
    if "sport" in results:
        bar.progress(1.0, text="Lade Serien wiederkehrender Sportereignisse …")
        try:
            results["serien"] = cached_series(tuple(series_candidates(results["sport"].rows)))
        except WikidataError:
            pass  # Serien werden trotzdem zusammengefasst, nur ohne Serienartikel
    bar.progress(1.0, text="Suche Vorgängersiedlungen …")
    try:
        results["vorgaenger"] = cached_predecessors(qid)
    except WikidataError as e:
        errors["vorgaenger"] = str(e)
    else:
        for pre in predecessor_qids(results["vorgaenger"].rows):
            for name in PREDECESSOR_CATEGORIES:
                bar.progress(1.0, text=f"Lade {CATEGORIES[name]} der Vorgängersiedlung {pre} …")
                try:
                    results[f"{name}@{pre}"] = cached_category(pre, name)
                except WikidataError as e:
                    errors[f"{name}@{pre}"] = str(e)
    bar.empty()
    return build_timeline(qid, results, errors)


# --------------------------------------------------------------------------------------
# Hilfen
# --------------------------------------------------------------------------------------


def md_link(text: str, url: str) -> str:
    return f"[{text.replace('[', '(').replace(']', ')')}](<{url}>)"


def wiki_name(url: str) -> str:
    if url.startswith("https://de.wikipedia.org/"):
        return "Wikipedia (deutsch)"
    if url.startswith("https://en.wikipedia.org/"):
        return "Wikipedia (englisch)"
    if url.startswith("https://tr.wikipedia.org/"):
        return "Wikipedia (türkisch)"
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
    return " · ".join(md_link(ARCHIVE_NAMES.get(n, n), u) for n, u in ordered)


def set_qid(qid: str) -> None:
    st.query_params["qid"] = qid


# --------------------------------------------------------------------------------------
# Seite
# --------------------------------------------------------------------------------------

st.title("Stadtgeschichte")
COUNTRY_TEXT = countries_phrase(get_client().config.countries)
st.caption(f"Die Geschichte von Städten in {countries_phrase(get_client().config.countries, 'und')} "
           "als Zeitstrahl – mit Fakten aus Wikidata.")

param = st.query_params.get("qid", "")
qid = param.upper() if QID_RE.match(param) else ""
if param and not qid:
    st.error(f"„{param}“ ist keine gültige Wikidata-ID (erwartet z. B. Q4122).")

# --- Suche ----------------------------------------------------------------------------

text = st.text_input(
    "Stadt suchen",
    placeholder=f"Name einer Stadt in {COUNTRY_TEXT}, z. B. Wolfenbüttel oder Izmir – oder eine QID wie Q4122",
    key="suchtext",
).strip()
if text:
    try:
        cities = cached_search(text)
    except WikidataError as e:
        st.warning(f"Die Suche ist gerade nicht möglich: {e}")
        cities = None
    if cities == []:
        if QID_RE.match(text):
            st.error(f"{text.upper()} ist laut Wikidata keine Stadt oder Siedlung in {COUNTRY_TEXT}.")
        else:
            st.info(f"Keine Stadt oder Siedlung in {COUNTRY_TEXT} zu „{text}“ gefunden.")
    elif cities:
        index = next((i for i, c in enumerate(cities) if c.qid == qid), 0)
        choice = st.selectbox(
            f"{len(cities)} Treffer in {countries_phrase(get_client().config.countries, 'und')}",
            cities, index=index, format_func=lambda c: c.display, key=f"treffer:{text}",
        )
        if choice and choice.qid != qid:
            set_qid(choice.qid)
            st.rerun()

if not qid:
    st.write("Beispiele:")
    cols = st.columns(len(EXAMPLES) + 3)
    for col, (name, q) in zip(cols, EXAMPLES.items()):
        col.button(name, on_click=set_qid, args=(q,), width="stretch")
    st.stop()

# --- Stadt prüfen (auch bei direkt aufgerufener URL ?qid=…) -----------------------------

try:
    check = cached_search(qid)
except WikidataError as e:
    st.warning(f"Konnte nicht prüfen, ob {qid} in {COUNTRY_TEXT} liegt: {e}")
    check = None
if check == []:
    st.error(
        f"{qid} ist laut Wikidata keine Stadt oder Siedlung in {COUNTRY_TEXT} "
        "(geprüft: Staat P17 mit bestem Rang und ohne Enddatum, Klasse P31/P279* = menschliche Siedlung)."
    )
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
        return f"{CATEGORIES.get(name, name)} der Vorgängersiedlung {label}"
    return {"vorgaenger": "Vorgängersiedlungen"}.get(key, CATEGORIES.get(key, key))


for name, msg in tl.errors.items():
    st.warning(f"**{error_title(name)}** konnte nicht geladen werden. {msg}", icon=":material/warning:")

# --- Kopf -----------------------------------------------------------------------------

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
        links.append(md_link("Commons-Kategorie",
                             "https://commons.wikimedia.org/wiki/Category:" + city.commons_category.replace(" ", "_")))
    if city.coord:
        lat, lon = city.coord
        links.append(md_link("Karte", f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=13/{lat}/{lon}"))
    st.markdown(" · ".join(links))
    if city.links:
        st.markdown(f"**Archive:** {archive_md(city.links)}")
    if city.history_url:
        st.markdown(f"**Mehr zur Geschichte:** {md_link(city.history_label, city.history_url)}")
    if city.predecessors:
        pre_md = " · ".join(md_link(lbl, url) + (f" ({dates})" if dates else "") for _q, lbl, url, dates in city.predecessors)
        st.markdown(f"**Vorgängersiedlungen:** {pre_md}")
with pic:
    if city.image_url:
        st.image(city.image_url, width="stretch")
        st.caption(f"Bild: {md_link(city.image_file, city.image_page_url)} – Quelle: "
                   f"{md_link('Wikimedia Commons', city.image_page_url)} (Lizenz siehe Dateiseite)")

# --- Sidebar --------------------------------------------------------------------------

present = [g for g in GROUPS if any(e.group == g for e in tl.entries)]
with st.sidebar:
    st.header("Anzeige")
    st.caption("Kategorien")
    shown = set()
    for g, title in GROUPS.items():
        if g in LOAD_KEYS:  # Spur = Kategorie, die erst beim Einschalten geladen wird
            label = "↳ " + title if g == "sport" else title
            if st.checkbox(label, value=False, key=LOAD_KEYS[g],
                           help="Wird erst beim Einschalten aus Wikidata geladen (verkürzt die normale Ladezeit)."):
                shown.add(g)
                if g not in present:
                    st.caption("Keine datierten Einträge in Wikidata.")
        elif g in present and st.checkbox(title, value=True, key=f"grp:{g}"):
            shown.add(g)
    show_pop = bool(tl.population) and st.checkbox("Einwohner", value=True, key="grp:einwohner")
    only_wiki = st.checkbox("Nur Einträge mit Wikipedia-Artikel", value=False)
    include_pre = any(e.source and e.group != "vorgaenger" for e in tl.entries) and st.checkbox(
        "Einträge der Vorgängersiedlungen", value=True, key="vorgaenger_eintraege",
        help="Ereignisse, Bauwerke und Personen von " + ", ".join(lbl for _q, lbl, *_ in city.predecessors)
             + ". In Tooltip und Tabelle mit „Vorgänger: …“ markiert.",
    )
    persons = sorted((e for e in tl.entries if e.group == "personen"), key=lambda e: -e.weight)
    top_persons: set[str] = set()
    if "personen" in shown and len(persons) > 5:
        n_persons = st.slider(
            "Personen: die bekanntesten", min_value=5, max_value=len(persons),
            value=min(30, len(persons)), step=5, key=f"personen:{qid}",
            help="Nach Zahl der Wikipedia-Sprachversionen. Weniger Personen = niedrigere Spur.",
        )
        top_persons = {e.id for e in persons[:n_persons]}
    else:
        top_persons = {e.id for e in persons}
    compact_buildings = "bauwerke" in shown and st.checkbox(
        "Bauwerke kompakt (Punkt beim Gründungsjahr)", value=True, key="bauwerke_kompakt",
        help="Balken bis heute brauchen je eine eigene Zeile; Punkte teilen sich Zeilen. "
             "Tooltip, Details und Tabelle zeigen weiter den ganzen Zeitraum. "
             "Nur Jahrzehnt/Jahrhundert bleibt ein Balken.",
    )
    lo, hi = tl.year_range()
    if lo >= hi:
        lo = hi - 1
    period = st.slider("Zeitraum (Jahre)", min_value=lo, max_value=hi, value=(lo, hi), key=f"zeitraum:{qid}")
    st.caption(f"{year_label(period[0])} bis {year_label(period[1])}")
    st.divider()
    used = sorted({endpoint_name(u) for u in tl.sources.values()})
    if used:
        st.caption("Abgefragt über: " + ", ".join(used))
    if st.button("Daten neu laden", help="Cache leeren und alles neu aus Wikidata abfragen"):
        st.cache_data.clear()
        st.rerun()
    st.caption(f"Stadtgeschichte {__version__}")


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

st.subheader("Zeitstrahl")
vis_selected = None
if not tl.entries:
    st.info("Wikidata enthält für diese Stadt keine datierten Einträge in den abgefragten Kategorien.")
elif not entries:
    st.info("Keine Einträge für die gewählten Filter.")
else:
    start_ms = iso_to_ms(iso(period[0]))
    end_ms = iso_to_ms(iso(period[1], 12, 31), end_of_day=True)
    span = max(end_ms - start_ms, 365 * 86_400_000)
    pop_item = vis_population_item(tl.population) if show_pop else None
    height = max(260, min(680, 120 + 24 * len(entries) + (90 if pop_item else 0)))
    # Sichtbarer Zeitraum über min/max statt start/end: Mit start/end bleibt diese
    # vis-timeline-Version unsichtbar (visibility: hidden), weil das erste
    # "rangechanged" ausbleibt. Ohne start/end passt vis per fit() in [min, max] ein.
    options = {
        "stack": True,
        "showCurrentTime": True,
        "locale": "de",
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
    shown_entries = [
        dataclasses.replace(e, shape="point")
        if compact_buildings and e.group == "bauwerke" and e.shape == "range" and not e.fuzzy else e
        for e in entries
    ]
    items = vis_items(shown_entries)
    if pop_item:
        items.insert(0, pop_item)
    vis_selected = vis_timeline(items, vis_groups(entries, ("einwohner",) if pop_item else ()), options,
                                key=f"zeitstrahl:{qid}:{state['nonce']}")
    enable_axis_wheel_zoom()
    st.caption(
        "Mausrad: zoomen · Ziehen: verschieben (seitlich) bzw. blättern (hoch/runter) · Klick: Details. "
        "Punkte = genaues Datum (Tag, Monat, Jahr); Balken = Zeitraum; "
        "hell und gestrichelt = nur Jahrzehnt oder Jahrhundert bekannt; ausgeblendetes Ende = bis heute. "
        "Personen: Balken = Zeit am Wohn-/Wirkungsort, wenn bekannt, sonst Lebensdaten. W↗ = Wikipedia. "
        "Einwohner: Kurve folgt dem Zoom; Werte im Tooltip, Klick für Diagramm und Tabelle."
    )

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
                   hoverinfo="skip", name="kubisch interpoliert"),
        go.Scatter(x=xs, y=ys, customdata=[p[2] for p in tl.population], mode="markers",
                   marker={"color": "#2f7ab9", "size": 7}, name="Wikidata",
                   hovertemplate="%{customdata}: %{y:,.0f} Einwohner<extra></extra>"),
    ])
    fig.update_xaxes(tickformat="d")
    fig.update_yaxes(title="Einwohner", rangemode="tozero")
    fig.update_layout(height=260, margin={"l": 10, "r": 10, "t": 10, "b": 10}, separators=",.", showlegend=False)
    st.plotly_chart(fig, width="stretch", config={"displaylogo": False})
    st.dataframe(pd.DataFrame([{"Stichtag": label, "Einwohner": f"{v:,}".replace(",", ".")}
                               for _, v, label in tl.population]), hide_index=True)
    st.caption(f"{len(xs)} Einwohnerzahlen in Wikidata (P1082 mit Stichtag P585); "
               "Punkte = Messwerte, Linie = monotone kubische Interpolation.")


# --- Details und Tabelle --------------------------------------------------------------

detail = st.container()

st.subheader("Alle Einträge (chronologisch)")
table_selected = None
if entries:
    df = pd.DataFrame([
        {
            "Datum": e.date_label,
            "Eintrag": e.label,
            "Kategorie": e.group_title,
            "Typ": e.type_label,
            "Beschreibung": e.description,
            "Genauigkeit": precision_word(e.precision),
            "Artikel": e.wiki_url,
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
        column_order=["Datum", "Eintrag", "Kategorie", "Typ", "Beschreibung", "Genauigkeit", "Artikel",
                      "Wikidata", "Europeana", "DDB"],
        column_config={
            "Europeana": st.column_config.LinkColumn(
                "Europeana", display_text="Eintrag ↗",
                help="Europeana-Seite, wenn Wikidata die Europeana-ID (P7704) kennt"),
            "DDB": st.column_config.LinkColumn(
                "DDB", display_text="Eintrag ↗",
                help="Deutsche Digitale Bibliothek, wenn Wikidata die DDB-ID (P13049/P13081) kennt"),
            "Artikel": st.column_config.LinkColumn(
                "Artikel", help="Wikipedia deutsch, sonst englisch, sonst türkisch, sonst Wikidata",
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
    st.caption(f"{len(entries)} von {len(tl.entries)} Einträgen. Zeile anklicken für Details.")
    st.download_button(
        "TimelineJS-Export (JSON)",
        data=json.dumps(dataclasses.replace(tl, entries=entries).to_timelinejs(), ensure_ascii=False, indent=2),
        file_name=f"stadtgeschichte_{qid}_timelinejs.json",
        mime="application/json",
        help="Die gefilterten Einträge im TimelineJS3-Format, z. B. für eine statische Seite",
        icon=":material/download:",
    )

# Welche Auswahl gilt? Die Quelle, die sich in diesem Durchlauf geändert hat.
if vis_selected != state["vis"]:
    state["current"] = vis_selected
elif table_selected != state["tab"]:
    state["current"] = table_selected
state["vis"], state["tab"] = vis_selected, table_selected
current = by_id.get(state["current"] or "")
population_selected = state["current"] == POPULATION_ITEM_ID and bool(tl.population)

with detail:
    if current:
        with st.container(border=True):
            st.markdown(f"### {current.label}")
            extra = " (unscharf)" if current.fuzzy else ""
            st.markdown(f"**{current.date_label}** · Genauigkeit: {precision_word(current.precision)}{extra}")
            meta = " · ".join(x for x in (current.group_title, current.type_label) if x)
            st.caption(meta)
            if current.description:
                st.write(current.description)
            links = []
            if current.has_wikipedia:
                links.append(md_link(wiki_name(current.wiki_url), current.wiki_url))
            links.append(md_link(f"Wikidata ({current.qid})" if current.qid else "Wikidata", current.wikidata_url))
            st.markdown(" · ".join(links))
            if current.links:
                st.markdown(f"**Archive:** {archive_md(current.links)}")
            if st.button("Auswahl aufheben", icon=":material/close:"):
                state.update(nonce=state["nonce"] + 1, vis=None, tab=None, current=None)
                st.rerun()
    elif population_selected:
        with st.container(border=True):
            st.markdown(f"### Einwohner von {city.label}")
            show_population_detail()
            if st.button("Auswahl aufheben", icon=":material/close:", key="pop_close"):
                state.update(nonce=state["nonce"] + 1, vis=None, tab=None, current=None)
                st.rerun()
    elif entries:
        st.caption("Klicke auf einen Eintrag im Zeitstrahl oder in der Tabelle, um Details zu sehen.")

# --- Datenlage ------------------------------------------------------------------------

with st.expander("Datenlage in Wikidata"):
    stat_rows = []
    for name, title in CATEGORIES.items():
        s = tl.stats.get(name)
        stat_rows.append({
            "Kategorie": title,
            "Treffer": s.found if s else None,
            "mit Datum": s.dated if s else None,
            "Genauigkeiten": ", ".join(f"{precision_word(p)}: {n}" for p, n in sorted(s.precisions.items(), reverse=True)) if s else "",
            "Quelle": endpoint_name(tl.sources[name]) if name in tl.sources
            else ("Fehler" if name in tl.errors else "nicht geladen (Schalter in der Sidebar)"),
        })
    if "vorgaenger" in tl.stats:
        s = tl.stats["vorgaenger"]
        stat_rows.append({
            "Kategorie": "Vorgängersiedlungen", "Treffer": s.found, "mit Datum": s.dated,
            "Genauigkeiten": ", ".join(f"{precision_word(p)}: {n}" for p, n in sorted(s.precisions.items(), reverse=True)),
            "Quelle": endpoint_name(tl.sources.get("vorgaenger", "")),
        })
        for pre_qid, pre_label, *_ in city.predecessors:
            n = sum(1 for e in tl.entries if e.source == pre_qid and e.group != "vorgaenger")
            stat_rows.append({"Kategorie": f"↳ Einträge aus {pre_label}", "Treffer": n, "mit Datum": n,
                              "Genauigkeiten": "", "Quelle": ""})
    st.dataframe(pd.DataFrame(stat_rows), hide_index=True)
    st.caption("Treffer ohne Datum (z. B. Zugehörigkeiten ohne Beginn/Ende) erscheinen nicht im Zeitstrahl.")

# --- Fußzeile -------------------------------------------------------------------------

st.divider()
st.caption(
    f"Daten: {md_link('Wikidata', 'https://www.wikidata.org/')} "
    f"({md_link('CC0', 'https://creativecommons.org/publicdomain/zero/1.0/deed.de')}), "
    f"Texte: {md_link('Wikipedia', 'https://de.wikipedia.org/')} "
    f"({md_link('CC BY-SA', 'https://creativecommons.org/licenses/by-sa/4.0/deed.de')})"
)
