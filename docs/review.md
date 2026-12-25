# Review Stadtgeschichte-App (Phase 0 und 1)

Stand: 06.12.2026, Branch `review/phase0-1`, Basis `0912dd7` („in Stufen nachladen“).
Messungen von einem Linux-Rechner (Python 3.14.9, Streamlit 1.67.0) gegen die öffentlichen
Endpunkte. Die Live-App unter https://stadtgeschichte.streamlit.app/ war **nicht erreichbar**:
Sie leitet auf die Streamlit-Anmeldung um (`share.streamlit.io/-/auth/app`), ist also privat
oder verlangt Login. Ein Vergleich mit der Live-App fehlt deshalb.

---

## 1. Bestandsaufnahme

### Was die App heute kann

Die App ist deutlich weiter als der Auftrag annimmt. Vorhanden und funktionsfähig:

- Stadtsuche (`wbsearchentities` + SPARQL-Filter auf Siedlungen in DE/AT/TR), QID direkt,
  teilbarer Link `?qid=…&lang=…`.
- Zeitstrahl mit **streamlit-vis-timeline**, Auswahl wird zurückgelesen; Spuren Einwohner
  (Kurve im Zeitstrahl), Vorgängersiedlungen, Zugehörigkeit (P131/P17/P1376/P36 mit
  P580/P582), Bürgermeister, Personen, Ereignisse (P793 + P276/P131/P1001), Sport, Bauwerke
  (P571/P576).
- Datumsgenauigkeit durchgängig (`to_interval`, `precision` 6–14), unscharfe Daten als
  Intervall, gestrichelt dargestellt; Jahre ≤ 0 korrekt (eigene Kalenderrechnung).
- Kopf mit Stadtbild (P18), Beschreibung, Links Wikipedia/Wikidata/Commons-Kategorie (P373)/OSM
  (P625), „Mehr zur Geschichte“ (P2184, sonst Abschnitt im Stadtartikel), Ersterwähnung
  (P1249) und Gründung (P571) als Einträge.
- Fachgebiets-Färbung (`felder.py`: Wissenschaft, Politik, Religion, Kunst & Sport) über
  P106/P31 + P279\* in **einer** Abfrage für alle Items.
- Europeana/DDB nur als **Links** (direkt über P7704/P13049/P13081, sonst Volltextsuche).
- Paralleles Laden in Stufen (`loader.py`): max. 3 Abfragen je Stadt, 5 gesamt (WDQS-Limit),
  Retry-After bis 15 s, Ausweichen auf QLever, Fehler pro Kategorie als Warnung statt Absturz.
- Drei Sprachen (de/en/tr), Handy-Ansicht, Tabelle mit Zeilenauswahl, TimelineJS-Export,
  „Datenlage“-Übersicht.
- 373 Offline-Tests gegen gespeicherte Wikidata-Antworten (37 Fixtures).

### Abweichungen von der Zielarchitektur im Auftrag

| Auftrag | Ist-Zustand | Bewertung |
|---|---|---|
| Paket `glamsync/` | Paket heißt `stadtgeschichte/` | Umbenennen bringt nur Churn. **Vorschlag: Name behalten.** |
| `glamsync/timeline.py`: QID rein, Ereignisse/Epochen/Bilder raus | Abholen in `wikidata.py` (`get_timeline`/`build_timeline`) + `loader.py`; `timeline.py` = Datenmodell **plus** vis.js-Darstellung (HTML/CSS) | Datenschicht ist Streamlit-frei ✔, aber `timeline.py` mischt Modell und Darstellung (Z. 639–987). |
| `glamsync/sources/europeana.py`, `ddb.py` | gibt es nicht; keine Bilder außer P18 | Bilder-Spur ist im README nur als „spätere Erweiterung“ skizziert. |
| `CachedClient` | gibt es nicht. HTTP: `WikidataClient` (requests, ohne Cache); Cache: `QueryCache` im Prozess (Futures, TTL 24 h) + `st.cache_data` nur für die Suche | Kein Datei-Cache, nichts überlebt einen Neustart auf Streamlit Cloud. |
| API-Keys in `st.secrets` | `.streamlit/secrets.toml` ist in `.gitignore` ✔, Vorlage vorhanden ✔. Lokal **keine** `secrets.toml` → User-Agent mit Platzhalter `example.org` | DDB und Europeana brauchen Keys (siehe 1.4). |

### 1.3 Baseline-Messung (`scripts/benchmark.py`)

Das Skript misst ohne Streamlit: (1) jede Quelle einzeln und seriell, (2) den Ladeablauf wie
in der App (paralleler `LoadJob`, kalt), (3) denselben Ablauf warm (In-Prozess-Cache).
Requests und Bytes zählt eine eigene `requests.Session`.

**Ladeablauf wie in der App** (Zeit bis zur Stufe „Zeitstrahl sichtbar“ / bis komplett):

| Stadt | Lauf | bis Zeitstrahl | bis komplett | Requests | KiB | Einträge | Fehler |
|---|---|---:|---:|---:|---:|---:|---|
| Wolfenbüttel Q4122 | kalt (nach seriellem Lauf) | 8,2 s | 38,3 s | 12 | 407 | 154 | 0 |
| Wolfenbüttel Q4122 | kalt, in der App (`AppTest`) | 22,2 s | – | – | – | – | 0 |
| Braunschweig Q2773 | kalt, 1. Lauf | **64,0 s** | **124,1 s** | 10 | 864 | 411 | felder |
| Braunschweig Q2773 | kalt, 2. Lauf | 20,8 s | 116,2 s | 11 | 762 | 411 | felder (QLever 429, WDQS abgebrochen) |
| Braunschweig Q2773 | kalt, 3. Lauf | 23,8 s | 28,8 s | 10 | 865 | 411 | 0 |
| Steyr Q260320 | kalt, 1. Lauf | 20,0 s | 118,8 s | 14 | 206 | 144 | bauwerke_bezirke, felder |
| Steyr Q260320 | kalt, 2. Lauf | **60,3 s** | 118,7 s | 11 | 680 | **45** | **personen (WDQS-Timeout 60 s, QLever 429)**, bauwerke_bezirke |
| alle | warm | 0,00 s | 0,00 s | 0 | 0 | wie kalt | Fehler bleiben 60 s gecacht |

`build_timeline` + `vis_items` (reine Rechenzeit): 2–20 ms. Ein Wiederholungslauf der App
(Streamlit-Skript) dauert warm 0,04 s. **Die Zeit geht vollständig ins Netz.**

