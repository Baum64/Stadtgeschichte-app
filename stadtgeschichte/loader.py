"""Paralleles Laden im Hintergrund, damit die App in Stufen anzeigen kann.

Ein ``LoadJob`` lädt alles für eine Stadt: die Kategorien gleichzeitig, dazu die undatierten
Bauwerke für die Karte, Folgeabfragen (Bezirke, Vorgänger, Sportler, Fachgebiete), sobald ihre
Voraussetzungen da sind. Stufen:

- ``EARLY``: Stammdaten sind da und ``FIRST_STAGE_PATIENCE`` ist vorbei (Kopf der Seite).
- ``FIRST``: die schnellen Kategorien in ``FIRST_STAGE`` (Zugehörigkeit, Ereignisse an der
  Stadt, Einwohner): Zeitstrahl mit ersten Einträgen.
- ``MAIN``: alle Kategorien (auch die langsamen: Personen, Ereignisse, Bauwerke).
- ``COMPLETE``: auch die Folgeabfragen (Bezirke, Vorgänger-Einträge, Sportler, Fachgebiete).

Die App baut die Seite bei jedem Stufenwechsel einmal neu auf. Die Threads rufen kein
Streamlit auf.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import Callable

from .i18n import use_lang
from .wikidata import (
    OPTIONAL_CATEGORIES,
    PREDECESSOR_CATEGORIES,
    SparqlResult,
    WikidataClient,
    WikidataError,
    ddb_item_candidates,
    district_qids,
    fame_candidates,
    fetch_athletes,
    fetch_category,
    fetch_ddb_items,
    fetch_district_buildings,
    fetch_districts,
    fetch_fame,
    fetch_fields,
    fetch_local,
    fetch_predecessors,
    fetch_undated,
    fetch_series,
    field_candidates,
    local_candidates,
    local_languages,
    needs_district_search,
    person_candidates,
    predecessor_qids,
    series_candidates,
)

# Der Wikidata Query Service erlaubt 5 gleichzeitige Abfragen je IP-Adresse, und alle
# Sitzungen der App teilen sich eine (http.HOST_LIMITS sichert das zusätzlich ab). Je Stadt
# 4: die langsame Personen-Abfrage belegt einen Platz, drei bleiben für die schnellen.
MAX_PARALLEL = 5
PARALLEL_PER_JOB = 4

# Reihenfolge, in der die Kategorien starten: die langsamste (Personen, 10–45 s) sofort,
# daneben die schnellen der ersten Stufe, dann die übrigen.
BASE_ORDER = ("stammdaten", "personen", "zugehoerigkeit", "ereignisse_an", "einwohner",
              "ereignisse_in", "bauwerke", "vorgaenger")
# Erste Stufe: nur Abfragen, die meist in wenigen Sekunden antworten (Messung 06.12.2026)
FIRST_STAGE = ("stammdaten", "zugehoerigkeit", "ereignisse_an", "einwohner")
# Hängt eine Abfrage der ersten Stufe, wird nach dieser Zeit gezeigt, was da ist
# (Stammdaten müssen immer da sein, sonst fehlt der Kopf der Seite).
FIRST_STAGE_PATIENCE = 3.0

# Ladestufen eines Jobs, aufsteigend
WAITING, EARLY, FIRST, MAIN, COMPLETE = range(5)

QUERY_TTL = 24 * 3600
ERROR_TTL = 60  # Ladevorgänge mit Fehlern früher wiederholen

# Herkunft eines Ergebnisses im Speicher des Prozesses (die übrigen kommen aus http.py)
MEMORY = "speicher"


@dataclass(frozen=True)
class Step:
    """Diagnose einer Abfrage im Ladevorgang.

    ``finished_after``: Sekunden ab Start des Jobs bis zum Ergebnis (mit Wartezeit in der
    Warteschlange); ``seconds``: Dauer der Anfrage selbst (0 aus einem Cache).
    """

    name: str
    ok: bool
    cache: str  # "netz", "datei", "veraltet", "speicher" oder "" (Fehler)
    seconds: float
    finished_after: float
    rows: int
    endpoint: str
    error: str = ""


class QueryCache:
    """Führt Abfragen in einem gemeinsamen Thread-Pool aus und merkt sich die Ergebnisse.

    Läuft dieselbe Abfrage schon, wird auf sie gewartet. Fehler werden nicht gespeichert.
    """

    def __init__(self, workers: int = MAX_PARALLEL, ttl: float = QUERY_TTL):
        self.ttl = ttl
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="wikidata")
        self._entries: dict[tuple, tuple[float, Future]] = {}
        self._lock = threading.Lock()

    def submit(self, key: tuple, lang: str, fn: Callable[[], SparqlResult]) -> Future:
        return self.lookup_or_submit(key, lang, fn)[0]

    def lookup_or_submit(self, key: tuple, lang: str, fn: Callable[[], SparqlResult]) -> tuple[Future, bool]:
        """(Future, ob es schon im Speicher lag bzw. lief)."""

        def run() -> SparqlResult:
            with use_lang(lang):  # Namen und Fehlertexte hängen von der Sprache ab
                return fn()

        key = (lang, *key)
        with self._lock:
            now = time.monotonic()
            entry = self._entries.get(key)
            if entry:
                created, future = entry
                failed = future.done() and future.exception() is not None
                if not failed and now - created < self.ttl:
                    return future, True
            future = self._pool.submit(run)
            self._entries[key] = (now, future)
            return future, False

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


class LoadJob:
    """Lädt alle Daten einer Stadt in einem eigenen Thread."""

    def __init__(self, qid: str, optional: tuple[str, ...], lang: str,
                 client: WikidataClient, queries: QueryCache):
        self.qid, self.lang = qid, lang
        self._client, self._queries = client, queries
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._results: dict[str, SparqlResult] = {}
        self._errors: dict[str, str] = {}
        self._finished: set[str] = set()
        self._shown: tuple[dict, dict, int] | None = None
        self._queue: deque[tuple[str, tuple, Callable[[], SparqlResult]]] = deque()
        self._running: dict[Future, str] = {}
        self._reused: set[str] = set()
        self._steps: dict[str, Step] = {}
        self.started = time.monotonic()
        self.ended = 0.0
        self._main = (*BASE_ORDER, *(n for n in OPTIONAL_CATEGORIES if n in optional))
        for name in self._main:
            if name == "vorgaenger":
                self._add(name, (name, qid), lambda: fetch_predecessors(qid, client))
            else:
                self._add_category(name, qid, name)
        # Nur für die Karte; zählt nicht zu den Stufen, muss aber vor den Themen fertig sein
        self._add("bauwerke_undatiert", ("bauwerke_undatiert", qid), lambda: fetch_undated(qid, client))
        threading.Thread(target=self._run, name=f"laden-{qid}", daemon=True).start()

    # -- Zustand für die Oberfläche ------------------------------------------------------

    @property
    def done(self) -> bool:
        return self._done.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        return self._done.wait(timeout)

    def stage(self) -> int:
        with self._lock:
            return self._stage()

    def _stage(self) -> int:
        if self.done:
            return COMPLETE
        if "stammdaten" not in self._finished:
            return WAITING
        if self._finished.issuperset(self._main):
            return MAIN
        if self._finished.issuperset(FIRST_STAGE):
            return FIRST
        return EARLY if time.monotonic() - self.started >= FIRST_STAGE_PATIENCE else WAITING

    def view(self) -> tuple[dict[str, SparqlResult], dict[str, str], int]:
        """(Ergebnisse, Fehler, Stufe). Innerhalb einer Stufe bleibt es beim Stand des ersten
        Aufrufs, damit sich der Zeitstrahl nicht bei jeder fertigen Abfrage neu aufbaut.
        """
        with self._lock:
            stage = self._stage()
            if stage == COMPLETE or self._shown is None or stage > self._shown[2]:
                self._shown = (dict(self._results), dict(self._errors), stage)
            results, errors, stage = self._shown
            return dict(results), dict(errors), stage

    def diagnostics(self) -> list[Step]:
        """Je Abfrage: Herkunft, Dauer, Treffer, Endpunkt, Fehler (Reihenfolge des Eintreffens)."""
        with self._lock:
            return list(self._steps.values())

    def progress(self) -> tuple[float, list[str]]:
        """Anteil der bisher bekannten Abfragen, die fertig sind, und die laufenden."""
        with self._lock:
            running = list(self._running.values())
            total = len(self._finished) + len(running) + len(self._queue)
            return (len(self._finished) / total if total else 0.0), running

    # -- Ablauf --------------------------------------------------------------------------

    def _add(self, name: str, key: tuple, fn: Callable[[], SparqlResult]) -> None:
        self._queue.append((name, key, fn))

    def _add_category(self, result_name: str, qid: str, category: str) -> None:
        client = self._client
        self._add(result_name, ("kategorie", qid, category), lambda: fetch_category(qid, category, client))

    def _add_list(self, name: str, qids: list[str], fetch) -> None:
        client = self._client
        self._add(name, (name, tuple(qids)), lambda: fetch(qids, client))

    def _run(self) -> None:
        try:
            self._drain()
            # Zum Schluss, denn alle brauchen alle geladenen Personen, Ereignisse, Bauwerke
            with self._lock:
                self._add_list("sportler", person_candidates(self._results), fetch_athletes)
                self._add_list("felder", field_candidates(self._results), fetch_fields)
                self._add_list("bekanntheit", fame_candidates(self._results), fetch_fame)
                ddb_ids = ddb_item_candidates(self._results)
                if ddb_ids:  # nur bestätigte DDB-Objekte werden verlinkt
                    self._add_list("ddb_objekte", ddb_ids, fetch_ddb_items)
                langs = local_languages(self._results.get("stammdaten"))
                if langs:  # Länder aus LOCAL_LANGS: Labels und Artikel in der Landessprache
                    qids, client = local_candidates(self._results), self._client
                    self._add("lokal", ("lokal", ",".join(langs), tuple(qids)),
                              lambda: fetch_local(qids, langs, client))
            self._drain()
        finally:
            with self._lock:
                self.ended = time.monotonic()
                self._done.set()

    def _drain(self) -> None:
        while True:
            with self._lock:
                while self._queue and len(self._running) < PARALLEL_PER_JOB:
                    name, key, fn = self._queue.popleft()
                    try:
                        future, reused = self._queries.lookup_or_submit(key, self.lang, fn)
                    except Exception as e:  # z. B. Thread-Pool beim Herunterfahren des Prozesses
                        # Als Fehler vermerken: sonst gälte der Job als fertig ohne Fehler und
                        # bliebe mit fehlenden Daten 24 h im Cache (mit Fehler: 60 s).
                        self._finished.add(name)
                        self._errors[name] = f"{e.__class__.__name__}: {e}"
                        self._note(name, None, self._errors[name])
                        continue
                    if reused:
                        self._reused.add(name)
                    self._running[future] = name
                running = list(self._running)
            if not running:
                return
            completed, _ = wait(running, return_when=FIRST_COMPLETED)
            with self._lock, use_lang(self.lang):
                for future in completed:
                    self._finish(self._running.pop(future), future)

    def _finish(self, name: str, future: Future) -> None:
        self._finished.add(name)
        try:
            result = future.result()
        except Exception as e:  # ein Fehler darf die übrigen Abfragen nicht stoppen
            message = str(e) if isinstance(e, WikidataError) else f"{e.__class__.__name__}: {e}"
            self._note(name, None, message)
            if name == "bezirke":
                self._errors["bauwerke_bezirke"] = message
            elif name != "serien":  # Serien werden auch ohne Serienartikel zusammengefasst
                self._errors[name] = message
            return
        self._note(name, result)
        self._results[name] = result
        self._follow_up(name, result)

    def _note(self, name: str, result: SparqlResult | None, error: str = "") -> None:
        after = time.monotonic() - self.started
        if result is None:
            self._steps[name] = Step(name, False, "", 0.0, after, 0, "", error)
            return
        reused = name in self._reused
        self._steps[name] = Step(
            name, True, MEMORY if reused else (result.cache or ""), 0.0 if reused else result.seconds,
            after, len(result.rows), result.endpoint,
        )

    def _follow_up(self, name: str, result: SparqlResult) -> None:
        qid, client = self.qid, self._client
        if name == "sport":
            self._add_list("serien", series_candidates(result.rows), fetch_series)
        elif name in ("bauwerke", "einwohner") and needs_district_search(
                self._results.get("bauwerke"), self._results.get("einwohner")):
            # braucht beide; wird genau einmal ausgelöst, von der zweiten, die fertig wird
            self._add("bezirke", ("bezirke", qid), lambda: fetch_districts(qid, client))
        elif name == "bezirke":
            self._add_list("bauwerke_bezirke", district_qids(result.rows), fetch_district_buildings)
        elif name == "vorgaenger":
            for pre in predecessor_qids(result.rows):
                for category in PREDECESSOR_CATEGORIES:
                    self._add_category(f"{category}@{pre}", pre, category)


class Loader:
    """Ein Ladevorgang je Stadt, Sprache und Auswahl, über alle Sitzungen geteilt."""

    def __init__(self, client: WikidataClient):
        self.client = client
        self.queries = QueryCache()
        self._jobs: dict[tuple, LoadJob] = {}
        self._lock = threading.Lock()

    def job(self, qid: str, optional: tuple[str, ...], lang: str) -> LoadJob:
        key = (qid, tuple(sorted(optional)), lang)
        with self._lock:
            job = self._jobs.get(key)
            if job and job.done:
                ttl = ERROR_TTL if job.view()[1] else self.queries.ttl
                if time.monotonic() - job.ended >= ttl:
                    job = None
            if job is None:
                job = self._jobs[key] = LoadJob(qid, optional, lang, self.client, self.queries)
            return job

    def retry(self, qid: str, optional: tuple[str, ...], lang: str) -> bool:
        """Einen fertigen Ladevorgang mit Fehlern verwerfen, damit der nächste neu fragt.

        Erfolgreiche Abfragen kommen dann aus dem Speicher, nur die fehlgeschlagenen gehen
        neu hinaus (``QueryCache`` behält keine Fehler). Rückgabe: ob verworfen wurde.
        """
        key = (qid, tuple(sorted(optional)), lang)
        with self._lock:
            job = self._jobs.get(key)
            if job and job.done and job.view()[1]:
                del self._jobs[key]
                return True
            return False

    def clear(self) -> None:
        with self._lock:
            self._jobs.clear()
        self.queries.clear()
