# Test-Fixtures

Echte SPARQL-Antworten (JSON, `application/sparql-results+json`) vom Wikidata Query
Service, abgerufen am 29.11.2026 mit den Abfragen aus `stadtgeschichte/queries/`.

| Datei | Inhalt |
|---|---|
| `wolfenbuettel_<kategorie>.json` | alle Kategorien für Wolfenbüttel (Q4122), inkl. `personen` und `sport` (Ereignisse mit Sportart, getrennt von `ereignisse_in`) |
| `wolfenbuettel_einwohner_qlever.json` | dieselbe Einwohner-Abfrage über qlever.dev, zum Test der Formatunterschiede (`51569.0`, Datum ohne `+`) |
| `wolfenbuettel_wbsearch.json` | `wbsearchentities` für „Wolfenbüttel“ (nur id, label, description; enthält u. a. eine Einrichtung „Wolfenbüttel“ in Suriname) |
| `wolfenbuettel_suche.json` | `suche.rq` mit diesen 20 Kandidaten (Filter DE/AT + menschliche Siedlung) |
| `mainz_stammdaten.json`, `mainz_ereignisse_an.json` | Mainz (Q1720): P793-Ereignisse, Gründung 12 v. Chr., Geschichtsartikel (P2184) |
| `braunschweig_sport.json`, `braunschweig_serien.json` | Braunschweig (Q2773): 64 Sportereignisse mit Serien (Women's Open, Badminton-DM …) und die Serien-Folgeabfrage |
| `izmir_<kategorie>.json`, `izmir_serien.json`, `izmir_suche.json`, `izmir_wbsearch.json` | Izmir (Q35997, Türkei): alle Kategorien, türkische Artikel als Rückfall, Gründung 4. Jahrtausend v. Chr. |
| `antakya_stammdaten.json`, `antakya_bauwerke.json`, `antakya_vorgaenger.json`, `antakya_<kategorie>@Q200441.json` | Antakya (Q80561) mit Vorgänger Antiochia am Orontes (Q200441) und dessen Ereignissen, Bauwerken, Personen |
| `wolfenbuettel_serien.json` | Serien-Folgeabfrage für Wolfenbüttel (nur Schwimm-DM 1953) |

Neu abrufen: `load_query(name, qid="Q4122")` aus `stadtgeschichte.wikidata` an den Endpunkt
schicken und die Antwort hier speichern. Ändert sich Wikidata, müssen ggf. die erwarteten
Werte in `tests/test_parse.py` angepasst werden.