**Je Quelle, seriell, kalt** (Auszug; volle Tabellen mit `scripts/benchmark.py Q… --optional`):

| Quelle | Wolfenbüttel | Braunschweig | Zeilen WF / BS | KiB WF / BS | Endpunkt |
|---|---:|---:|---:|---:|---|
| stammdaten | 5,2 s | 2,8 s | 6 / 8 | 3 / 4 | WDQS |
| zugehoerigkeit | 2,1 s | 1,1 s | 8 / 20 | 9 / 25 | WDQS |
| **personen** | **43,6 s** | 11,2 s | 131 / 125 | 213 / 203 | WDQS |
| ereignisse_an | 2,3 s | 1,8 s | 0 / 1 | 0 / 1 | WDQS |
| **ereignisse_in** | **24,1 s** | 3,4 s | 11 / 42 | 11 / 46 | WDQS |
| bauwerke | 2,8 s | 8,8 s | 63 / 405 | 68 / **427** | WDQS |
| einwohner | 0,5 s | **15,0 s** | 51 / 57 | 31 / 34 | WDQS |
| buergermeister (optional) | 10,8 s | 11,8 s | 2 / 19 | 2 / 26 | WDQS |
| sport (optional) | 2,5 s | 1,8 s | 1 / 80 | 2 / 124 | WDQS |
| serien | 2,6 s | 7,2 s | 1 / 16 | 1 / 6 | WDQS |
| bezirke | 0,4 s | – | 10 / – | 1 / – | QLever |
| bauwerke_bezirke | 11,1 s (0 Treffer) | – | 0 / – | 0 / – | QLever |
| vorgaenger | 0,7 s | 1,0 s | 0 / 0 | 0 / 0 | WDQS |
| **sportler** | 2,2 s | **43,4 s** | 8 / 13 | 4 / 7 | WDQS |
| felder | 0,2 s | 5,8 s | 364 / 637 | 66 / 122 | QLever |
| **Summe seriell** | **110,8 s** | **115,0 s** | | 0,40 / 1,00 MiB | |

Probe gegen QLever direkt: `personen` für Steyr 26,5 s; danach drosselte QLever mit
`Retry-After: 62 s`. QLever ist also kein verlässlicher schneller Ausweg.

**Lesart:**

1. Dieselbe Abfrage schwankt um den Faktor 4–20 (personen WF 43,6 s vs. ~8 s im Folgelauf;
   einwohner BS 15 s vs. WF 0,5 s bei gleicher Größe). Die Last auf WDQS bestimmt die Zeit,
   nicht die Datenmenge.
2. Die erste Stufe wartet auf die **langsamsten** Abfragen (`personen`, `ereignisse_in`).
3. **Ziel „Zeitstrahl < 3 s kalt“ ist mit Live-Abfragen an WDQS nicht erreichbar.** Es geht
   nur mit vorab gespeicherten Daten (Snapshots, Datei-Cache) und einer ersten Stufe, die
   nur schnelle Abfragen enthält. Das Ziel „warm < 0,5 s“ ist schon erfüllt (0,04 s), aber
   nur bis zum nächsten Neustart des Prozesses.

### 1.4 Probeaufrufe für Phase 2

| API | Ergebnis |
|---|---|
| Europeana Search API ohne Key | HTTP 401. Mit Demo-Key `api2demo`: 32.807 Treffer für „Wolfenbüttel“; Facette RIGHTS: **27.203 (83 %) In Copyright**, 1.613 CC BY 4.0, 806 CC BY-SA 3.0, 487 PD-Mark … → ohne Rechtefilter wäre das Bildraster überwiegend nicht nachnutzbar. |
| DDB API ohne Key | HTTP 403 „NotAuthorizedException“ → **API-Key nötig**. |
| Wikipedia `list=geosearch` (de) um Wolfenbüttel | 800 m: 30 · 2,5 km: 58 · 5 km: 89 · 10 km: 264 Artikel → die Regel „mindestens 25“ ist schon beim kleinsten Radius erfüllt. |
| Wikipedia REST `page/summary` | 200 in 0,27 s. |

### 1.5 Tests

`pytest`: **373 passed in 0,36 s**. Gut abgedeckt: Datumsintervalle, Parser, i18n,
Bürgermeister-Zusammenführung, Serien, Bezirke, Vorgänger, HTTP-Client (Retry-After, Ausweichen).
Nicht abgedeckt: Loader bei Fehlern/Abbruch, App-Durchlauf (`AppTest`), Darstellung der Auswahl.

---

## 2. Befunde

Aufwand: **S** < 2 h · **M** 2–6 h · **L** > 6 h.

### 2.1 Hoch

