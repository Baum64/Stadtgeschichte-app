"""Ladezeiten je Quelle messen, ohne Streamlit.

Aufruf (aus dem Repo-Ordner):

    .venv/bin/python scripts/benchmark.py Q4122 Q2773
    .venv/bin/python scripts/benchmark.py Q4122 --no-serial      # nur Gesamtablauf
    .venv/bin/python scripts/benchmark.py Q4122 --markdown out.md

Drei Messungen je Stadt:

1. **Seriell je Quelle (kalt)**: jede SPARQL-Kategorie und Folgeabfrage einzeln, mit
   eigenem Zähler: Dauer, Anzahl HTTP-Requests, Treffer (Zeilen / Items), Bytes, Endpunkt.
   Zeigt, wo die Zeit hingeht. Der Query Service cacht POST-Abfragen nicht; QLever hat
   einen eigenen Ergebnis-Cache, dort kann ein zweiter Lauf schneller sein.
2. **Ladeablauf wie in der App (kalt)**: ``Loader``/``LoadJob`` mit frischem Cache, parallel
   wie in der App. Zeit bis Stufe "erste Ergebnisse" (Zeitstrahl sichtbar) und bis komplett.
3. **Ladeablauf warm (Speicher)**: derselbe ``Loader`` noch einmal (In-Prozess-Cache, wie ein
   zweiter Aufruf derselben Stadt in der laufenden App), dazu ``build_timeline`` + ``vis_items``
   (Rechenzeit ohne Netz).
4. **Ladeablauf warm (Datei)**: neuer Client und neuer ``Loader`` auf derselben Cache-Datei,
   wie nach einem Neustart der App. Der Datei-Cache liegt in einem temporären Verzeichnis
   (der Cache der App bleibt unberührt); die kalte Messung füllt ihn.

Der User-Agent folgt der Wikimedia-Richtlinie über ``.streamlit/secrets.toml`` ([wikidata]
contact), sonst mit dem Platzhalter der App. Es werden keine Antworten gespeichert.
"""

from __future__ import annotations

import argparse
import logging
import sys
import tempfile
import threading
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from stadtgeschichte.http import FileCache  # noqa: E402
from stadtgeschichte.loader import COMPLETE, FIRST, Loader  # noqa: E402
from stadtgeschichte.timeline import vis_items  # noqa: E402
from stadtgeschichte.wikidata import (  # noqa: E402
    CATEGORIES,
    PREDECESSOR_CATEGORIES,
    Config,
    WikidataClient,
    WikidataError,
    build_timeline,
    district_qids,
    endpoint_name,
    fetch_athletes,
    fetch_category,
    fetch_district_buildings,
    fetch_districts,
    fetch_fields,
    fetch_predecessors,
    fetch_series,
    field_candidates,
    needs_district_search,
    person_candidates,
    predecessor_qids,
    series_candidates,
)

log = logging.getLogger("benchmark")


# --------------------------------------------------------------------------------------
# Zählende HTTP-Session
# --------------------------------------------------------------------------------------


@dataclass
class Counter:
    requests: int = 0
    bytes: int = 0
    statuses: list[int] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, status: int, size: int) -> None:
        with self.lock:
            self.requests += 1
            self.bytes += size
            self.statuses.append(status)

    def reset(self) -> None:
        with self.lock:
            self.requests, self.bytes, self.statuses = 0, 0, []


class CountingSession(requests.Session):
    """Zählt Requests und Bytes der Antworten (unkomprimierter Inhalt)."""

    def __init__(self, counter: Counter):
        super().__init__()
        self.counter = counter

    def request(self, *args, **kwargs):  # type: ignore[override]
        r = super().request(*args, **kwargs)
        self.counter.add(r.status_code, len(r.content))
        return r


def make_client(counter: Counter, cache: FileCache | None = None) -> WikidataClient:
    secrets = ROOT / ".streamlit" / "secrets.toml"
    data = {}
    if secrets.exists():
        data = tomllib.loads(secrets.read_text(encoding="utf-8")).get("wikidata", {})
    cfg = Config.from_mapping(data)
    cfg.app_name = (cfg.app_name or "StadtgeschichteApp") + "-Benchmark"
    return WikidataClient(cfg, session=CountingSession(counter), cache=cache)


