"""Wikimedia Commons: die Bilder (P18) der Einträge im Zeitstrahl, kein Key.

Ein Bild steht für seinen Eintrag und erbt dessen Datum und Themen. Lizenz und Urheber
kommen aus ``imageinfo``/``extmetadata`` (``wikipedia.fetch_image_infos``, 50 Dateien je
Anfrage, 7 Tage gecacht); ohne Lizenzangabe erscheint das Bild nicht.
"""

from __future__ import annotations

from ..timeline import Entry
from ..wikipedia import ImageInfo
from . import Picture


def pictures(entries: list[Entry], files: dict[str, str], infos: dict[str, ImageInfo]) -> list[Picture]:
    """Bilder in der Reihenfolge der Einträge, jede Datei nur einmal."""
    out: list[Picture] = []
    seen: set[str] = set()
    for e in entries:
        file = files.get(e.qid, "")
        info = infos.get(file)
        if not info or file in seen:
            continue
        seen.add(file)
        out.append(Picture(
            source="commons", id=file, title=e.label, thumb_url=info.thumb_url, page_url=info.page_url,
            license=info.license, license_url=info.license_url, provider="Wikimedia Commons",
            creator=info.artist, year=e.date_label, segments=e.segments,
        ))
    return out