| # | Bereich | Datei:Zeile | Problem | Vorschlag | Aufwand |
|---|---|---|---|---|---|
| H1 | Performance | `loader.py:48`, `app.py:201-209` | Die erste Stufe wartet auf `personen` und `ereignisse_in` (bis 44 s bzw. 24 s, Timeout bei 60 s). Bis dahin zeigt die Seite **nur einen Fortschrittsbalken**, auch den Kopf nicht, obwohl die Stammdaten nach 1–5 s da sind. | Kopf sofort nach `stammdaten` rendern; erste Stufe = schnelle Abfragen (stammdaten, zugehoerigkeit, ereignisse_an, einwohner, bauwerke); Personen und Ereignisse kommen per Fragment nach. | M |
| H2 | Performance | — (fehlt) | Cache nur im Prozess (`loader.py:60-92`). Auf Streamlit Cloud ist nach jedem Neustart/Schlafen alles kalt (20–120 s). | (a) Datei-Cache (SQLite, nur stdlib) unter dem HTTP-Client, TTL 24 h Wikidata, 7 Tage Bilder; (b) Snapshots (rohe SPARQL-Antworten als JSON) für die Beispielstädte im Repo, per Skript erneuerbar, Anzeige sofort, Aktualisierung im Hintergrund. | M+M |
| H3 | Performance | `queries/personen.rq:277-283`, `queries/ereignisse_in.rq:211-218`, `queries/sportler.rq:348-351` | Die drei langsamsten Abfragen. `personen`: 4er-UNION + `wikibase:sitelinks` + GROUP BY/ORDER BY über alle Personen der Stadt. `ereignisse_in`: zwei `MINUS { wdt:P31/wdt:P279* … }`. `sportler`: `P279*` je Beruf in `FILTER EXISTS`/`BIND(EXISTS…)` (Braunschweig 43 s). | Klassenmengen (Unterklassen von Q2020153, Q40444998, Q2066131, Q50995749) **einmal** abfragen und 30 Tage cachen, dann `VALUES`/`FILTER IN` statt `P279*`. `personen` zweistufig: IDs + Sitelinks schlank, Details per `VALUES`. Jede Änderung mit dem Benchmark belegen. | M |
| H4 | Wartbarkeit | `app.py:147-148` | `st.components.v1.html` ist laut Streamlit „removed after 2026-06-01“, der Termin ist vorbei. Da `requirements.txt` Streamlit nach oben offen lässt, kann ein Neuaufbau auf Streamlit Cloud die App jederzeit brechen. | `st.iframe(…)` (gleiche Herkunft, also gleiches Verhalten) und Obergrenze `streamlit<2`; `declare_component` (Zeitstrahl) ist nicht betroffen. | S |
| H5 | Inhalt | `app.py:445-450`, `timeline.py:497-511` | Beim Stadtbild steht „Lizenz siehe Dateiseite“: Lizenz und Urheber fehlen, obwohl der Auftrag sie bei **jedem** Bild verlangt. | Commons `imageinfo` + `extmetadata` (LicenseShortName, LicenseUrl, Artist) einmal je Datei, gecacht; als Badge anzeigen. Wird ohnehin für das Bildraster gebraucht. | S |
| H6 | Inhalt / UX | — (fehlt) | Keine Bilder zu Zeiträumen, keine Kurztexte. Die Detailkarte zeigt nur die Wikidata-Beschreibung (`app.py:752-768`). | Siehe Plan A (Bildraster, Wikipedia-Zusammenfassung). | L |

### 2.2 Mittel

| # | Bereich | Datei:Zeile | Problem | Vorschlag | Aufwand |
|---|---|---|---|---|---|
| M1 | UX | `app.py:326`, `app.py:466-510` | In der URL stehen nur `qid` und `lang`. Zeitraum, Kategorien, (künftig) Segmente und Tab sind nicht teilbar. | `?von=1500&bis=1800&seg=religion,architektur&tab=bilder` über `st.query_params`, beim Laden einlesen. | M |
| M2 | UX | `app.py:460-519` | Sidebar überladen: Handy-Schalter, 5–7 Kategorien, Einwohner, Wikipedia-Filter, Vorgänger, Personen-Regler, Bauwerke kompakt, Zeitraum, Endpunkt, „Daten neu laden“, Version. | Sidebar: Segmente, Zeitraum, Kategorien. Darstellungsoptionen (kompakt, Personenzahl, Handy) in ein „Darstellung“-Popover; Technik in „Diagnose“ (`?debug=1`). | M |
| M3 | UX | `app.py:619-633` | Fünfzeilige Bedienhilfe als Fließtext unter dem Zeitstrahl. | Kurze Legende (Symbole) + Popover „Bedienung“. | S |
| M4 | UX | `app.py:544-833` | Alles untereinander: Zeitstrahl, Details, Tabelle, Datenlage. Der Platz für Karte und Bilder fehlt. | `st.tabs`: Zeitleiste · Karte · Bilder · Tabelle (Datenlage in Diagnose). Detailkarte rechts neben bzw. unter dem Zeitstrahl. | M |
| M5 | UX | `app.py:409-411` | Fehlertexte sind technisch („QLever-Spiegel … HTTP 429, Retry-After 4 s; Wikidata Query Service: Netzwerkfehler: ChunkedEncodingError“). | Nutzertext („Personen konnten gerade nicht geladen werden – Wikidata ist ausgelastet“) + Knopf „erneut versuchen“; Rohtext nur in Diagnose. | S |
| M6 | UX / Last | `app.py:515-518` | „Daten neu laden“ leert für **alle** Besucher den gesamten Cache und löst bis zu 15 Abfragen je Stadt aus. | Nur mit `?debug=1`; besser nur die aktuelle Stadt neu laden. | S |
| M7 | UX | `app.py:420-444` | Kennzahlen (Ersterwähnung, Gründung, Einwohner aktuell) stehen nur als Einträge im Zeitstrahl. | `st.metric`-Zeile im Kopf. | S |
| M8 | Performance | `loader.py:77`, `wikidata.py:263-284` | Cache-Schlüssel enthält die Sprache; ein Sprachwechsel fragt **alles** neu ab, obwohl die Abfragen ohnehin de/en/tr-Labels holen (nur die COALESCE-Reihenfolge ist anders). | Alle Label-Varianten ausgeben, Auswahl in Python → ein Cache-Eintrag für alle Sprachen. | M |
| M9 | Performance | `wikidata.py:1046`, Messung | Bezirkssuche läuft gerade bei Kleinstädten (< 200 Bauwerke): Wolfenbüttel 11 s für 0 Treffer, Steyr Timeout/429. | Nur, wenn `bezirke` mindestens einen Bezirk mit Teilen liefert, oder ganz auf Anfrage. | S |
| M10 | Performance | `loader.py:57`, Messung | QLever drosselt nach wenigen Abfragen (Retry-After bis 62 s). `felder` und Bezirke gehen bevorzugt dorthin und fallen dann auf WDQS zurück, das abbricht (ChunkedEncodingError). | Fehler eines Folgeschritts nicht dem Nutzer zeigen (Farben fehlen nur); Ausweichen mit Pause statt sofortigem Zweitversuch. | S |
| M11 | Code | `wikidata.py:1250-1310` vs. `loader.py:161-224` | Die Abhängigkeiten der Abfragen (Serien → Sport, Bezirke → Bauwerke, Vorgänger …) sind **zweimal** implementiert; `get_timeline` nutzt nur noch ein Test. | Ablaufplan einmal als Daten (Schritt → Voraussetzungen) beschreiben; `get_timeline` als dünner synchroner Wrapper um den Loader. | M |
| M12 | Code | `timeline.py:639-987` | vis.js-HTML/CSS im Datenmodell. | Nach `stadtgeschichte/vis.py` verschieben (rein mechanisch, Tests bleiben). | S |
| M13 | Inhalt | `wikidata.py:109`, lokal | Ohne `secrets.toml` geht der Platzhalter `https://example.org/…` als Kontakt in den User-Agent; das verletzt die Wikimedia-Richtlinie sinngemäß. | Beim Start warnen (Log), wenn `contact` der Platzhalter ist; auf Streamlit Cloud prüfen, dass `[wikidata] contact` gesetzt ist. | S |
| M14 | Inhalt | `felder.py` | Die Fachgebiete sind schon eine Segment-Zuordnung (4 Gebiete). Ein zweites, paralleles `segments.py` wäre doppelt. | `segments.py` als Verallgemeinerung von `felder.py` (siehe Plan B); Farben bleiben bei wenigen Obergruppen. | — (Plan B) |

