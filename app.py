"""Stadtgeschichte – Streamlit-App: Geschichte einer Stadt in Deutschland oder Österreich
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

from stadtgeschichte import __version__
from stadtgeschichte.timeline import (
    GROUPS,
    Entry,
    Timeline,
    iso,
    iso_to_ms,
    precision_word,
    vis_groups,
    vis_items,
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
    endpoint_name,
    fetch_category,
    search_cities,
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
EXAMPLES = {"Wolfenbüttel": "Q4122", "Steyr": "Q260320", "Mainz": "Q1720"}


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


def load_timeline(qid: str) -> Timeline:
    """Lädt jede Kategorie einzeln (einzeln gecacht); Fehler bleiben pro Kategorie."""
    results: dict[str, SparqlResult] = {}
    errors: dict[str, str] = {}
    bar = st.progress(0.0, text="Lade Daten aus Wikidata …")
    for i, (name, title) in enumerate(CATEGORIES.items()):
        bar.progress(i / len(CATEGORIES), text=f"Lade {title} …")
        try:
            results[name] = cached_category(qid, name)
        except WikidataError as e:
            errors[name] = str(e)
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
    return "Wikidata"


def set_qid(qid: str) -> None:
    st.query_params["qid"] = qid


# --------------------------------------------------------------------------------------
# Seite
# --------------------------------------------------------------------------------------

st.title("Stadtgeschichte")
st.caption("Die Geschichte von Städten in Deutschland und Österreich als Zeitstrahl – mit Fakten aus Wikidata.")

param = st.query_params.get("qid", "")
qid = param.upper() if QID_RE.match(param) else ""
if param and not qid:
    st.error(f"„{param}“ ist keine gültige Wikidata-ID (erwartet z. B. Q4122).")

# --- Suche ----------------------------------------------------------------------------

text = st.text_input(
    "Stadt suchen",
    placeholder="Name einer Stadt in Deutschland oder Österreich, z. B. Wolfenbüttel – oder eine QID wie Q4122",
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
            st.error(f"{text.upper()} ist laut Wikidata keine Stadt oder Siedlung in Deutschland oder Österreich.")
        else:
            st.info(f"Keine Stadt oder Siedlung in Deutschland oder Österreich zu „{text}“ gefunden.")
    elif cities:
        index = next((i for i, c in enumerate(cities) if c.qid == qid), 0)
        choice = st.selectbox(
            f"{len(cities)} Treffer in Deutschland und Österreich",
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
    st.warning(f"Konnte nicht prüfen, ob {qid} in Deutschland oder Österreich liegt: {e}")
    check = None
if check == []:
    st.error(
        f"{qid} ist laut Wikidata keine Stadt oder Siedlung in Deutschland oder Österreich "
        "(geprüft: Staat P17 = Deutschland/Österreich, Klasse P31/P279* = menschliche Siedlung)."
    )
    st.stop()

tl = load_timeline(qid)
city = tl.city

for name, msg in tl.errors.items():
    st.warning(f"**{CATEGORIES.get(name, name)}** konnte nicht geladen werden. {msg}", icon=":material/warning:")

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
    if city.history_url:
        st.markdown(f"**Mehr zur Geschichte:** {md_link(city.history_label, city.history_url)}")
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
    shown = {g for g in present if st.checkbox(GROUPS[g], value=True, key=f"grp:{g}")}
    show_pop = bool(tl.population) and st.checkbox("Einwohner", value=True, key="grp:einwohner")
    only_wiki = st.checkbox("Nur Einträge mit Wikipedia-Artikel", value=False)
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
    height = max(260, min(680, 120 + 24 * len(entries)))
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
        "zoomKey": "ctrlKey",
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
    vis_selected = vis_timeline(vis_items(entries), vis_groups(entries), options,
                                key=f"zeitstrahl:{qid}:{state['nonce']}")
    st.caption(
        "Ziehen: verschieben · Strg + Mausrad: zoomen · Mausrad: blättern · Klick: Details. "
        "Punkte = genaues Datum (Tag, Monat, Jahr); Balken = Zeitraum; "
        "hell und gestrichelt = nur Jahrzehnt oder Jahrhundert bekannt; ausgeblendetes Ende = bis heute."
    )

# --- Einwohner ------------------------------------------------------------------------

if show_pop:
    st.subheader("Einwohner")
    xs = [p[0] for p in tl.population]
    fig = go.Figure(go.Scatter(
        x=xs, y=[p[1] for p in tl.population], customdata=[p[2] for p in tl.population],
        mode="lines+markers", line={"color": "#2f7ab9"},
        hovertemplate="%{customdata}: %{y:,.0f} Einwohner<extra></extra>",
    ))
    coupled = st.toggle("Gleicher Zeitraum wie der Zeitstrahl", value=True,
                        help="Aus: auf den Zeitraum der vorhandenen Einwohnerzahlen zoomen")
    if coupled:
        fig.update_xaxes(range=[period[0], period[1] + 1])
    fig.update_xaxes(tickformat="d")
    fig.update_yaxes(title="Einwohner", rangemode="tozero")
    fig.update_layout(height=260, margin={"l": 10, "r": 10, "t": 10, "b": 10}, separators=",.", showlegend=False)
    st.plotly_chart(fig, width="stretch", config={"displaylogo": False})
    st.caption(f"{len(xs)} Einwohnerzahlen in Wikidata ({tl.population[0][2]} bis {tl.population[-1][2]}).")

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
            "id": e.id,
        }
        for e in entries
    ])
    event = st.dataframe(
        df,
        hide_index=True,
        column_order=["Datum", "Eintrag", "Kategorie", "Typ", "Beschreibung", "Genauigkeit", "Artikel", "Wikidata"],
        column_config={
            "Artikel": st.column_config.LinkColumn(
                "Artikel", help="Wikipedia deutsch, sonst englisch, sonst Wikidata",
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
            if st.button("Auswahl aufheben", icon=":material/close:"):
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
            "Quelle": endpoint_name(tl.sources[name]) if name in tl.sources else "Fehler",
        })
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
