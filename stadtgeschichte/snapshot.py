"""Snapshots: vorab geladene Cache-Einträge für die Beispielstädte, im Repo mitgeliefert.

Ein Snapshot ist der Inhalt des Datei-Caches nach dem vollständigen Laden einer Stadt
(``scripts/build_snapshots.py``), als gzip-komprimiertes JSON. Die App spielt beim Start alle
Snapshots in den Datei-Cache ein (``load_all``), ohne neuere Einträge zu überschreiben. So
erscheinen die Beispielstädte auch nach einem Neuaufbau auf Streamlit Cloud sofort; ältere
Snapshots werden angezeigt und im Hintergrund erneuert (``WikidataClient.sparql``).

Inhalt: nur öffentliche Antworten von Wikidata (CC0), keine Keys (SPARQL braucht keine).
"""

from __future__ import annotations

import gzip
import json
import logging
import time
from pathlib import Path

from .http import FileCache

log = logging.getLogger(__name__)

SNAPSHOT_DIR = Path(__file__).parent / "snapshots"
FORMAT = 1
# Beispielstädte der Startseite; für sie liegen Snapshots im Repo
EXAMPLES: dict[str, str] = {"Wolfenbüttel": "Q4122", "Steyr": "Q260320", "Mainz": "Q1720", "Izmir": "Q35997"}


def save(path: Path, entries: list, **meta) -> None:
    """Einträge (wie ``FileCache.export``) mit Metadaten als ``.json.gz`` schreiben."""
    data = {"format": FORMAT, "created": time.time(), **meta,
            "entries": [list(e) for e in sorted(entries, key=lambda e: e[0])]}
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    # mtime=0: gleicher Inhalt ergibt dieselbe Datei (keine unnötigen Git-Änderungen)
    with gzip.GzipFile(path, "wb", compresslevel=9, mtime=0) as f:
        f.write(raw)


def read(path: Path) -> dict:
    with gzip.open(path, "rb") as f:
        data = json.loads(f.read())
    if data.get("format") != FORMAT:
        raise ValueError(f"Unbekanntes Snapshot-Format in {path.name}: {data.get('format')!r}")
    return data


def load_all(cache: FileCache | None, directory: Path = SNAPSHOT_DIR) -> int:
    """Alle Snapshots in den Datei-Cache einspielen. Rückgabe: übernommene Einträge."""
    if cache is None or not cache.enabled or not directory.is_dir():
        return 0
    taken = 0
    for path in sorted(directory.glob("*.json.gz")):
        try:
            taken += cache.seed(read(path)["entries"])
        except (OSError, ValueError, KeyError) as e:
            log.warning("Snapshot %s nicht lesbar: %s", path.name, e)
    log.info("Snapshots: %d Einträge in den Datei-Cache übernommen", taken)
    return taken
