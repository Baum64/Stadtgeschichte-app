# Stadtgeschichte

Streamlit-App, die die Geschichte einer Stadt in **Europa, der Türkei, an der
Mittelmeerküste Nordafrikas, in Kanada, Indien, Korea oder Japan** (60 Länder, siehe [Länder](#länder)) als Zeitstrahl zeigt – mit Fakten aus
[Wikidata](https://www.wikidata.org/). Jeder Eintrag verlinkt auf den passenden
Wikipedia-Artikel (deutsch, sonst englisch, türkisch, in der Landessprache, sonst Wikidata).
Ist ein Datum nur auf Jahrzehnt oder Jahrhundert genau bekannt, erscheint der Eintrag als
Zeitintervall statt als Punkt.

Testfall: Wolfenbüttel ([Q4122](https://www.wikidata.org/wiki/Q4122)).

## Installation und Start

Python 3.11 oder neuer (entwickelt mit 3.14).

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt   # Laufzeit + pytest
.venv/bin/streamlit run app.py
```

Direktlink auf eine Stadt: `http://localhost:8501/?qid=Q4122`. Mit `&debug=1` erscheinen
technische Bedienelemente: „Daten neu laden“ (leert Speicher- und Datei-Cache für **alle**
Sitzungen) und der Bereich **Diagnose**: je Abfrage Herkunft (netz, datei, speicher, veraltet),
Dauer, Zeitpunkt, Zeilen, Endpunkt und Fehler, dazu die letzten HTTP-Anfragen (nur Host und
Pfad, nie Query-Parameter) und die Größe des Datei-Caches.

`requirements.txt` enthält nur die Laufzeit-Pakete (für Streamlit Community Cloud), mit
Obergrenze bei der nächsten Hauptversion; `requirements-dev.txt` ergänzt `pytest`.
Auf Streamlit Cloud in den *Advanced settings* eine Python-Version ab 3.11 wählen und unter
*Secrets* den Inhalt der `secrets.toml` eintragen (API-Keys; `[wikidata] contact` nur, wenn
der Kontakt vom Standard abweichen soll).

Ladezeiten messen (ohne Streamlit, fragt Wikidata wirklich ab):

```bash
.venv/bin/python scripts/benchmark.py Q4122 Q2773            # je Quelle + Ladeablauf
.venv/bin/python scripts/benchmark.py Q4122 --no-serial       # nur Ladeablauf kalt/warm
```

Tests (offline, gegen gespeicherte Wikidata-Antworten; `tests/test_app.py` lässt die ganze
App mit Streamlits `AppTest` gegen diese Antworten laufen):

```bash
.venv/bin/python -m pytest
```

### Konfiguration

Wikimedia verlangt einen [User-Agent mit Kontaktangabe](https://meta.wikimedia.org/wiki/User-Agent_policy).
Standard ist das GitHub-Repo der App (`DEFAULT_CONTACT` in `stadtgeschichte/wikidata.py`).
Für API-Keys oder einen anderen Kontakt die Vorlage kopieren und anpassen:

```bash
cp .streamlit/secrets.toml.example .streamlit/secrets.toml
```

## Bedienung

- **Suche**: Name eingeben (Vorschläge über `wbsearchentities`, gefiltert auf Siedlungen in
  den erlaubten Ländern) oder direkt eine QID wie `Q4122`. Die Auswahl landet in der URL (`?qid=…`) und ist
  damit teilbar.
- **Kopf**: Name, Beschreibung, Kennzahlen (Ersterwähnung, Gründung, Einwohner mit Stichtag,
  Zahl der Einträge), Links, Stadtbild.
- **Ansichten** *Zeitstrahl · Karte · Tabelle · Bilder · In der Nähe* (Umschalter über dem
  Inhalt, in der URL als `?ansicht=karte`, `tabelle`, `bilder` bzw. `naehe`, siehe
  [Bilder](#bilder) und [In der Nähe](#in-der-nähe)). Die Auswahl eines Eintrags bleibt beim Wechsel
  erhalten; Details stehen darunter (Handy: als Overlay).
- **Karte**: Bauwerke, Ereignisse, Sport und Vorgängersiedlungen mit Koordinaten (P625), Farbe
  nach Kategorie, Klick zeigt Details. Die Koordinaten werden erst beim Öffnen der Karte
  abgefragt (`koordinaten.rq`, Wolfenbüttel: 39 von 53 Orten in 0,8 s); Punkte weiter als
  50 km von der Stadt entfernt gelten als falsch zugeordnet und fehlen. Kartenkacheln:
  CARTO (Daten © OpenStreetMap-Mitwirkende), die lädt der Browser beim Öffnen der Karte von
  dort.
  Dazu, nur auf der Karte und blasser, **Bauwerke ohne Datum**: Objekte mit P131 = Stadt und
  Koordinaten, aber ohne P571/P576 (z. B. ein Friedhof ohne Gründungsjahr). Gezeigt werden
  nur die mit einem Thema (Denkmalstatus, Kirche, Schule, Museum …), also keine Flüsse,
  Wälder, Ortsteile oder Straßen; der Themenfilter gilt auch für sie.
- **Details** zu einem Eintrag: Datum mit Genauigkeit, Kategorie, Typ, Wikidata-Beschreibung,
  dazu die **Wikipedia-Zusammenfassung** (REST `page/summary` des verlinkten Artikels, also
  in der Oberflächensprache, sonst Englisch usw.) mit Quellenangabe (CC BY-SA 4.0) und das
  Artikelbild. Links zu Wikipedia, Wikidata und Archiven.
- **Bilder nur mit Lizenz**: Stadtbild und Artikelbilder kommen mit Urheber, Lizenz (verlinkt)
  und Link zur Dateiseite (`imageinfo` + `extmetadata`). Fehlt die Lizenzangabe, erscheint
  statt des Bildes nur der Link zur Dateiseite. Zusammenfassungen und Bildangaben bleiben
  7 Tage im Datei-Cache (`stadtgeschichte/wikipedia.py`).
- **Fehler**: Fehlt eine Kategorie, steht der Grund in Alltagssprache da (ausgelastet, zu
  langsam, keine Verbindung) mit „Erneut versuchen“; das fragt nur die fehlenden Teile neu ab.
  Technische Meldungen nur in der Diagnose (`?debug=1`).
- **Zeitstrahl**: Spuren von oben nach unten *Zugehörigkeit* (und Vorgänger), *Ereignisse*
  (darunter *Sport*), *Bauwerke & Institutionen*, *Einwohner*, *Personen*. Bürgermeister haben
  keine eigene Spur, sie stehen mit dem Typ „Bürgermeister“ bei den Personen und werden nie
  ausgedünnt (siehe „Dichte“). Die senkrechte Scrollleiste sitzt am rechten Rand des
  Zeitstrahls (vis-timeline setzt sie links neben die Spurnamen; die App blendet diese aus und
  koppelt eine eigene rechts daran). Punkte = Tag/Monat/Jahr; Balken = Zeitraum; hell und gestrichelt = nur
  Jahrzehnt/Jahrhundert bekannt; nach rechts ausgeblendet = bis heute. **Mausrad zoomt** –
  über den Einträgen und direkt auf der Zeitachse (nach oben hinein, nach unten heraus).
  Ziehen verschiebt seitlich bzw. blättert hoch/runter. Klick zeigt Details.
  **Sportereignisse** und **Sportler** stehen in einer eigenen Spur „↳ Sport“ unter den Ereignissen;
  wiederkehrende (z. B. Braunschweig Women's Open 2009, 2010, …) erscheinen als ein Band
  von der ersten bis zur letzten Ausgabe, solange die Ausgaben höchstens zwei Jahre
  auseinanderliegen; nach einer größeren Lücke beginnt ein neues Band, einzelne Ausgaben
  stehen für sich (Olympia in Paris: 1900, 1924, 2024). Die Jahre stehen in der Beschreibung.
  Dasselbe gilt für andere jährliche Ereignisse (Champs-Élysées Film Festival 2012–2015).
- **Laden in Stufen**: Die Abfragen laufen gleichzeitig (höchstens 4 je Stadt, 5 insgesamt,
  mehr erlaubt der Wikidata Query Service nicht) im Hintergrund. Sobald die schnellen
  Abfragen da sind (Stammdaten, Zugehörigkeit, Ereignisse an der Stadt, Einwohner), erscheint
  der Zeitstrahl; Personen, Ereignisse in der Stadt, Bauwerke und Vorgänger kommen in einem
  zweiten Schritt, Folgeabfragen (Bezirke, Sportler-Erkennung, Themen, Bekanntheit) am Ende. Dauert
  die erste Gruppe länger als 3 s, wird vorab gezeigt, was schon da ist. Scheitert eine
  Folgeabfrage, erscheint nur ein Hinweis; fehlt eine ganze Kategorie, eine Warnung.
- **Sport** wird immer mitgeladen (bei Izmir sind z. B. 48 von 71 Ereignissen Sport) und
  hat keinen eigenen Schalter: Ein- und ausgeblendet wird er über das Thema *Sport* in der
  Legende. Die übrigen Spuren haben weiter Schalter in der Sidebar.
  Alle Einträge haben kompakte Zeilen (12 px Schrift, ~24 px Zeilenhöhe). **W↗** am Eintrag
  öffnet den Wikipedia-Artikel (deutsch, sonst englisch, sonst türkisch) in einem neuen Tab, sofern es
  einen gibt.
- **Personen**: Balken = Zeit am Wohn- oder Wirkungsort, wenn Wikidata einen Zeitraum kennt,
  sonst die Lebensdaten; Lebende (ohne Sterbedatum, jünger als 110 Jahre) „geb. …“ bis heute.
  Der Bezug zur Stadt (geboren hier, gestorben hier, Wohnort, Wirkungsort) steht als Typ.
  **Sportler** erscheinen nicht bei den Personen, sondern in der Spur *Sport*. Als Sportler gilt, wer laut Wikidata einen Sportler-Beruf hat und bei wem
  mindestens die Hälfte der Berufe zum Sport gehört (auch Trainer und Funktionäre).
- **Dichte** (Popover „Darstellung“, nur im Zeitstrahl): Die jüngere Geschichte ist in
  Wikidata viel dichter belegt (Mainz: 95 Einträge 1950–1999, 54 vor 1500). Der gewählte
  Zeitraum wird in 20 gleich breite Abschnitte geteilt; je Spur (Ereignisse, Sport, Bauwerke,
  Personen) und Abschnitt erscheinen höchstens N Einträge (Standard 10, wählbar 3–25 oder
  alle), die bekanntesten zuerst: nach Zahl der Sitelinks (`wikibase:sitelinks`), dann mit
  Wikipedia-Artikel, dann genauer datiert. Der Rest steht als graue Marke „+N weitere“ im
  Abschnitt, der Tooltip nennt die Namen. Ein Klick darauf setzt den Zeitraum-Filter auf den
  Abschnitt: Die Abschnitte werden schmaler, es erscheinen mehr. Nie ausgedünnt werden
  Zugehörigkeit, Vorgänger, Gründung/Ersterwähnung, Bürgermeister und der ausgewählte
  Eintrag. Karte, Tabelle und Export zeigen alles.
- **Höhe sparen** (Popover „Darstellung“ neben dem Ansicht-Umschalter): „Bauwerke kompakt“ (Standard an):
  Bauwerke ohne bekanntes Ende als Punkt beim Gründungsjahr statt als Balken bis heute, weil
  vis-timeline jedem Balken über seine ganze Dauer eine eigene Zeile gibt. Tooltip, Details
  und Tabelle zeigen weiter den ganzen Zeitraum; Bauwerke mit Beginn und Ende sowie nur auf
  Jahrzehnt/Jahrhundert genaue bleiben Balken (in Pfeilhöhe).
- **Themen = Legende = Filter**: Über Zeitstrahl, Karte, Tabelle und Bildern steht die
  Legende der Themen, die in der Stadt vorkommen, mit Farbfeld und Trefferzahl: Bibliotheken &
  Drucke, Museen/Archive & Medien, Architektur & Denkmäler, Politik/Verwaltung/Militär,
  Religion, Bildung & Wissenschaft, Sport, Wirtschaft & Industrie, Sonstiges. **Alle sind
  gewählt; ein Klick blendet ein Thema aus** (blass, leeres Farbfeld), ein zweiter wieder ein.
  Eine eigene Themenliste in der Sidebar gibt es nicht mehr. Ein Eintrag kann mehrere Themen
  haben (eine Kirche ist Architektur und Religion) und bleibt, solange eines davon gewählt ist.
  Gefiltert werden Ereignisse, Sport, Bauwerke und Personen; Zugehörigkeit, Vorgänger und
  Einwohner bleiben immer. Grundlage: Berufe (P106) und Typen (P31) samt Oberklassen
  (`item_klassen.rq` + `klassen_wurzeln.rq`), dazu Denkmalstatus (P1435, jeder Wert zählt als
  Architektur & Denkmäler); Bürgermeister und Zugehörigkeit zählen immer zu Politik, die
  Sport-Spur zu Sport. Regeln und geprüfte QIDs in `stadtgeschichte/segments.py`. Auswahl in der
  URL nur, wenn nicht alle gewählt sind (`?themen=religion,museen`, `?themen=-` = keines);
  frühere Schlüssel `archive` und `medien` gelten als `museen`.
- **Farben nach Thema** (Ereignisse, Sport, Bauwerke, Personen). Ähnliche Themen haben ähnliche
  Farben: Bibliotheken ocker, Museen/Archive/Medien orange, Architektur ziegelrot, Politik rosa,
  Religion violett, Bildung grün, Sport türkis, Wirtschaft blau, Sonstiges grau. Hat ein
  Eintrag mehrere Themen, färbt das spezifischste (Religion vor Politik, Sport, Museen,
  Bildung, Wirtschaft, Bibliotheken, Architektur); Tooltip und Tabelle nennen alle. Ohne
  Themen (Abfrage gescheitert oder noch nicht da) gelten die Farben je Spur, und die Legende
  fehlt.
- **Einwohner**: eigene Spur zwischen Bauwerken und Personen. Die Kurve (Messwerte als Punkte,
  dazwischen monoton kubisch interpoliert: glatt, ohne Über- oder Unterschwingen) ist ein
  SVG über einen Eintrag vom ersten bis zum letzten Stichtag und folgt so jedem Zoom und
  Verschieben exakt. Die Y-Achse (ab 0, runde Teilstriche) steht fest in der Spurspalte
  links, Hilfslinien laufen über die ganze Breite; die Spur behält ihre Höhe, auch wenn die
  Kurve aus dem Bild geschoben ist. Die Werte stehen im Tooltip, ein Klick öffnet Diagramm
  und Tabelle. (Ein separates Diagramm kann dem Zoom nicht folgen,
  weil die Zeitstrahl-Komponente ihren sichtbaren Ausschnitt nicht an Python meldet.)
- **Vorgängersiedlungen**: antike Städte, Römerlager usw., aus denen die Stadt hervorging
  (z. B. Istanbul ← Konstantinopel ← Byzantion, Antakya ← Antiochia am Orontes, Wien ←
  Vindobona, Mainz ← Mogontiacum). Eigener Balken je Vorgänger (Gründung bis Auflösung) und
  deren Ereignisse, Bauwerke und Personen, im Typ mit „Vorgänger: …“ markiert und per
  Sidebar-Schalter ausblendbar. Im Kopf verlinkt.
- **Details**: Datum mit Genauigkeit, Beschreibung, Wikipedia, Wikidata und bei Stadt,
  Bauwerken und Personen (Personen-Spur und Bürgermeister) die **Archive** Europeana und Deutsche Digitale
  Bibliothek (siehe unten).
- **Tabelle**: alle Einträge chronologisch, Zeile anklicken für Details. Spalten Europeana
  und DDB enthalten nur direkte Einträge.
- **Sidebar = Filter**: Kategorien (ohne Sport, der über sein Thema gefiltert wird), Einträge der
  Vorgängersiedlungen, Zeitraum. Die Filter gelten für Zeitstrahl, Karte, Einwohnerkurve,
  Tabelle und Export. Ein eigener Zeitraum steht in der URL (`?von=1700&bis=1800`) und gilt
  beim Öffnen des Links; beim Wechsel der Stadt fällt er weg.
- **Darstellung** (Popover): Handy-Ansicht, Bauwerke kompakt, Zahl der Personen.
  **Bedienung** (Popover beim Zeitstrahl): Maus- bzw. Fingergesten und Zeichenerklärung; unter
  dem Zeitstrahl steht nur eine Kurzlegende.
- **Theme** (`.streamlit/config.toml`): Akzentfarbe aus den Spurfarben, Überschriften mit
  Serifen, Diagrammfarben wie die Spuren.
- **Handy-Ansicht** (automatisch bei Handy-Browsern, per Schalter umstellbar): Filter
  aufklappbar über dem Zeitstrahl statt in der Sidebar, Bild zugeklappt, niedrigerer
  Zeitstrahl ohne Tooltips mit hochkant gestellten Spurnamen, Tabelle mit Datum, Eintrag und
  Artikel; ein angetippter Eintrag öffnet seine Details als Overlay.
- **Sprachen**: Deutsch (Standard), Englisch, Türkisch – Auswahl oben auf der Seite oder per
  URL (`?lang=en`, `?lang=tr`). Übersetzt werden Oberfläche, Datumsangaben und Fehlermeldungen;
  Namen, Beschreibungen und Wikipedia-Artikel kommen aus Wikidata in der gewählten Sprache,
  sonst in einer der anderen (nicht alles ist übersetzt). Beim ersten Wechsel werden die Daten
  neu abgefragt. Neue Texte: `tr("…")` verwenden und in `stadtgeschichte/i18n.py` übersetzen.
- **Bauwerk-Pfeile**: ▶ markiert den Beginn (Gründung/Bau), ◀ das Ende (Abriss/Auflösung).
  Mit Beginn und Ende erscheint ein Balken in Pfeilhöhe; in der Kompaktansicht werden nur
  Bauwerke ohne bekanntes Ende zum Punkt ▶.
- **TimelineJS-Export**: die gefilterten Einträge als JSON im TimelineJS3-Format
  (Zugehörigkeiten als `eras`).
- **Datenlage in Wikidata** (aufklappbar): Treffer, Treffer mit Datum und Genauigkeiten je
  Abfrage.

## Aufbau

```
app.py                          Streamlit-Oberfläche
stadtgeschichte/http.py         gemeinsame HTTP-Schicht: Datei-Cache (SQLite), Drosselung je Host,
                                Retry-After, Protokoll für die Diagnose (ohne Streamlit)
stadtgeschichte/wikidata.py     SPARQL mit Ausweich-Endpunkten, Suche, Parser je Kategorie
stadtgeschichte/loader.py       paralleles Laden im Hintergrund in Stufen, Abfrage-Cache
stadtgeschichte/snapshot.py     mitgelieferte Daten der Beispielstädte (snapshots/*.json.gz)
stadtgeschichte/wikipedia.py    Wikipedia-Zusammenfassungen, Bildangaben (Lizenz, Urheber)
stadtgeschichte/segments.py     Themen: Zuordnung aus Wikidata-Klassen, Europeana-Datengebern, DDB-Sparten
stadtgeschichte/sources/        Bildquellen fürs Raster: europeana.py, ddb.py, commons.py
stadtgeschichte/naehe.py        „In der Nähe“: Wikipedia-Geosuche, Jahre, Umkreis-Regel
stadtgeschichte/timeline.py     to_interval, Entry/Timeline, vis.js-Items, TimelineJS-Export
stadtgeschichte/queries/*.rq    SPARQL-Abfragen, Platzhalter {qid}
tests/                          pytest, Fixtures = echte Antworten für Wolfenbüttel und Mainz
scripts/benchmark.py            Ladezeiten messen (kalt, warm aus Speicher bzw. Datei)
scripts/build_snapshots.py      Snapshots der Beispielstädte neu bauen
```

Jede Kategorie ist eine eigene Abfrage und wird einzeln gecacht, zweistufig: im Speicher
des Prozesses (`loader.QueryCache`, 24 h) und in einer SQLite-Datei (`http.FileCache`,
Schlüssel = Abfragetext, gleich welcher Endpunkt geantwortet hat; 24 h gültig, danach 30 Tage
Notreserve, falls kein Endpunkt antwortet). Der Datei-Cache überlebt Neustarts der App;
Einstellungen unter `[cache]` in `secrets.toml` (siehe Vorlage). Gleichzeitige Anfragen sind
je Host begrenzt (`http.HOST_LIMITS`: WDQS 5, QLever 2, MediaWiki-APIs 2). Schlägt eine fehl,
erscheint eine Warnung für diese Kategorie, der Rest wird angezeigt. Dasselbe Item aus
„Ereignisse“ und „Bauwerke“ erscheint nur einmal.

**Veraltete Daten sofort, Erneuerung im Hintergrund:** Ist ein Eintrag im Datei-Cache älter
als 24 h (aber jünger als 30 Tage), zeigt die App ihn sofort an und fragt im Hintergrund neu
(je Abfrage nur einmal gleichzeitig). Gelingt das nicht, bleibt der alte Stand. Die
Oberklassen-Zuordnung für Fachgebiete und Themen gilt 30 Tage und wird in Häppchen zu 25 Klassen gefragt;
was ein Häppchen ergab, bleibt auch dann gespeichert, wenn ein späteres scheitert.

**Snapshots der Beispielstädte:** Für Wolfenbüttel, Steyr, Mainz und Izmir liegen unter
`stadtgeschichte/snapshots/` vorab geladene Antworten (nur Wikidata, CC0, keine Keys; zusammen
rund 300 KiB). Die App spielt sie beim Start in den Datei-Cache ein (rund 0,1 s), neuere
Einträge bleiben. So erscheinen die Beispiele auch direkt nach einem Neuaufbau auf Streamlit
Cloud sofort und werden dann wie oben im Hintergrund aufgefrischt. Neu bauen, etwa nach einer
Änderung an den Abfragen (die Schlüssel hängen am Abfragetext):

```bash
.venv/bin/python scripts/build_snapshots.py            # alle Beispielstädte, Deutsch
.venv/bin/python scripts/build_snapshots.py Q35997 --merge   # Lücken einer Stadt ergänzen
```

Das Skript fragt Wikidata wirklich ab und macht Pausen zwischen den Städten. Bei Überlast
fehlen einzelne Abfragen; `--merge` behält dann den vorhandenen Stand und ergänzt nur.
Snapshots gibt es bisher nur für Deutsch (`--lang de en tr` baut weitere Sprachen).

## Wikidata-Properties

| Kategorie | Abfrage | Properties |
|---|---|---|
| Stammdaten | `stammdaten.rq` | P17 Staat, P131 Verwaltungseinheit, P18 Bild, P373 Commons-Kategorie, P625 Koordinate, P2184 Geschichtsartikel, P571 Gründung, P1249 Ersterwähnung |
| Ereignisse an der Stadt | `ereignisse_an.rq` | P793 signifikantes Ereignis mit Qualifikatoren P585/P580/P582; sonst Datum am Ereignis-Item (P585, P580/P582, P571) |
| Ereignisse in der Stadt | `ereignisse_in.rq` | Items mit P276 Ort, P131 oder P1001 Zuständigkeit = Stadt und P585/P580/P582; ohne Personen (Q5) und ohne wissenschaftliche Konferenzen/Workshops (Q2020153, Q40444998 samt Unterklassen). Ohne Items mit Sportart (P641) |
| Sportereignisse | `ereignisse_in.rq` | Dieselbe Abfrage, aber nur Items mit Sportart (P641); Serie (P179, P3450) für das Zusammenfassen wiederkehrender Sportereignisse |
| Serien | `serien.rq` | Folgeabfrage per `VALUES` für die P31-/P179-/P3450-Ziele von Sportereignissen: Label und Wikipedia-Artikel der Serie |
| Bauwerke & Institutionen | `bauwerke.rq` | Items mit P131 = Stadt und P571 Gründung/Bau und/oder P576 Auflösung/Abriss; ohne Personen |
| Bauwerke ohne Datum (nur Karte) | `bauwerke_undatiert.rq` | Items mit P131 = Stadt und P625 Koordinate, ohne P571/P576 und ohne Personen; höchstens 500, nach Zahl der Wikipedia-Sprachversionen; zuerst über QLever (WDQS brach oft ab). Läuft im Hintergrund mit den Kategorien; gezeigt nur Items mit Thema aus *Fachgebiete und Themen* |
| Bauwerke der Stadtbezirke | `bezirke.rq`, `bauwerke_bezirke.rq` | Wie oben, aber P131 = Bezirk oder Ortsteil der Stadt. Bezirke: P150 der Stadt, Stadtteile mit P131 = Stadt oder = deckungsgleichem Gebiet (P3403, z. B. Provinz Istanbul), dazu deren Stadtteile. Eigene Grenze von 300, nach Zahl der Wikipedia-Sprachversionen; zuerst über QLever. Erscheinen in der Spur *Bauwerke & Institutionen* |
| Zugehörigkeit | `zugehoerigkeit.rq` | P131 und P17 der Stadt, P1376 „Hauptstadt von“ und umgekehrt P36, jeweils mit P580/P582 |
| Bürgermeister (auf Anfrage) | `buergermeister.rq` | P6 der Stadt, oder P39 bei Personen, deren Position P1001 = Stadt hat und Unterklasse von Bürgermeister (Q30185) ist; mit P580/P582. Viele Städte pflegen beides (Izmir: 43 Statements für 21 Personen): überlappende oder bis zu einem Jahr auseinanderliegende Amtszeiten derselben Person werden zusammengeführt, je Rand mit dem genauesten Datum |
| Einwohner | `einwohner.rq` | P1082 mit Stichtag P585 |
| Personen | `personen_auswahl.rq`, `personen.rq` | Menschen (Q5) mit P19 Geburtsort, P20 Sterbeort, P551 Wohnsitz oder P937 Wirkungsort = Stadt; die 100 mit den meisten Wikipedia-Sprachversionen (`wikibase:sitelinks`); Lebensdaten P569/P570, Zeitraum P580/P582 an P551/P937. Zwei Abfragen: erst die Auswahl, dann die Details per `VALUES` (in einer Abfrage plant Blazegraph die Details schlecht: Wolfenbüttel 60 s Abbruch statt 1,7 s + 6,4 s) |
| Sportler | `item_klassen.rq`, `klassen_wurzeln.rq` | Folgeabfrage per `VALUES` für alle geladenen Personen: Berufe (P106); Sportler ist, wer einen Beruf unter Sportler Q2066131 hat, „Sport“ sind Berufe unter Sportperson Q50995749 |
| Fachgebiete und Themen | `item_klassen.rq`, `klassen_wurzeln.rq` | Zwei Schritte statt `P279*` je Item: direkte Klassen (P106, P31) und Denkmalstatus (P1435) aller Items, dann je Klasse die Wurzelklassen aus `felder.py` und `segments.py` über `P279*` (aufwärts, `FILTER IN` statt `VALUES`: auf WDQS 2 s statt Abbruch nach 48 s). Das Ergebnis je Klasse bleibt 30 Tage im Datei-Cache, weitere Städte fragen nur unbekannte Klassen ab |
| Bekanntheit | `bekanntheit.rq` | Folgeabfrage per `VALUES` (Häppchen zu 400) für alle Ereignisse, Sportereignisse, Serien und Bauwerke: `wikibase:sitelinks` als Gewicht für die Dichte im Zeitstrahl (Personen bringen es aus `personen.rq` mit) |
| Landessprache | `lokal.rq` | Nur Städte in Ländern aus `LOCAL_LANGS` (alle außer DE/AT/LI/IE/GB/TR), je Landessprache eine Abfrage (Belgien: nl, dann fr): Label, Beschreibung, Wikipedia-Artikel (`schema:about` + `schema:isPartOf`) in der Landessprache für Items ohne Label oder Artikel (`VALUES`, Häppchen zu 400) |
| Vorgängersiedlungen | `vorgaenger.rq` | P1365 ersetzt / P155 Vorgänger an der Stadt, umgekehrt P1366 / P156; nur menschliche Siedlungen (P31/P279* Q486972), damit Verwaltungseinheiten wie „Reichsgau Wien“ herausfallen; P571/P576 für den Balken. Der Kette wird bis zu 3 Stufen gefolgt, höchstens 4 Vorgänger; für jeden werden `ereignisse_an`, `ereignisse_in`, `bauwerke`, `personen` geladen |
| Archive (Stadt, Bauwerke, Personen, Bürgermeister) | `stammdaten.rq`, `bauwerke.rq`, `personen.rq`, `buergermeister.rq` | P7704 Europeana-Entität, P13049 DDB-Person (GND), P13081 DDB-Institution, P4948 DDB-Objekt (nur Bauwerke) |
| Suche | `suche.rq` | P17 ∈ erlaubte Länder, Standard 60 Länder, siehe [Länder](#länder) (bester Rang, ohne P582), P31/P279* ∈ {Q486972 menschliche Siedlung, Q15284 Gemeinde, Q2261863 schwedische *stad*, Q6754979 nordkoreanische Stadt mit Sonderstatus} – die Gemeindeklassen vieler Länder hängen in Wikidata nicht unter Siedlung (Bologna, Madrid, Toledo, Évora, Schäßburg, Mdina), *stad* (Visby) und Q6754979 (Kaesŏng) unter keinem von beiden. Eine Gemeinde, in der ein Treffer davor liegt (P131), fällt weg („Gemeinde Stockholm“ neben Stockholm) |

Datumswerte kommen immer über den vollen Wertknoten (`psv:`/`pqv:` → `wikibase:timeValue`
und `wikibase:timePrecision`), nie über `wdt:`. Deprecated Statements werden ignoriert, an
Ereignis- und Bauwerk-Items zählt nur der beste Rang. Labels und Beschreibungen: deutsch, sonst `mul`, sonst
englisch, sonst türkisch, sonst Landessprache (außerhalb DE/AT/LI/IE/GB/TR), sonst die QID.
Wikipedia-Artikel: deutsch, englisch, türkisch, Landessprache.

## Länder

Erlaubt sind standardmäßig 60 Länder (`COUNTRIES` in `stadtgeschichte/wikidata.py`; in den Texten
„in Europa, der Türkei, Nordafrika, Kanada, Indien, Korea oder Japan“):

- **EU**: alle 27 Länder.
- **Übriges Europa**: Albanien, Andorra, Belarus, Bosnien und Herzegowina, Island, Kosovo, Liechtenstein,
  Moldau, Monaco, Montenegro, Nordmazedonien, Norwegen, Russland, San Marino, Schweiz, Serbien, Türkei,
  Ukraine, Vatikanstadt, Vereinigtes Königreich.
- **Südkaukasus**: Armenien, Aserbaidschan, Georgien (in den Texten unter „Europa“).
- **Mittelmeerküste Nordafrikas**: Ägypten, Algerien, Libyen, Marokko, Tunesien.
- **Außerdem**: Kanada, Indien, Südkorea, Nordkorea, Japan.

Es zählt immer das ganze Land, also auch Luxor, Marrakesch oder Wladiwostok. Abweichend in
`.streamlit/secrets.toml`:

```toml
[wikidata]
countries = ["Q183", "Q40"]   # z. B. nur Deutschland und Österreich
```

Ein weiteres Land braucht einen Eintrag in `COUNTRIES` (Name für die Texte, mit Artikel
wo nötig), dessen Namen in `i18n.TEXTS` und, wenn dort weder Deutsch, Englisch noch Türkisch
gesprochen wird, seine Sprachen in `LOCAL_LANGS` und `i18n.FALLBACK_LANGS`. Außerdem per
Probeaufruf prüfen, ob die Gemeinden des Landes unter Siedlung (Q486972) oder Gemeinde
(Q15284) hängen (siehe Suche oben). Die Landessprache dient als Rückfall für Labels,
Beschreibungen und Wikipedia-Artikel:

- **Türkisch** steht in allen Grundabfragen (auch Oberflächensprache). Bei Izmir verlinken
  so 51 von 280 Einträgen auf tr.wikipedia statt auf Wikidata.
- **Alle übrigen Landessprachen** (`LOCAL_LANGS`, z. B. Französisch, Polnisch, Russisch, Arabisch;
  Belgien Niederländisch und Französisch, Finnland Finnisch und Schwedisch, Luxemburg
  Luxemburgisch und Französisch, Algerien, Marokko und Tunesien Französisch und Arabisch, Kanada Französisch, Indien nur Hindi; Norwegen: Artikel
  aus `no.wikipedia.org`, Labels in `nb`, siehe `LABEL_LANGS`): eine Folgeabfrage `lokal.rq` je Sprache am Ende, nur für
  Städte in diesen Ländern und nur für Items, denen Label oder Wikipedia-Artikel (de/en/tr)
  fehlen. Colmar: 118 Einträge hätten sonst nur die QID als Namen, 55 verlinken nun auf
  fr.wikipedia (Abfrage 5 s). Bis sie da ist, stehen dort QIDs. Weitere `OPTIONAL` in allen
  Grundabfragen hätten jede Stadt gebremst (WDQS, `bauwerke`: Colmar 2,6 s → 11 s,
  Braunschweig 20 s → Zeitüberschreitung). Österreich, Liechtenstein, Irland und das
  Vereinigte Königreich brauchen keine.

Die Stadtsuche nutzt `wbsearchentities` in der Oberflächensprache. Im Probeaufruf (12/2026,
93 Suchen, je Land eine große, eine mittlere und eine kleine Stadt) fand sie in der EU und der
Türkei überall die Stadt, auch über deutsche Namen (Krumau, Schäßburg, Kaschau) und in
Landesschrift (Θεσσαλονίκη, Копривщица, Kőszeg). Die Ukraine (16 Suchen, auch Київ, Львів,
Ужгород und Schreibweisen wie Lemberg, Czernowitz, Kyiv) fand ebenso überall die Stadt;
Sewastopol zählt wie in Wikidata (bester Rang P17) zur Ukraine. Für die 23
Länder der Erweiterung auf ganz Europa und Nordafrika (85 Suchen, auch Казань, الإسكندرية) stand die Stadt
bis auf drei Fälle vorn: „Brest“ ist zuerst das französische, „Serravalle“ zeigt nur italienische Orte, und
Peja führt Wikidata gleichrangig unter Kosovo und Serbien. Im Südkaukasus (16 Suchen, auch Երևան, თბილისი)
stand die Stadt immer vorn; Sochumi zählt wie in Wikidata zu Georgien, Stepanakert (Chankendi) zu
Aserbaidschan. In Kanada, Indien, Korea und Japan (34 Suchen, auch 京都市, 서울, दिल्ली) stand die Stadt vorn,
außer bei „Hampi“ (zweiter Treffer nach Hampigny); „Goa“ ist ein Bundesstaat und wird nicht gefunden.
Gleichnamige Orte anderer Länder können
vorn stehen („Eger“ ist auch Cheb, „Melnik“ auch Mělník). Europeana-Suchen gelten für alle
Länder, die DDB-Suche nur für Deutschland und Österreich.

## Europeana und Deutsche Digitale Bibliothek

Direkte Links nur, wenn Wikidata die ID kennt, gebildet mit den offiziellen Formatter-URLs
(P1630) der Properties:

| Property | Link |
|---|---|
| P7704 Europeana-Entität | `https://data.europeana.eu/<id>` (leitet auf die Sammlungsseite weiter) |
| P13049 DDB-Person (GND) | `https://www.deutsche-digitale-bibliothek.de/person/gnd/<id>` |
| P13081 DDB-Institution | `https://www.deutsche-digitale-bibliothek.de/organization/<id>` |
| P4948 DDB-Objekt (nur Bauwerke) | `https://www.deutsche-digitale-bibliothek.de/item/<id>` |

Diese IDs sind meist selten (Wolfenbüttel: Stadt → Europeana, Herzog August Bibliothek →
Europeana und DDB). Ausnahme ist P4948 bei hessischen Baudenkmälern (Gießen: rund 900). Kennt
Wikidata mehrere DDB-IDs, gilt Institution vor Person vor Objekt.

P4948 kann veraltet sein (29.12.2026: 235 von 24.530 IDs an Bauwerken fehlen im DDB-Index, außerhalb
Hessens oft die Mehrheit). Deshalb prüft die App die IDs einer Stadt gebündelt im Suchindex der DDB
(`ddb.existing_items`, Schritt `ddb_objekte`) und verlinkt nur bestätigte.

Sonst gibt es eine als „Suche“ gekennzeichnete Volltextsuche nach dem
Namen in Anführungszeichen, bei Bauwerken ergänzt um den Ortsnamen
(`"Große Schule" Wolfenbüttel`). Die DDB-Suche erscheint nur für Städte in Deutschland und
Österreich (`DDB_COUNTRIES`); direkte DDB-Einträge immer. Die GND (P227) wäre häufiger vorhanden, aber dass die DDB
für eine GND eine Seite hat, garantiert nur P13049; daher keine selbst gebauten
GND-Links. Ereignisse bekommen nur Wikipedia-Links.

**API-Key** (nur Europeana, für das Bildraster): in `.streamlit/secrets.toml` unter
`[europeana] wskey` (Vorlage: `secrets.toml.example`; auf Streamlit Cloud unter „Settings →
Secrets“). Er geht nur als Header `X-Api-Key` an Europeana. Die DDB braucht keinen Key: Laut
OpenAPI-Beschreibung der API 2.0 ist der Suchindex ohne Anmeldung nutzbar. Der Key erscheint nie in Oberfläche, Log oder Fehlermeldungen
(`CachedClient.register_secret`); mit `?debug=1` zeigt die Diagnose nur „hinterlegt“ oder
„fehlt“.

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
  Timeout (60 s) und Serverfehlern. Antwortet kein Endpunkt, gilt ein abgelaufener Eintrag
  aus dem Datei-Cache (bis 30 Tage). Abschaltbar mit `fallback_endpoints = []`. Hintergrund:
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
- **Lessing** hat Wolfenbüttel als Wirkungsort (P937), aber ohne Zeitraum; er erscheint
  deshalb mit seinen Lebensdaten (1729–1781), nicht „ab 1770“.
- **Personen**: nur die 100 bekanntesten je Stadt (nach Sprachversionen, Sportler
  mitgezählt); Personen aus Ortsteilen fehlen. Ein Wirkungsort ohne Ende wird bis zum Tod gezeichnet.
- **Einwohnerzahlen** gibt es meist nur für die letzten Jahre (Wolfenbüttel 2013–2025).
- **Bürgermeister** sind lückenhaft (Wolfenbüttel: einer mit Datum).
- Kleinere Orte (Steyr, Hallstatt) haben meist keine datierte Zugehörigkeit.

Abfragen und Darstellung:

- Nur Items mit P131 bzw. P276 **direkt** = Stadt; Items in Ortsteilen fehlen.
- `LIMIT 300` je Abfrage: Bei Großstädten ist die Auswahl unvollständig und zufällig.
- **Serien** werden am Namen erkannt: Ereignisse in der Stadt, deren Name ohne die
  Jahreszahl gleich ist („Deutsche Badmintonmeisterschaft 1980 – Herreneinzel“ →
  „Deutsche Badmintonmeisterschaft“, „water polo at the 1971 Mediterranean Games“ → „water
  polo at the Mediterranean Games“, Saisons wie „2008–09“), ab zwei Items und nur über
  aufeinanderfolgende Jahre (Lücke höchstens 2 Jahre). Eine Ausgabe = ein Jahr; Disziplinen
  zählen als eine Ausgabe. Datierte Einzelereignisse („am 7. Juni 1930“, „Vertrag von Paris
  (1991)“) zählen nicht. Wikidatas Serienmodell ist uneinheitlich (P179, P3450 oder „Ausgabe
  ist Instanz der Serie“, Serien teils als Klassen), deshalb dieser Weg. Wahlen alle paar
  Jahre bleiben dadurch einzeln; Ereignisse an der Stadt (P793) werden nie zusammengefasst.
- **Stadtbezirke** zählen nur für Bauwerke & Institutionen, nicht für Ereignisse und Personen.
  Maßgeblich ist die Verknüpfung in Wikidata: Ankara und Istanbul gelten dort als
  deckungsgleich mit ihrer Provinz, daher zählen auch weit entfernte Bezirke (z. B. Polatlı);
  für Bursa, Antalya, Gaziantep und Antakya sind keine Bezirke verknüpft (Stand 11/2026).
- **Themen** sind eine Näherung: Was keine passende Oberklasse hat, landet unter „Sonstiges“
  (Wolfenbüttel: 13 von 143 Einträgen, Stand 12/2026), und die Farbe nach dem spezifischsten
  Thema trifft nicht immer den Schwerpunkt (Lessing erscheint wegen seiner theologischen Arbeit
  violett). Europeana-Datengeber werden über Stichwörter im (englischen) Namen zugeordnet;
  allgemeine Aggregatoren wie die Deutsche Digitale Bibliothek zählen dabei nicht als Bibliothek.
- **Bürgermeister**, die auch als Person mit der Stadt verbunden sind (geboren, Wirkungsort),
  stehen zweimal in der Personen-Spur: einmal mit Amtszeit, einmal mit Lebens- bzw. Wirkungszeit.
- „Bauwerke & Institutionen“ enthält alles mit P131 und P571, also auch Vereine,
  Kunstwerke oder Kirchenausstattung.
- Große Städte brauchen beim ersten Aufruf auf WDQS bis zu ~30 s pro Abfrage, danach
  greift der Cache. Über QLever sind die Abfragen mit `wikibase:BestRank` langsamer
  (~10 s), aber stabil.
- Achse des Zeitstrahls: Jahre v. Chr. erscheinen astronomisch (`-500`), Monatsnamen
  englisch (moment.js ohne deutsche Locale im Paket). Tooltips und Tabelle sind deutsch.
- Die App startet im hellen Theme (`.streamlit/config.toml`). Wer in den Streamlit-
  Einstellungen auf dunkel wechselt: Der Zeitstrahl bleibt hell (eigenes iframe).

- **Vorgänger** kosten Ladezeit: je Vorgänger vier weitere Abfragen. Istanbul (3 Vorgänger)
  brauchte beim ersten Aufruf rund 2,5 Minuten, danach greift der Cache. Vorgänger ohne
  Gründungs-/Auflösungsdatum (Smyrna, Mogontiacum, Nova Roma) bekommen keinen Balken,
  ihre Einträge werden trotzdem geladen.
- **Einwohner-Spur**: Liegen alle Werte in den letzten Jahrzehnten, ist die Kurve in der
  Gesamtansicht sehr schmal; hineinzoomen.

## Bilder

Die Ansicht **Bilder** (`?ansicht=bilder`) zeigt ein Raster aus drei Quellen, 24 Bilder je
Seite, gemischt (je Quelle ein farbiges Badge), „Mehr laden“ holt die nächste Seite (nur das
Raster läuft neu, `st.fragment`). Gesucht wird erst, wenn die Ansicht offen ist.

| Quelle | Was | Key | Zeitraum | Themen |
|---|---|---|---|---|
| Europeana (`sources/europeana.py`) | Search API, `reusability=open`, nur mit Vorschaubild | ja (`[europeana] wskey`) | `qf=YEAR:[…]` | Datengeber (Facette `DATA_PROVIDER`) und `TYPE` |
| Deutsche Digitale Bibliothek (`sources/ddb.py`) | Suchindex der API 2.0, nur Digitalisate mit offener Lizenz | nein | `begin_time`/`end_time` | Sparten `sec_01`…`sec_07` |
| Wikimedia Commons (`sources/commons.py`) | Bilder (P18) der Einträge im Zeitstrahl (`bilder.rq`), Lizenz per `imageinfo` | nein | Datum des Eintrags | Themen des Eintrags |

- **Was gesucht wird:** ohne Auswahl die Stadt (mit dem Zeitraum aus der Sidebar, wenn er
  eingeschränkt ist); mit gewähltem Eintrag gezielt dieser: Epochen (Zugehörigkeit) und die
  Stadt selbst mit ihrem Zeitraum, Personen nach Namen, Bauwerke und Ereignisse nach Name +
  Stadt. Die Detailkarte hat dafür den Knopf „Bilder dazu“; im Raster lässt sich zwischen
  Eintrag und Stadt umschalten.
- **Nur frei nachnutzbare Bilder:** Public Domain, CC0, CC BY, CC BY-SA. Jedes Bild zeigt
  Lizenz (mit Link), Datengeber, Jahr bzw. Zeitraum und „Zum Objekt ↗“ (Original beim
  Datengeber; bei Europeana zusätzlich die Europeana-Seite). Ohne erkennbare Lizenz kein Bild.
- **Themen-Legende** filtert auch hier (serverseitig über Datengeber bzw. Sparten: Archiv, Mediathek und Museum gehören zu Museen); unter dem
  Raster stehen die Trefferzahlen je Thema aus den Facetten von Europeana und DDB.
- **Nur Bilder** (Schalter, Standard an): ohne Texte wie Drucke und Akten.
- **Nur Vorschaubilder** (Europeana-Thumbnail-API, DDB-IIIF mit 320 px, Commons `thumburl`);
  die lädt der Browser direkt von dort. Suchergebnisse bleiben 7 Tage im Datei-Cache, bereinigt
  auf die angezeigten Felder (Europeana schreibt den Key sonst in Tracking-Parameter).

## In der Nähe

Die Ansicht **In der Nähe** (`?ansicht=naehe`) übernimmt die Idee von
[Localpedia](https://edjefferson.com/localwiki/): Wikipedia-Artikel im Umkreis, hier
mit Zeit.

- **Mittelpunkt** ist immer die Stadt (P625); der Browser-Standort wird nie abgefragt.
- **Umkreis** 2,5 km (`naehe.RADIUS`); mindestens die 25 nächsten Artikel (bis 10 km),
  höchstens 500 (Regeln von Localpedia).
- **Daten**: ein Aufruf `generator=geosearch` im Wiki der Oberflächensprache liefert
  Artikel, Koordinaten, Entfernung, QID und Kurzbeschreibung (Wolfenbüttel: 264 Artikel in
  1,7 s); die Jahre (P571, P576, P585, P580, P582) holt `naehe_daten.rq` per `VALUES`.
  Beides 7 Tage gecacht; gefragt wird immer der volle Radius, gefiltert wird danach.
- **Karte** mit Kreis um den Mittelpunkt, Punkte gefärbt nach Epoche des Beginns; **Liste**
  nach Entfernung. Klick auf Punkt oder Zeile zeigt die Wikipedia-Zusammenfassung.
- **„Was stand hier um …?“** (Schalter, **standardmäßig an**, Jahresregler ab 1750): nur Orte,
  deren Beginn bekannt ist und die im gewählten Jahr nicht schon aufgelöst bzw. abgerissen
  waren. Ausgeschaltet erscheinen alle Orte im Umkreis.
- Grenzen: Viele Artikel haben in Wikidata kein Gründungs- oder Baujahr (Wolfenbüttel: 56
  von 264), sie fehlen beim Zeitpunkt. In großen Städten erreicht die Geosuche die 500 schon
  vor 10 km (Mainz: 6 km). Themenfilter wirken hier nicht (keine Klassenabfrage für die
  Artikel).

## Lizenz

Code: Apache-2.0 (siehe `LICENSE`). Daten: Wikidata (CC0), Texte: Wikipedia (CC BY-SA),
Bilder: Wikimedia Commons (Lizenz je Datei).