# --------------------------------------------------------------------------------------
# Messungen
# --------------------------------------------------------------------------------------


@dataclass
class Row:
    city: str
    source: str
    seconds: float
    requests: int
    rows: int
    items: int
    kbytes: float
    endpoint: str
    note: str = ""


def _items(rows: list[dict]) -> int:
    for key in ("item", "stmt", "pre", "top", "series", "field"):
        found = {r[key]["value"] for r in rows if key in r}
        if found:
            return len(found)
    return len(rows)


def measure(city: str, source: str, counter: Counter, fn) -> tuple[Row, object]:
    counter.reset()
    started = time.perf_counter()
    try:
        res = fn()
        note = ""
    except WikidataError as e:
        res, note = None, f"Fehler: {str(e)[:80]}"
    seconds = time.perf_counter() - started
    rows = res.rows if res is not None else []
    row = Row(city, source, seconds, counter.requests, len(rows), _items(rows), counter.bytes / 1024,
              endpoint_name(res.endpoint) if res is not None and res.endpoint else "–", note)
    log.info("%s %-28s %6.2f s  %d req  %5d Zeilen  %7.1f KiB  %s %s", city, source, row.seconds,
             row.requests, row.rows, row.kbytes, row.endpoint, note)
    return row, res


def serial(qid: str, counter: Counter, client: WikidataClient, with_optional: bool) -> list[Row]:
    out: list[Row] = []
    results = {}
    names = [n for n in CATEGORIES if with_optional or n not in ("buergermeister", "sport")]
    for name in names:
        row, res = measure(qid, name, counter, lambda n=name: fetch_category(qid, n, client))
        out.append(row)
        if res is not None:
            results[name] = res
    if "sport" in results:
        row, res = measure(qid, "serien", counter,
                           lambda: fetch_series(series_candidates(results["sport"].rows), client))
        out.append(row)
    if needs_district_search(results.get("bauwerke"), results.get("einwohner")):
        row, res = measure(qid, "bezirke", counter, lambda: fetch_districts(qid, client))
        out.append(row)
        if res is not None:
            row, res2 = measure(qid, "bauwerke_bezirke", counter,
                                lambda: fetch_district_buildings(district_qids(res.rows), client))
            out.append(row)
            if res2 is not None:
                results["bauwerke_bezirke"] = res2
    row, pre = measure(qid, "vorgaenger", counter, lambda: fetch_predecessors(qid, client))
    out.append(row)
    if pre is not None:
        for p in predecessor_qids(pre.rows):
            for name in PREDECESSOR_CATEGORIES:
                row, res = measure(qid, f"{name}@{p}", counter, lambda n=name, q=p: fetch_category(q, n, client))
                out.append(row)
                if res is not None:
                    results[f"{name}@{p}"] = res
    row, _ = measure(qid, "sportler", counter, lambda: fetch_athletes(person_candidates(results), client))
    out.append(row)
    row, _ = measure(qid, "felder", counter, lambda: fetch_fields(field_candidates(results), client))
    out.append(row)
    return out


@dataclass
class Flow:
    city: str
    label: str
    first: float
    complete: float
    requests: int
    kbytes: float
    entries: int
    build_ms: float
    errors: int