### 2.3 Niedrig

| # | Bereich | Datei:Zeile | Problem | Vorschlag | Aufwand |
|---|---|---|---|---|---|
| N1 | Code | `loader.py:172-183` | Wirft `submit` (z. B. Pool beim Prozessende heruntergefahren, beobachtet im `AppTest`), endet `_run` ohne Fehlereintrag; der Job gilt als **fertig ohne Fehler** und bliebe 24 h gecacht. | Ausnahme in `_errors` eintragen. | S |
| N2 | Code | `app.py:182-192` vs. `app.py:399-406` | Zwei Titelzuordnungen für Abfragenamen. | Eine Funktion. | S |
| N3 | Code | `queries/*.rq` | Label-/Beschreibungs-/Wikipedia-/Archiv-Blöcke in 10 Dateien kopiert. | `{labels:item}`-Bausteine in `load_query`. | S |
| N4 | Wartbarkeit | `requirements.txt` | `pytest` gehört nicht in die Cloud-Installation; keine Obergrenzen. Python-Version für Streamlit Cloud ist nirgends festgehalten (lokal 3.14). | `requirements-dev.txt`; Obergrenzen der Hauptversionen; Python-Version in README/Cloud-Einstellungen. | S |
| N5 | UX | `.streamlit/config.toml` | Nur `base = "light"`. | Primärfarbe, Schrift, Rahmenradius passend zu den Spurfarben. | S |
| N6 | Performance | `timeline.py:503` | Stadtbild immer 800 px breit, auch auf dem Handy (zugeklappt, aber geladen beim Öffnen). | 480 px auf dem Handy. | S |
| N7 | Inhalt | `wikidata.py:351-388` | Europeana-/DDB-Suchlinks auch für Einträge, bei denen dort fast nichts zu finden ist; Ereignisse haben gar keine. | Mit den echten APIs Trefferzahlen holen und nur verlinken, wenn > 0 (Plan A/B). | — |

### 2.4 Inhalt und Verlinkung – Abgleich mit dem Auftrag

| Gewünscht | Stand |
|---|---|
| P2184 „Geschichte von …“ | ✔ verlinkt, Rückfall auf Abschnitt *Geschichte* |
| P1249 Ersterwähnung, P571 Gründung | ✔ als Einträge; fehlt im Kopf (M7) |
| P373 Commons-Kategorie | ✔ nur als Link; nicht als Bildquelle genutzt |
| Wikipedia-Kurzbeschreibung | ✘ nur Wikidata-Beschreibung (H6) |
| Bilder DDB/Europeana/Commons mit Lizenz | ✘ (H5, H6) |
| Wikidata-/Wikipedia-Links je Eintrag | ✔ |
| Europeana/DDB je Eintrag | teilweise: direkte IDs selten, sonst Suchlinks |
| P1435 Denkmalstatus (für „Architektur & Denkmäler“) | ✘ – nützlich für die Segmente |

### 2.5 Localpedia („In der Nähe / Stadtspaziergang“)

Machbar ohne neue Abhängigkeit: `pydeck` wird mit Streamlit installiert, `st.pydeck_chart`
kann Auswahl zurückmelden. Ein Aufruf `generator=geosearch&prop=pageprops|coordinates|description`
liefert Artikel, Koordinaten und QIDs auf einmal; eine SPARQL-Abfrage mit `VALUES` holt
P571/P576/P585 dazu. **Browser-Standort:** Streamlit kann ihn nur über eine Zusatzkomponente
abfragen. Ich empfehle, ihn wegzulassen und nur Stadtkoordinate oder einen eingegebenen Ort
zu nutzen. Dann wird kein Standort übertragen, und es gibt auch keine Einwilligung zu verwalten.
**Empfehlung: Minimalversion** als eigener Tab (Radius 10/30/60 min, mindestens 25 Treffer,
Liste nach Entfernung, Karte gefärbt nach Epoche, Jahresregler „Was stand hier um …?“), ohne
Ortswechsel per Klick in der Karte.

---

## 3. Plan für Phase 2

Jeder Schritt einzeln lauffähig, mit Tests und Benchmark, ein Thema pro Commit.

| Schritt | Inhalt | Befunde | Aufwand |
|---|---|---|---|
| **S1 Absichern** | `st.iframe` statt `components.v1.html`; Versionsgrenzen, `requirements-dev.txt`; „Daten neu laden“ nur mit `?debug=1`; Loader-Fehler (N1); UA-Warnung | H4, M6, N1, N4, M13 | S |
| **S2 HTTP-Schicht** | `stadtgeschichte/http.py`: `CachedClient` (requests-Session, SQLite-Datei-Cache mit TTL, Obergrenze je Host, Retry-After, User-Agent, Keys nie im Log). `WikidataClient` baut darauf auf. Diagnose je Quelle (Dauer, Treffer, Cache-Status). | H2a | M |
| **S3 Schneller erster Eindruck** | Kopf sofort; neue erste Stufe nur mit schnellen Abfragen; `st.fragment` für Nachgeladenes; Snapshots der Beispielstädte (`scripts/build_snapshots.py`); Klassenmengen statt `P279*`; `personen` zweistufig; Bezirkssuche einschränken; ein Cache für alle Sprachen | H1, H2b, H3, M8, M9, M10 | L |
| **S4 Layout** | Tabs Zeitleiste/Karte/Bilder/Tabelle; Kennzahlen im Kopf; Detailkarte mit Wikipedia-Zusammenfassung (REST `page/summary`, de vor en) und Bild; nutzerfreundliche Fehlertexte; Sidebar entschlacken; URL-Zustand; Theme; `?debug=1`-Diagnose | M1–M5, M7, N5, H6 (Text) | L |
| **S5 Segmente** | `segments.py` (verallgemeinert `felder.py`): Wikidata-Klassen (QIDs per API geprüft, inkl. P1435), DDB-Sparten, Europeana `TYPE`/`PROVIDER`/`DATA_PROVIDER` – Facettenwerte **live** abgefragt; Mehrfachauswahl mit Trefferzahlen, in der URL; wirkt auf Zeitleiste, Karte, Bilder, Tabelle; „Sonstiges“ | M14 | M–L |
| **S6 Bilder** | `sources/commons.py` (P18 + P373-Kategorie, `extmetadata`, kein Key), `sources/europeana.py`, `sources/ddb.py` (Keys aus `st.secrets`), Zuordnung zu Jahrzehnt/Jahrhundert, gezielte Suche „Ereignis + Ort“, Dedup nach Objekt-ID/Bild-URL, nur Thumbnails, 24 je Seite, Lizenz-Badge + Datengeber + Link; lädt erst bei offenem Tab oder gewähltem Zeitraum | H5, H6, N7 | L |
| **S7 In der Nähe** | Minimalversion wie 2.5 | — | M |
| **S8 Abschluss** | Benchmark vorher/nachher hier ergänzen, Tests (Segmente, Dedup, Intervalle, Geosuche offline), README, Cloud-Check | — | M |

