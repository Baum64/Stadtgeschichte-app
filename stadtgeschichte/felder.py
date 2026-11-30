"""Fachgebiete von Personen, Ereignissen und Bauwerken (Farbe im Zeitstrahl).

Grundlage sind Berufe (P106) und Typen (P31) in Wikidata samt Oberklassen (P279*),
siehe ``queries/felder.rq``. Wikidata kennt oft mehrere Gebiete; für die Farbe zählt
genau eines (``assign_field``), Tooltip, Details und Tabelle nennen alle.
"""

from __future__ import annotations

from collections import Counter, defaultdict

# Schlüssel -> (Titel, Farbe), in der Reihenfolge der Legende. Die vier Farben bleiben auch
# bei Rot-Grün-Schwäche paarweise unterscheidbar.
FIELDS: dict[str, tuple[str, str]] = {
    "wissenschaft": ("Wissenschaft & Ingenieurwesen", "#008a17"),
    "politik": ("Politik", "#ee7fac"),
    "religion": ("Religion", "#6a4ce2"),
    "kunstsport": ("Kunst & Sport", "#f2a600"),
}
NO_FIELD_TITLE = "Ohne Zuordnung"
NO_FIELD_COLOR = "#8a8a8a"
# Spuren, deren Einträge nach Fachgebiet gefärbt werden; Sport gehört immer zu "kunstsport".
FIELD_GROUPS = ("personen", "ereignisse", "sport", "bauwerke")

# Wurzelklassen: QID -> Merkmal. Neben den Gebieten gibt es Sondermerkmale:
#   lehre         Hochschullehrer: Wissenschaft nur, wenn sonst nichts passt
#   adel          Adel und Militär: Politik nur, wenn sonst nichts passt
#   museum        Museum: Kunst, außer es ist (auch) ein Natur- oder Technikmuseum
#   naturtechnik  Natur-, Technik-, Wissenschafts- und Verkehrsmuseen: Wissenschaft
OCCUPATION_ROOTS: dict[str, str] = {
    # Wissenschaftler, Ingenieur, Erfinder, Forscher, Arzt, Architekt
    **dict.fromkeys(("Q901", "Q81096", "Q205375", "Q1650915", "Q39631", "Q42973"), "wissenschaft"),
    "Q1622272": "lehre",
    # Politiker, Diplomat, Monarch
    **dict.fromkeys(("Q82955", "Q193391", "Q116"), "politik"),
    # Aristokrat, Militärangehöriger
    **dict.fromkeys(("Q2478141", "Q47064"), "adel"),
    # Geistlicher, Theologe, Missionar, Mönch
    **dict.fromkeys(("Q2259532", "Q1234713", "Q219477", "Q733786"), "religion"),
    # Künstler, bildender Künstler (hängt nicht unter "Künstler"), Schriftsteller, Musiker,
    # Schauspieler, Sportler, Trainer
    **dict.fromkeys(("Q483501", "Q3391743", "Q36180", "Q639669", "Q33999", "Q2066131", "Q41583"), "kunstsport"),
}
TYPE_ROOTS: dict[str, str] = {
    # Universität, Forschungseinrichtung, Bibliothek, Observatorium, Schule, Brücke,
    # Staudamm, Bahnhof, Kraftwerk
    **dict.fromkeys(("Q3918", "Q31855", "Q7075", "Q62832", "Q3914", "Q12280", "Q12323", "Q55488", "Q159719"),
                    "wissenschaft"),
    # Naturkunde-, Technik-, Wissenschafts-, Verkehrsmuseum, Science Center
    **dict.fromkeys(("Q1970365", "Q2398990", "Q588140", "Q2516357", "Q3499307"), "naturtechnik"),
    "Q33506": "museum",
    # Regierungsgebäude, Rathaus, Wahl, Partei, Vertrag, Aufstand, Krieg, Schlacht,
    # Belagerung, Protest
    **dict.fromkeys(("Q16831714", "Q543654", "Q40231", "Q7278", "Q131569", "Q124734", "Q198", "Q178561",
                     "Q188055", "Q273120"), "politik"),
    # religiöses Gebäude, Kirche, Kloster, Moschee, Synagoge, Glaubensgemeinschaft
    **dict.fromkeys(("Q24398318", "Q16970", "Q44613", "Q32815", "Q34627", "Q1530022"), "religion"),
    # Theater, Opernhaus, Sportstätte, Sportverein, Skulptur, Festival, Ausstellung,
    # Sportwettbewerb, Kino, Denkmal
    **dict.fromkeys(("Q24354", "Q153562", "Q1076486", "Q847017", "Q860861", "Q132241", "Q464980",
                     "Q16510064", "Q41253", "Q4989906"), "kunstsport"),
}


def assign_field(classes: list[set[str]]) -> tuple[str, tuple[str, ...]]:
    """(Gebiet für die Farbe, alle Gebiete mit dem gewählten vorn); ("", ()) ohne Treffer.

    ``classes``: je Beruf bzw. Typ eines Items die Merkmale seiner Wurzelklassen.
    Rangfolge: Religion vor Politik vor der Mehrheit aus Kunst & Sport und Wissenschaft
    (Gleichstand: Kunst & Sport); danach nur Hochschullehrer, zuletzt Adel/Militär.
    """
    science_museum = any("naturtechnik" in tags for tags in classes)
    counts: Counter[str] = Counter()
    teacher = noble = False
    for tags in classes:
        if "lehre" in tags:
            teacher = True
            continue
        found = tags & FIELDS.keys()
        if "naturtechnik" in tags or ("museum" in tags and science_museum):
            found = (found - {"kunstsport"}) | {"wissenschaft"}
        elif "museum" in tags:
            found = found | {"kunstsport"}
        counts.update(found)
        noble = noble or ("adel" in tags and not found)
    if "religion" in counts:
        best = "religion"
    elif "politik" in counts:
        best = "politik"
    elif counts:
        best = "kunstsport" if counts["kunstsport"] >= counts["wissenschaft"] else "wissenschaft"
    elif teacher:
        best = "wissenschaft"
    elif noble:
        best = "politik"
    else:
        return "", ()
    everything = set(counts) | ({"wissenschaft"} if teacher else set()) | ({"politik"} if noble else set())
    return best, (best, *(f for f in FIELDS if f in everything and f != best))


def parse_fields(rows: list[dict]) -> dict[str, tuple[str, tuple[str, ...]]]:
    """Zeilen aus ``felder.rq`` (item, x = Beruf/Typ, tag) -> QID: Ergebnis von ``assign_field``."""
    items: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for row in rows:
        item, x, tag = (row.get(k, {}).get("value", "") for k in ("item", "x", "tag"))
        if item and x and tag:
            items[item.rsplit("/", 1)[-1]][x].add(tag)
    out = {}
    for qid, classes in items.items():
        result = assign_field(list(classes.values()))
        if result[0]:
            out[qid] = result
    return out
