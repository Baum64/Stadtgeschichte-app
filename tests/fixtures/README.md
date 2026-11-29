# Test-Fixtures

Echte SPARQL-Antworten (JSON, `application/sparql-results+json`) vom Wikidata Query
Service, abgerufen am 29.11.2026 mit den Abfragen aus `stadtgeschichte/queries/`.

| Datei | Inhalt |
|---|---|
| `wolfenbuettel_<kategorie>.json` | alle sieben Kategorien für Wolfenbüttel (Q4122) |
| `wolfenbuettel_einwohner_qlever.json` | dieselbe Einwohner-Abfrage über qlever.dev, zum Test der Formatunterschiede (`51569.0`, Datum ohne `+`) |
| `wolfenbuettel_wbsearch.json` | `wbsearchentities` für „Wolfenbüttel“ (nur id, label, description; enthält u. a. eine Einrichtung „Wolfenbüttel“ in Suriname) |
| `wolfenbuettel_suche.json` | `suche.rq` mit diesen 20 Kandidaten (Filter DE/AT + menschliche Siedlung) |
| `mainz_stammdaten.json`, `mainz_ereignisse_an.json` | Mainz (Q1720): P793-Ereignisse, Gründung 12 v. Chr., Geschichtsartikel (P2184) |

Neu abrufen: `load_query(name, qid="Q4122")` aus `stadtgeschichte.wikidata` an den Endpunkt
schicken und die Antwort hier speichern. Ändert sich Wikidata, müssen ggf. die erwarteten
Werte in `tests/test_parse.py` angepasst werden.