**Zeitstrahl-Komponente:** `streamlit-vis-timeline` behalten. Sie liefert die Auswahl zurück,
die App hat viel darauf aufgebaut (Einwohnerkurve im Zeitstrahl, Bauwerk-Pfeile,
Fachgebietsfarben, Handy-Ansicht), und Plotly kann weder gestapelte Balken mit
Beschriftung noch Zoom ohne Neuaufbau gleich gut. Grenze: Die Komponente meldet nur den
angeklickten Eintrag, nicht den sichtbaren Ausschnitt. „Zeitraum wählen“ heißt deshalb:
Klick auf eine Epoche (Zugehörigkeit), einen Balken oder den Zeitraum-Regler.

### Entscheidungen (06.12.2026)

Alle Empfehlungen übernommen: Paketname `stadtgeschichte/` bleibt; Datei-Cache (SQLite) und
Snapshots der Beispielstädte; Europeana standardmäßig nur nachnutzbare Objekte; Segmente als
Filter, Farben bei 4–5 Obergruppen; kein Browser-Standort; Zielwerte wie unter 6. API-Keys für
Europeana/DDB: noch offen, Bildraster startet mit Commons.

### Umsetzungsstand

| Schritt | Stand | Commits |
|---|---|---|
| S1 Absichern | ✔ H4 (`st.iframe`, Versionsgrenzen), M6 (Neu laden nur `?debug=1`), N1 (Loader), M13 (UA-Warnung), N4 (`requirements-dev.txt`, README). Neu: `tests/test_app.py` (App offline per `AppTest`). 378 Tests grün. | `b9f15f0` … |
| S2 HTTP-Schicht | ✔ `stadtgeschichte/http.py`: `FileCache` (SQLite, TTL, 30 Tage Notreserve, Größenlimit), `CachedClient` (Drosselung je Host, Retry-After mit Host-Sperre, Protokoll, Keys geschwärzt, nie Query-Parameter im Log). `WikidataClient` baut darauf auf; SPARQL-Cache je Abfragetext, endpunktunabhängig. Diagnose je Abfrage im Loader, Bereich „Diagnose“ mit `?debug=1`. Tests laufen nachweislich ohne Netz (`tests/conftest.py`). 407 Tests grün. | siehe `git log` |
| S3 Schneller erster Eindruck | ✔ (ohne M8, s. u.) **Stufen** neu: Zeitstrahl nach vier schnellen Abfragen (Geduld 3 s statt 10 s), dann Hauptstufe, Folgeabfragen zuletzt; (H1); Folgefehler nur als Hinweis (M10). **Fachgebiete/Sportler** ohne `P279*` je Item: direkte Klassen, dann Oberklassen je Klasse (30 Tage gecacht, Häppchen zu 25) (H3). **Personen** zweistufig: Auswahl, dann Details per `VALUES` (Wolfenbüttel 8 s statt 60-s-Timeout) (H3). **Bezirkssuche** nur ab 100 000 Einwohnern (M9). **Veraltet sofort zeigen**, im Hintergrund erneuern; **Snapshots** der vier Beispielstädte (`scripts/build_snapshots.py`, zusammen ~300 KiB) (H2b). 419 Tests grün. | `48c5127`, `627fc4e`, `6313fe2`, … |
| Zwischenschritt (Wunsch 06.12.) | ✔ **Dänemark, Frankreich, Italien** suchbar; Suche akzeptiert Gemeinden in Italien/Frankreich (in Wikidata nicht unter „Siedlung“). Landessprache per Folgeabfrage `lokal` statt in allen Abfragen (die OPTIONAL-Variante bremste jede Stadt, gemessen). **Europeana-Key** lokal in `secrets.toml`, Keys werden geschwärzt, Diagnose zeigt nur „hinterlegt/fehlt“. 435 Tests grün. | `808bbf0`, `f0bb43e`, `fe52737` |
| S4 Layout | ✔ **Fehler** in Alltagssprache mit „Erneut versuchen“ (nur fehlende Abfragen neu), Rohtext nur in der Diagnose (M5, N2). **Kennzahlen** im Kopf (M7). **Ansichten** Zeitstrahl · Karte · Tabelle als Umschalter mit `?ansicht=` (statt `st.tabs`, damit die Karte ihre Koordinaten erst beim Öffnen holt; Bilder-Reiter folgt mit S6) (M4). **Karte**: P625 per VALUES-Abfrage auf Abruf, Ausreißer > 50 km weg, Klick = Details. **Detailkarte** mit Wikipedia-Zusammenfassung und Artikelbild; **Bilder nur mit Lizenz**, Urheber und Dateiseite, auch das Stadtbild (H5, H6 Text, N6). **Sidebar** nur Filter, Darstellung/Bedienung als Popover (M2, M3), Zeitraum `?von=&bis=` (M1 teils; Kategorien/Segmente folgen mit S5), Theme (N5). 480 Tests grün. Darstellung nicht im Browser geprüft (hier kein Browser); App startet, AppTest deckt alle Ansichten ab. | `a653bda` … `ec0c731` |
| S5 Segmente | ✔ **`segments.py`**: elf Themen (Architektur & Denkmäler, Archive, Bibliotheken, Museen & Kunst, Medien, Politik, Religion, Wirtschaft, Bildung, Sport, Sonstiges), alle QIDs per `wbgetentities` geprüft. Wikidata: Berufe/Typen über dieselbe Oberklassen-Abfrage wie die Fachgebiete (keine zusätzliche Abfrage), **P1435** (Denkmalstatus) in `item_klassen.rq`; feste Themen je Spur. Europeana: `DATA_PROVIDER`/`PROVIDER`/`TYPE`, Werte per Probeaufruf (Namen kommen englisch); allgemeine Aggregatoren (DDB, Europeana) zählen nicht als Thema. **DDB** ohne Key nicht prüfbar, daher noch keine Sparten-Codes. **Filter** in der Sidebar: Mehrfachauswahl mit Trefferzahl, `?themen=`, gilt für Zeitstrahl, Karte, Tabelle, Export; Tabelle und Detailkarte zeigen die Themen (M14, M1 teils). Farben bleiben bei 4 Fachgebieten (Entscheidung 5). Wolfenbüttel live: 143 Einträge, „Sonstiges“ nur 13. Kosten: der erste Abruf der Oberklassen dauert wegen der größeren Wurzelliste länger (Wolfenbüttel 44 s bei gedrosseltem WDQS, läuft im Hintergrund nach der ersten Ansicht, danach 30 Tage gecacht); Snapshots neu gebaut. 519 Tests grün. | `cff035f`, `d107bcc`, … |
| S6 Bilder | ✔ **`sources/`** mit einheitlicher Form (`Picture`, `Page`): **Europeana** (`reusability=open`, Key nur als Header `X-Api-Key`; `guid` enthält den Key als Tracking-Parameter, deshalb werden Antworten vor dem Cachen auf die angezeigten Felder reduziert), **DDB** (Suchindex der API 2.0, laut OpenAPI **ohne Key**; Sparten `sec_01`–`sec_07`, Lizenz-URLs, Zeitkodierung `begin_time` = `toordinal()+1` und IIIF-Vorschau per Probeaufruf geprüft), **Commons** (P18 der Einträge per `bilder.rq`, Lizenzen gebündelt per `imageinfo`, 50 je Anfrage). Nur PD, CC0, CC BY, CC BY-SA. **Ansicht Bilder**: gemischtes Raster mit Quell- und Lizenz-Badge, Datengeber, Jahr, „Zum Objekt ↗“; 24 je Seite, „Mehr laden“ als `st.fragment`; Suche erst bei offener Ansicht; Zeitraum aus der Sidebar, mit gewähltem Eintrag gezielt (Epoche mit Zeitraum, Person nach Name, Bauwerk/Ereignis nach Name + Stadt), Knopf „Bilder dazu“ in der Detailkarte (Plan A). **Themen** filtern serverseitig (Datengeber bzw. Sparten), Trefferzahlen je Thema aus den Facetten (M14, N7 teils). Wolfenbüttel live: Europeana 1.231 Bilder (1700–1799: 87), DDB 40.684, je < 0,5 s (DDB mit Zeitraum 3,6 s). Nicht umgesetzt: Commons-Kategorie (P373) als Quelle, weil `DateTimeOriginal` dort meist das Aufnahmedatum ist, nicht das dargestellte. 560 Tests grün. | `407357b`, `e73d746` |
| S7 In der Nähe | ✔ Minimalversion wie in 2.5 empfohlen, aber mit Plotly-Karte statt pydeck (wie die Karte aus S4, keine weitere Komponente). `naehe.py`: ein Aufruf `generator=geosearch` (10 km, Limit 500) mit Entfernung, QID und Beschreibung, Jahre per `naehe_daten.rq`; Fußweg 10/30/60 min, mindestens die 25 nächsten; Karte nach Epoche gefärbt, Liste nach Entfernung, Klick zeigt die Wikipedia-Zusammenfassung; **„Was stand hier um …?“** mit Jahresregler. **Datenschutz:** kein Browser-Standort (Entscheidung 6); ein anderer Mittelpunkt wird in Wikipedia gesucht und bleibt in der Sitzung, nie in der URL (per Test geprüft). Live: Wolfenbüttel 264 Orte (1,7 s + 5,4 s Jahre), davon 56 mit Jahr; Mainz 500 Orte bis 6 km. 598 Tests grün. | `b01f074`, `814b439` |

