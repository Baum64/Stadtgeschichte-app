# Stadtgeschichte

Streamlit-App, die die Geschichte einer Stadt in **Deutschland oder Österreich** als
Zeitstrahl zeigt – mit Fakten aus [Wikidata](https://www.wikidata.org/). Jeder Eintrag
verlinkt auf den passenden Wikipedia-Artikel (deutsch, sonst englisch, sonst Wikidata).
Ist ein Datum nur auf Jahrzehnt oder Jahrhundert genau bekannt, erscheint der Eintrag als
Zeitintervall statt als Punkt.

Testfall: Wolfenbüttel ([Q4122](https://www.wikidata.org/wiki/Q4122)).

## Installation und Start

Python 3.11 oder neuer (entwickelt mit 3.14).

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/streamlit run app.py
```

Direktlink auf eine Stadt: `http://localhost:8501/?qid=Q4122`

Tests (offline, gegen gespeicherte Wikidata-Antworten):

```bash
.venv/bin/python -m pytest
```

### Konfiguration

Wikimedia verlangt einen [User-Agent mit Kontaktangabe](https://meta.wikimedia.org/wiki/User-Agent_policy).
Vorlage kopieren und `contact` eintragen:

```bash
cp .streamlit/secrets.toml.example .streamlit/secrets.toml
```

Ohne diese Datei läuft die App mit einem Platzhalter (`https://example.org/…`). Für
dauerhaften Betrieb bitte eine echte Kontakt-URL oder E-Mail eintragen.

## Bedienung

- **Suche**: Name eingeben (Vorschläge über `wbsearchentities`, gefiltert auf Siedlungen in
  DE/AT) oder direkt eine QID wie `Q4122`. Die Auswahl landet in der URL (`?qid=…`) und ist
  damit teilbar.
- **Zeitstrahl**: Spuren *Zugehörigkeit*, *Bürgermeister*, *Ereignisse*, *Bauwerke &
  Institutionen*. Punkte = Tag/Monat/Jahr; Balken = Zeitraum; hell und gestrichelt = nur
  Jahrzehnt/Jahrhundert bekannt; nach rechts ausgeblendet = bis heute. Ziehen verschiebt,
  **Strg + Mausrad** zoomt, das Mausrad allein blättert vertikal. Klick zeigt Details.
- **Einwohner**: Liniendiagramm, standardmäßig auf denselben Zeitraum wie der Zeitstrahl
  (Schalter zum Zoomen auf die vorhandenen Daten).
- **Tabelle**: alle Einträge chronologisch, Zeile anklicken für Details.
- **Sidebar**: Kategorien, „nur Einträge mit Wikipedia-Artikel“, Zeitraum. Die Filter gelten
  für Zeitstrahl, Einwohnerkurve, Tabelle und Export.
- **TimelineJS-Export**: die gefilterten Einträge als JSON im TimelineJS3-Format
  (Zugehörigkeiten als `eras`).
- **Datenlage in Wikidata** (aufklappbar): Treffer, Treffer mit Datum und Genauigkeiten je
  Abfrage.

## Aufbau

```
app.py                          Streamlit-Oberfläche, Caching (st.cache_data, 24 h)
stadtgeschichte/wikidata.py     HTTP, SPARQL, Suche, Parser je Kategorie (ohne Streamlit)
stadtgeschichte/timeline.py     to_interval, Entry/Timeline, vis.js-Items, TimelineJS-Export
stadtgeschichte/queries/*.rq    SPARQL-Abfragen, Platzhalter {qid}
tests/                          pytest, Fixtures = echte Antworten für Wolfenbüttel und Mainz
```

Jede Kategorie ist eine eigene Abfrage und wird einzeln gecacht. Schlägt eine fehl,
erscheint eine Warnung für diese Kategorie, der Rest wird angezeigt. Dasselbe Item aus
„Ereignisse“ und „Bauwerke“ erscheint nur einmal.

## Wikidata-Properties

| Kategorie | Abfrage | Properties |
|---|---|---|
| Stammdaten | `stammdaten.rq` | P17 Staat, P131 Verwaltungseinheit, P18 Bild, P373 Commons-Kategorie, P625 Koordinate, P2184 Geschichtsartikel, P571 Gründung, P1249 Ersterwähnung |
| Ereignisse an der Stadt | `ereignisse_an.rq` | P793 signifikantes Ereignis mit Qualifikatoren P585/P580/P582; sonst Datum am Ereignis-Item (P585, P580/P582, P571) |
| Ereignisse in der Stadt | `ereignisse_in.rq` | Items mit P276 Ort, P131 oder P1001 Zuständigkeit = Stadt und P585/P580/P582; ohne Personen (Q5) und ohne wissenschaftliche Konferenzen/Workshops (Q2020153, Q40444998 samt Unterklassen) |
| Bauwerke & Institutionen | `bauwerke.rq` | Items mit P131 = Stadt und P571 Gründung/Bau und/oder P576 Auflösung/Abriss; ohne Personen |
| Zugehörigkeit | `zugehoerigkeit.rq` | P131 und P17 der Stadt, P1376 „Hauptstadt von“ und umgekehrt P36, jeweils mit P580/P582 |
| Bürgermeister | `buergermeister.rq` | P6 der Stadt, oder P39 bei Personen, deren Position P1001 = Stadt hat und Unterklasse von Bürgermeister (Q30185) ist; mit P580/P582 |
| Einwohner | `einwohner.rq` | P1082 mit Stichtag P585 |
| Suche | `suche.rq` | P17 ∈ {Q183 Deutschland, Q40 Österreich} (bester Rang, ohne P582), P31/P279* Q486972 menschliche Siedlung |

Datumswerte kommen immer über den vollen Wertknoten (`psv:`/`pqv:` → `wikibase:timeValue`
und `wikibase:timePrecision`), nie über `wdt:`. Deprecated Statements werden ignoriert, an
Ereignis- und Bauwerk-Items zählt nur der beste Rang. Labels: deutsch, sonst `mul`, sonst
englisch, sonst die QID.

## Datumsgenauigkeit

`to_interval(time, precision)` in `stadtgeschichte/timeline.py`:

| precision | Intervall | Anzeige | Darstellung |
|---|---|---|---|
| 11 Tag (auch 12–14) | der Tag | 3. März 1754 | Punkt |
| 10 Monat | der Monat | März 1754 | Punkt |
| 9 Jahr | 1.1. bis 31.12. | 1754 | Punkt mit Jahr |
| 8 Jahrzehnt | 1750–1759 | 1750er Jahre | Balken, unscharf |
| 7 Jahrhundert | 1701–1800 | 18. Jahrhundert | Balken, unscharf |
| 6 Jahrtausend | 1001–2000 | 2. Jahrtausend | Balken, unscharf |

- **Jahre ≤ 0**: Python-`datetime` wird nicht verwendet. Intern wird mit Jahreszahlen und
  ISO-Strings gerechnet, für vis.js mit Millisekunden seit 1970 (proleptisch gregorianisch).
- **Astronomische Jahreszählung**: Der Query Service liefert Daten nach XSD 1.1, also
  `-0011` = 12 v. Chr. und `0000` = 1 v. Chr. Die JSON-API zählt dagegen ohne Jahr 0
  (`-0100` = 100 v. Chr.). Für JSON-Werte gibt es `to_interval(..., astronomical=False)`.
- **Jahrhundert-Konvention**: Wikibase speichert „18. Jahrhundert“ als `+1800` und zeigt
  `+1701` … `+1800` als 18. Jahrhundert, `+1700` aber als **17.** Jahrhundert (geprüft mit
  `wbparsevalue`/`wbformatvalue`). Die App folgt dem, damit sie dasselbe anzeigt wie
  Wikidata. Werte, die mit `1700` „18. Jh.“ meinen, sind nicht von echten `1700` zu
  unterscheiden. Wer diese Lesart will: `CENTURY_X00_AS_START = True` in `timeline.py`
  (oder `x00_as_start=True` pro Aufruf). Jahre wie `1750` sind in beiden Modi eindeutig.
- Beginn ohne Ende wird bis heute gezeichnet („seit …“). Hat ein Ereignis einen Zeitpunkt
  (P585), aber kein vollständiges Intervall, wird der Zeitpunkt verwendet.

## Technische Entscheidungen

- **Zeitstrahl: `streamlit-vis-timeline`** (vis-timeline), weil die Auswahl zurückgelesen
  werden kann. Der Python-Wrapper `st_timeline()` des Pakets ist nicht nutzbar: Er importiert
  `pkg_resources` (in aktuellen setuptools entfernt) und schreibt bei jedem Aufruf CSS in das
  installierte Paket. Die App ruft deshalb die deklarierte Komponente direkt auf.
  Außerdem bleibt diese vis-Version unsichtbar (`visibility: hidden`), wenn man `start`/`end`
  setzt. Der sichtbare Zeitraum wird daher über `min`/`max` gesteuert.
- **Abfragen ohne `SERVICE wikibase:label`**: Labels kommen über `rdfs:label` mit Fallback
  de → mul → en. So laufen dieselben Abfragen auf WDQS und auf dem QLever-Spiegel, der den
  Label-Service nicht kennt.
- **Ausweich-Endpunkt QLever** (`https://qlever.dev/api/wikidata`): Bei 429/503 wird ein
  `Retry-After` bis 15 s abgewartet und genau einmal wiederholt. Ist die Sperre länger, wird
  WDQS bis zu ihrem Ablauf nicht mehr gefragt und QLever übernimmt. Dasselbe gilt bei
  Timeout (60 s) und Serverfehlern. Abschaltbar mit `fallback_endpoints = []`. Hintergrund:
  Während der Entwicklung (29.11.2026) war WDQS im Ausfall-Modus („Aggressively
  rate-limiting to 1 req / min“, `Retry-After: 1000`).
- **Abfrageform für Blazegraph (WDQS)**: Konstanten direkt in jedem `UNION`-Zweig statt
  `BIND` vorab, Rang-Filter innerhalb der Zweige, eigene `OPTIONAL`s statt `UNION` in
  `OPTIONAL`. Sonst wertet Blazegraph Teile ungebunden über ganz Wikidata aus (Timeouts, 504).

## Bekannte Lücken

Daten (Stand 29.11.2026, siehe „Datenlage“ in der App):

- Für **Wolfenbüttel** fehlen in Wikidata Ersterwähnung (P1249), Gründung (P571),
  signifikante Ereignisse (P793) und ein Geschichtsartikel (P2184). Der Link „Mehr zur
  Geschichte“ zeigt deshalb auf den Abschnitt *Geschichte* im Stadtartikel.
- **Residenz bis 1753**: P1376 und P36 zwischen Wolfenbüttel und dem Fürstentum
  Braunschweig-Wolfenbüttel haben kein Datum und erscheinen nicht.
- **Lessing** ist nur über P485 („Archiv bei“ Herzog August Bibliothek) verknüpft, ohne
  Datum. Personen sind ohnehin keine eigene Kategorie.
- **Einwohnerzahlen** gibt es meist nur für die letzten Jahre (Wolfenbüttel 2013–2025).
- **Bürgermeister** sind lückenhaft (Wolfenbüttel: einer mit Datum).
- Kleinere Orte (Steyr, Hallstatt) haben meist keine datierte Zugehörigkeit.

Abfragen und Darstellung:

- Nur Items mit P131 bzw. P276 **direkt** = Stadt; Items in Ortsteilen fehlen.
- `LIMIT 300` je Abfrage: Bei Großstädten ist die Auswahl unvollständig und zufällig.
- „Bauwerke & Institutionen“ enthält alles mit P131 und P571, also auch Vereine,
  Kunstwerke oder Kirchenausstattung.
- Große Städte brauchen beim ersten Aufruf auf WDQS bis zu ~30 s pro Abfrage, danach
  greift der Cache. Über QLever sind die Abfragen mit `wikibase:BestRank` langsamer
  (~10 s), aber stabil.
- Achse des Zeitstrahls: Jahre v. Chr. erscheinen astronomisch (`-500`), Monatsnamen
  englisch (moment.js ohne deutsche Locale im Paket). Tooltips und Tabelle sind deutsch.
- Im dunklen Streamlit-Theme bleibt der Zeitstrahl hell (eigenes iframe).

## Spätere Erweiterung: Bilder

Historische Bilder aus Europeana, der Deutschen Digitalen Bibliothek und Wikimedia Commons
lassen sich als weitere Spur ergänzen: in `timeline.GROUPS` eine Gruppe `"bilder"` anlegen,
eine Quelle schreiben, die `Entry`-Objekte (mit `make_entry`, Jahrzehnt/Jahrhundert als
`DateValue`) liefert, und sie in `wikidata.build_timeline` bzw. der App neben die
SPARQL-Kategorien hängen. Lizenz und Quelle gehören dann in `description` bzw. ein eigenes
Feld. Der TimelineJS-Export kann die Grundlage für eine statische Seite sein.

## Lizenz

Code: Apache-2.0 (siehe `LICENSE`). Daten: Wikidata (CC0), Texte: Wikipedia (CC BY-SA),
Bilder: Wikimedia Commons (Lizenz je Datei).