def flow(qid: str, loader: Loader, counter: Counter, label: str, timeout: float) -> Flow:
    counter.reset()
    started = time.perf_counter()
    job = loader.job(qid, (), "de")
    first = None
    while time.perf_counter() - started < timeout:
        stage = job.stage()
        if first is None and stage >= FIRST:
            first = time.perf_counter() - started
        if stage == COMPLETE:
            break
        time.sleep(0.02)
    complete = time.perf_counter() - started
    if first is None:
        first = complete
    results, errors, _stage = job.view()
    t0 = time.perf_counter()
    tl = build_timeline(qid, results, errors)
    vis_items(tl.sorted_entries(), True, tl.has_fields)
    build_ms = (time.perf_counter() - t0) * 1000
    f = Flow(qid, label, first, complete, counter.requests, counter.bytes / 1024, len(tl.entries), build_ms,
             len(tl.errors))
    log.info("%s %s: erste Stufe %.2f s, komplett %.2f s, %d req, %.0f KiB, %d Einträge, build %.0f ms, %d Fehler",
             qid, label, f.first, f.complete, f.requests, f.kbytes, f.entries, f.build_ms, f.errors)
    for name, message in tl.errors.items():
        log.warning("%s %s: Fehler in %s: %s", qid, label, name, message[:160])
    return f


# --------------------------------------------------------------------------------------
# Ausgabe
# --------------------------------------------------------------------------------------


def markdown(serial_rows: list[Row], flows: list[Flow]) -> str:
    lines = []
    if serial_rows:
        lines += ["### Je Quelle, seriell, kalt", "",
                  "| Stadt | Quelle | Dauer (s) | Requests | Zeilen | Items | KiB | Endpunkt | Hinweis |",
                  "|---|---|---:|---:|---:|---:|---:|---|---|"]
        for r in serial_rows:
            lines.append(f"| {r.city} | {r.source} | {r.seconds:.2f} | {r.requests} | {r.rows} | {r.items} | "
                         f"{r.kbytes:.1f} | {r.endpoint} | {r.note} |")
        by_city: dict[str, list[Row]] = {}
        for r in serial_rows:
            by_city.setdefault(r.city, []).append(r)
        lines += [""] + [
            f"Summe seriell {c}: {sum(r.seconds for r in rs):.1f} s, {sum(r.requests for r in rs)} Requests, "
            f"{sum(r.kbytes for r in rs) / 1024:.2f} MiB" for c, rs in by_city.items()
        ] + [""]
    lines += ["### Ladeablauf wie in der App (parallel)", "",
              "| Stadt | Lauf | bis Zeitstrahl (s) | bis komplett (s) | Requests | KiB | Einträge | "
              "build_timeline + vis_items (ms) | Fehler |",
              "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for f in flows:
        lines.append(f"| {f.city} | {f.label} | {f.first:.2f} | {f.complete:.2f} | {f.requests} | {f.kbytes:.0f} | "
                     f"{f.entries} | {f.build_ms:.0f} | {f.errors} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("qids", nargs="+", help="Stadt-QIDs, z. B. Q4122")
    ap.add_argument("--no-serial", action="store_true", help="nur den Ladeablauf messen")
    ap.add_argument("--optional", action="store_true", help="seriell auch Bürgermeister und Sport messen")
    ap.add_argument("--timeout", type=float, default=300.0, help="Obergrenze je Ladeablauf in s")
    ap.add_argument("--markdown", type=Path, help="Tabelle zusätzlich in diese Datei schreiben")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING if args.quiet else logging.INFO,
                        format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("stadtgeschichte").setLevel(logging.WARNING)

    counter = Counter()
    client = make_client(counter)
    serial_rows: list[Row] = []
    flows: list[Flow] = []
    tmp = Path(tempfile.mkdtemp(prefix="stadtgeschichte-benchmark-"))
    for qid in (q.upper() for q in args.qids):
        if not args.no_serial:
            serial_rows += serial(qid, counter, client, args.optional)
        cache_path = tmp / f"{qid}.sqlite"
        loader = Loader(make_client(counter, FileCache(cache_path)))  # leerer Cache = kalt
        flows.append(flow(qid, loader, counter, "kalt", args.timeout))
        flows.append(flow(qid, loader, counter, "warm (Speicher)", args.timeout))
        restarted = Loader(make_client(counter, FileCache(cache_path)))  # wie nach einem Neustart
        flows.append(flow(qid, restarted, counter, "warm (Datei)", args.timeout))
    text = markdown(serial_rows, flows)
    print(text)
    if args.markdown:
        args.markdown.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