**Messung nach S2** (`scripts/benchmark.py Q4122 Q2773 --no-serial`, 06.12.2026, WDQS und QLever
stark ausgelastet):

| Stadt | Lauf | bis Zeitstrahl | bis komplett | Requests | Fehler |
|---|---|---:|---:|---:|---|
| Wolfenbüttel | kalt | 9,7–13,2 s | 131–133 s | 11–12 | bauwerke_bezirke, felder |
| Wolfenbüttel | warm (Speicher) | 0,00 s | 0,00 s | 0 | wie kalt |
| Wolfenbüttel | **warm (Datei, nach Neustart)** | **0,02 s** | 96–102 s | 1–3 | nur die zwei, die kalt fehlten, werden neu versucht |
| Braunschweig | kalt | 33,0 s | 84,0 s | 10 | 3 |
| Braunschweig | warm (Datei) | 14,9 s | 75,6 s | 4 | 1 (eine Abfrage der ersten Stufe war kalt fehlgeschlagen) |

Folgerung für S3: Was einmal geklappt hat, kommt nach einem Neustart sofort. Lange dauern
nur noch Abfragen, die kalt fehlschlugen (Fehler werden absichtlich nicht gecacht). `felder`
scheitert auf beiden Endpunkten wiederholt (QLever 429/Speicherfehler, WDQS bricht den Stream
ab), `bauwerke_bezirke` ebenso → M9/M10 sind dringlicher als gedacht.

**Messung nach S3** (06.12.2026, frischer Datei-Cache, nur die Snapshots eingespielt; WDQS
weiter überlastet, drosselte zwischendurch mit 429):

| Stadt | bis Zeitstrahl | bis komplett | Herkunft |
|---|---:|---:|---|
| Wolfenbüttel | 0,01 s | 0,01 s | alles aus dem Snapshot |
| Mainz | 0,01 s | 0,01 s | alles aus dem Snapshot |
| Steyr | 0,01 s | 2,5 s | Fachgebiete live (fehlten im Snapshot) |
| Izmir | 0,01 s | 114 s | Bezirke und Sportler fehlten, live gefragt, scheiterten wieder (Hinweis) |

