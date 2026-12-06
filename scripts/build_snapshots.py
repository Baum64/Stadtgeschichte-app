"""Snapshots der Beispielstädte bauen: alles einmal vollständig laden, Cache-Inhalt speichern.

Aufruf (aus dem Repo-Ordner; fragt Wikidata wirklich ab, mit Pausen zwischen den Städten):

    .venv/bin/python scripts/build_snapshots.py                 # alle Beispielstädte, Deutsch
    .venv/bin/python scripts/build_snapshots.py Q4122 --merge   # eine Stadt, Fehlendes ergänzen
    .venv/bin/python scripts/build_snapshots.py --lang de en tr

Ergebnis: ``stadtgeschichte/snapshots/<QID>.json.gz`` (wird committet). Die App spielt die
Dateien beim Start in ihren Datei-Cache ein. Die Schlüssel hängen vom Abfragetext ab: Ändert
sich eine Abfrage, greift der Snapshot dafür nicht mehr, bis er neu gebaut ist.

``--merge``: Einträge eines vorhandenen Snapshots bleiben, wenn sie diesmal fehlschlagen
(Wikidata ist oft überlastet); erfolgreiche Abfragen ersetzen sie.
"""

from __future__ import annotations

import argparse
import logging
import sys
import tempfile
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from stadtgeschichte import snapshot  # noqa: E402
from stadtgeschichte.http import FileCache  # noqa: E402
from stadtgeschichte.loader import Loader  # noqa: E402
from stadtgeschichte.wikidata import OPTIONAL_CATEGORIES, QID_RE, Config, WikidataClient  # noqa: E402

log = logging.getLogger("snapshots")


def config() -> Config:
    secrets = ROOT / ".streamlit" / "secrets.toml"
    data = tomllib.loads(secrets.read_text(encoding="utf-8")).get("wikidata", {}) if secrets.exists() else {}
    cfg = Config.from_mapping(data)
    cfg.app_name += "-Snapshots"
    return cfg


def build(qid: str, langs: list[str], merge: bool, timeout: float) -> None:
    path = snapshot.SNAPSHOT_DIR / f"{qid}.json.gz"
    cache = FileCache(Path(tempfile.mkdtemp(prefix="snapshot-")) / "c.sqlite")
    old = snapshot.read(path)["entries"] if merge and path.exists() else []
    started = time.monotonic()
    errors: dict[str, str] = {}
    for lang in langs:
        job = Loader(WikidataClient(config(), cache=cache)).job(qid, tuple(OPTIONAL_CATEGORIES), lang)
        if not job.wait(timeout):
            log.warning("%s/%s: nach %.0f s nicht fertig, speichere den Stand", qid, lang, timeout)
        for name, msg in job.view()[1].items():
            errors[f"{lang}:{name}"] = msg
            log.warning("%s/%s %s: %s", qid, lang, name, msg)
    entries = {e[0]: e for e in old}
    entries.update({e[0]: e for e in cache.export()})
    snapshot.save(path, list(entries.values()), qid=qid, langs=langs, errors=sorted(errors))
    log.info("%s: %d Einträge (%d neu), %.0f KiB, %.0f s, Fehler: %s", qid, len(entries), len(cache.export()),
             path.stat().st_size / 1024, time.monotonic() - started, ", ".join(sorted(errors)) or "keine")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("qids", nargs="*", help="Standard: die Beispielstädte (snapshot.EXAMPLES)")
    ap.add_argument("--lang", nargs="+", default=["de"])
    ap.add_argument("--merge", action="store_true", help="vorhandene Einträge behalten, wenn sie fehlschlagen")
    ap.add_argument("--pause", type=float, default=20.0, help="Sekunden zwischen den Städten")
    ap.add_argument("--timeout", type=float, default=600.0)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("stadtgeschichte").setLevel(logging.WARNING)
    qids = [q.upper() for q in args.qids] or list(snapshot.EXAMPLES.values())
    for i, qid in enumerate(qids):
        if not QID_RE.match(qid):
            sys.exit(f"Keine QID: {qid}")
        if i:
            time.sleep(args.pause)
        build(qid, args.lang, args.merge, args.timeout)


if __name__ == "__main__":
    main()