Einspielen beim Start: 900 Einträge in 0,06 s. Zum Vergleich die Baseline: 8–60 s bis zum
Zeitstrahl. Für andere Städte gilt die Messung nach S2 (nach einem Aufruf sofort), dazu die
schnellere erste Stufe; den kalten Vorher/Nachher-Vergleich messe ich in Phase 3 zu einer
ruhigen Zeit, heute sind die Zahlen von der Last auf WDQS bestimmt.

**M8 (ein Cache für alle Sprachen) zurückgestellt.** Dafür müssten alle elf Abfragen die
Labels roh ausgeben und die Parser je Sprache auswählen; das berührt jede Kategorie. Nutzen
heute: Ein Sprachwechsel lädt die Stadt neu (wie vor dem Review), danach liegt sie auch in
dieser Sprache im Datei-Cache. Für die Beispielstädte lassen sich Snapshots je Sprache bauen
(`--lang de en tr`). Wieder aufgreifen, falls die englische oder türkische Oberfläche
häufig genutzt wird.

### Abschluss (S8): Messung vorher/nachher

Gemessen am 06.12.2026 mit `scripts/benchmark.py Q4122 Q2773 --no-serial` und einem
Einspiel-Test der Snapshots. WDQS war während der Messung weiter überlastet (502, 429,
Zeitüberschreitungen), die kalten Zahlen sind also eher Obergrenzen.

| Ziel aus dem Auftrag | Vorher (Baseline) | Nachher | Stand |
|---|---|---|---|
| Zeitstrahl **kalt** < 3 s | Wolfenbüttel 8,2 s, Braunschweig 20,8–64 s | **Beispielstädte: 0,01 s** (Snapshot, 1.814 Einträge in 0,1 s eingespielt). Andere Städte: Wolfenbüttel 12,5 s, Braunschweig 33,1 s | ✔ nur für die Beispielstädte; für beliebige Städte mit Live-Abfragen nicht erreichbar (siehe 1.3) |
| **warm** < 0,5 s | 0,04 s, nur bis zum Neustart | 0,00 s im Speicher, **0,02 s nach Neustart** (Datei-Cache) | ✔ |
| Komplett laden, kalt | 38–124 s, 2–3 Abfragen scheitern | 163 s (Wolfenbüttel, 2 Fehler) und 163 s (Braunschweig, 0 Fehler) | ✘ langsamer, weil mehr geladen wird (Themen, Landessprache, 20–38 statt 10–12 Requests); Fehler erscheinen nur als Hinweis, „Erneut versuchen“ holt nur Fehlendes |
| Warm aus Datei, kompletter Lauf | – | Braunschweig 0 Requests; Wolfenbüttel 7 Requests, nur die kalt gescheiterten | ✔ |
| Rechenzeit `build_timeline` + `vis_items` | 2–20 ms | 9–27 ms | unverändert |

Lesart: Der Gewinn liegt beim **ersten Eindruck** (Snapshots, Datei-Cache, schnelle erste
Stufe) und bei der **Robustheit** (Fehler gehen nicht verloren, Wiederholung holt nur
Fehlendes). Die Gesamtzeit kalt ist gestiegen, weil S5 (Themen) und die Landessprache
zusätzliche Abfragen brauchen; sie laufen nach der ersten Ansicht im Hintergrund.

**Tests:** 598 grün, alle offline. Neu seit Beginn: App-Durchläufe (`test_app.py`), HTTP-Schicht,
Snapshots, Wikipedia/Commons, Karte, Landessprache, Themen (`test_segments.py`), Bildquellen
(Europeana/DDB/Commons, Lizenzfilter, Key nie im Cache, `test_sources.py`), Nähe
(`test_naehe.py`, Standort nicht in der URL). Dedup nach Objekt-ID ist nicht umgesetzt: Die
Quellen werden gemischt, nicht zusammengeführt (dieselbe Datei kommt aus Commons nur einmal).

**Offen / nicht geprüft:**

- **Darstellung im Browser** und **Streamlit Cloud** (Neustart, Secrets, Cache) nicht geprüft:
  hier gibt es weder Browser noch Zugang zur Cloud. `AppTest` deckt alle Ansichten ab.
- **Cloud-Secrets:** `[europeana] wskey` und `[wikidata] contact` müssen unter „Settings →
  Secrets“ eingetragen werden; die DDB braucht keinen Key.
- **Izmir-Snapshot** hat Lücken (Bezirks-Bauwerke, ein Ereignis, Themen, eine Person):
  `scripts/build_snapshots.py Q35997 --merge`, wenn WDQS ruhig ist.
- **M8** (ein Cache für alle Sprachen) bleibt zurückgestellt.
- **DDB-Key:** nicht nötig; sollte die DDB den freien Zugang beenden, bricht nur diese Quelle
  weg (Fehlermeldung im Raster, andere Quellen laufen weiter).
- **Themen in „In der Nähe“** und **Commons-Kategorie (P373)** als Bildquelle: nicht umgesetzt.

### Nachtrag 0.3.0 (Wunsch nach S8)

- **Themen statt Fachgebiete:** Die vier Fachgebiete sind aus Oberfläche, Legende, Tooltip und
  Detailkarte verschwunden; Farbe und Filter folgen den 11 Themen. Damit ist Entscheidung 5
  (Farbe bei 4–5 Obergruppen) überholt: Lesbar bleibt es, weil verwandte Themen ähnliche Farben
  haben (Gedächtnisinstitutionen Braun/Ocker/Gold, Politik/Religion Rosa/Violett, Bildung/Sport
  Grün/Türkis, Wirtschaft Blau). `felder.py` bleibt intern (Sportler-Erkennung, Cache-Schlüssel).
- **Abwählen statt Auswählen:** Standard sind alle Themen; nur Abweichungen stehen in der URL
  (`?themen=…`, `-` = keines). Zugehörigkeit, Vorgänger und Einwohner werden nie gefiltert.
- **Spurreihenfolge:** Zugehörigkeit, Vorgänger, Ereignisse, Sport, Bauwerke, Einwohner, Personen.
- **Bürgermeister** sind Personen (`kind="buergermeister"`), werden immer geladen und nicht vom
  Regler „die bekanntesten“ gekürzt. Folge: Wer auch als Person mit der Stadt verbunden ist,
  erscheint zweimal (Amtszeit und Lebens-/Wirkungszeit).
- **Scrollleiste rechts:** vis-timeline setzt sie fest links neben die Spurnamen. Die App blendet
  sie per CSS aus und legt eine eigene Leiste an den rechten Rand, gekoppelt über `scrollTop`.
  **Nicht im Browser geprüft** (kein Browser hier); bei Problemen fällt nur die rechte Leiste weg,
  Mausrad und Ziehen funktionieren weiter.

### Nachtrag: EU-27 und Türkei

- **Probeaufruf vorab** (93 Suchen, 28 Länder): In Spanien, Portugal, Rumänien, Schweden,
  Malta, Zypern und Luxemburg hängen die Städte in Wikidata nicht unter Siedlung (Q486972).
  Madrid, Sevilla, Évora fanden nur Nebenobjekte, Toledo, Mdina, Schäßburg gar nichts.
- **Lösung:** Wurzel Gemeinde (Q15284) statt der Einzelklassen für Italien und Frankreich, dazu
  schwedisch *stad* (Q2261863). Danach fehlte keine Stadt; Laufzeit unverändert.
- **Nebenwirkung** abgefangen: Gemeinden, in denen ein Treffer davor liegt (P131), fallen weg
  (15 Fälle im Probeaufruf, z. B. „Gemeinde Stockholm“); der erste Treffer blieb überall gleich.
- **Landessprachen** je Land, mehrere bei Belgien, Finnland, Luxemburg; die Folgeabfrage
  „lokal“ läuft je Sprache. Der Cache-Schlüssel für Frankreich, Italien, Dänemark bleibt gleich.
- **Offen:** Der Zeitstrahl selbst wurde nur für die bisherigen Beispielstädte geprüft;
  große, neue Städte (Paris, Rom, Madrid) verhalten sich voraussichtlich wie Berlin
  (Limit von 300 Einträgen je Spur, langer erster Aufruf).

### Nachtrag: Ukraine, Großstädte, Themen-Legende

- **Ukraine** (Q212, Landessprache Ukrainisch): Probeaufruf mit 16 Suchen (Kiew, Lemberg, Odessa,
  Charkiw, Czernowitz, Kamjanez-Podilskyj, Schowkwa, Sewastopol, kyrillisch und englisch
  geschrieben): überall die Stadt an erster Stelle, keine weitere Gemeindeklasse nötig.
- **Paris, Rom, Madrid kalt** (12/2026, WDQS stark ausgelastet, Drosselung abgewartet):

  | Stadt | erste Ansicht | vollständig | Einträge | nur QID als Name | Artikel in Landessprache |
  |---|---|---|---|---|---|
  | Paris | 33 s | 127 s (+ 1 Wiederholung: Personen Zeitüberschreitung) | 808 | 8 | 202 fr |
  | Rom | 3 s | 20 s (+ Wiederholungen wegen Drosselung) | 834 | 10 | 99 it |
  | Madrid | 2 s | 52 s | 825 | 35 | 166 es |

  Bauwerke und Ereignisse erreichen bei allen drei das Limit von 300, Personen das von 100.
  Ohne Drosselung laden sie fehlerfrei; die Landessprache ersetzt fast alle QID-Namen
  (Paris vorher 115).
- **Themen-Legende als Filter**, Museen/Archive/Medien zusammengelegt (9 statt 11 Themen).
  Farben der Pills per CSS über die Pill-Indizes von Streamlit 1.67: **nicht im Browser geprüft**.

### Nachtrag: ganz Europa und Nordafrika

- **23 weitere Länder**: übriges Europa samt Russland und Vereinigtem Königreich, dazu
  Ägypten, Algerien, Libyen, Marokko, Tunesien; immer das ganze Land. Danach auf Wunsch auch
  Armenien, Aserbaidschan, Georgien (55 insgesamt; 16 Suchen, alle richtig).
- **Probeaufruf** (85 Suchen in den neuen Ländern): keine weitere Gemeindeklasse nötig. Ausnahmen: „Brest“
  zeigt zuerst Frankreich, „Serravalle“ (San Marino) nur italienische Orte, Peja steht in Wikidata
  gleichrangig unter Kosovo und Serbien.
- **Dreizehn neue Landessprachen**; im Maghreb Französisch vor Arabisch. Norwegen: Wikipedia `no`, Labels `nb`.
- **Offen:** Vollständige Zeitstrahlen der neuen Länder wurden nicht geladen, nur Suche und Landessprache.

### Nachtrag: Kanada, Indien, Korea, Japan

- **Fünf weitere Länder** (60 insgesamt), Süd- und Nordkorea getrennt. Neue Landessprachen Japanisch,
  Koreanisch, Hindi; Kanada mit Französisch.
- **Probeaufruf** (34 Suchen): Kaesŏng fehlte, weil die Klasse Q6754979 nicht unter Siedlung hängt; ergänzt.
- **London, Kairo, Tiflis kalt geladen**: erste Ansicht 1–5 s, vollständig 141 s, 82 s (+ Wiederholung nach
  Zeitüberschreitung der Landessprache), 23 s; 768, 613 und 486 Einträge.
- **Offen:** Zeitstrahlen der fünf neuen Länder wurden nicht geladen.

### Ursprünglich offene Entscheidungen

1. **Paketname:** `stadtgeschichte/` behalten (empfohlen) oder auf `glamsync/` umbenennen?
2. **Datei-Cache + Snapshots** (SQLite, nur stdlib; Snapshot-JSON der Beispielstädte im
   Repo, wenige 100 KiB je Stadt): einverstanden?
3. **API-Keys:** Gibt es Keys für Europeana (`wskey`) und DDB? Ohne sie starte ich das
   Bildraster mit Commons und ergänze Europeana/DDB, sobald die Keys in `st.secrets` stehen.
   Der Europeana-Demo-Key taugt nur für lokale Versuche.
4. **Europeana-Rechte:** Standardmäßig nur nachnutzbare Objekte zeigen (`reusability=open`,
   optional `restricted`)? Sonst wären rund 80 % des Rasters „In Copyright“.
5. **Segmente vs. Fachgebiete:** Segmente ersetzen die vier Fachgebiete als Filter; die
   Farbe bleibt bei 4–5 Obergruppen, weil 9+ Farben nicht mehr unterscheidbar sind. Einverstanden?
6. **Zielwerte:** „< 3 s kalt“ ist für Snapshot-Städte und Städte im Datei-Cache
   realistisch, für eine **beliebige neue** Stadt nicht (WDQS braucht dafür 1–60 s je
   Abfrage). Dort ist das Ziel: Kopf < 5 s, erste Einträge < 10 s, Rest im Hintergrund.
