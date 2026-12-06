"""Wikipedia-Zusammenfassungen und Bildangaben (Lizenz, Urheber) für Detailkarte und Kopf.

- Zusammenfassung: REST ``/api/rest_v1/page/summary/<Titel>`` des Wikis, auf das der
  Eintrag verlinkt (Sprache wie beim Link: Oberflächensprache zuerst).
- Bild: ``action=query&prop=imageinfo&iiprop=url|extmetadata`` liefert Vorschaubild,
  Dateiseite, Lizenz und Urheber. Über die API des Wikis, damit auch lokal hochgeladene
  Dateien gehen; Commons-Dateien beantwortet sie ebenso.

Regel der App: Ein Bild erscheint nur mit Lizenz und Quellenangabe. Ohne Lizenzangabe
liefert ``fetch_image_info`` None.

Beides über ``CachedClient`` (User-Agent, Drosselung je Host, Datei-Cache 7 Tage).
"""

from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlparse

from .http import TTL_IMAGES, CachedClient, SourceError

log = logging.getLogger(__name__)

COMMONS_API = "https://commons.wikimedia.org/w/api.php"
_ARTICLE_RE = re.compile(r"^https://([a-z][a-z-]*)\.wikipedia\.org/wiki/(.+)$")
# Wikipedia-Texte stehen unter CC BY-SA 4.0
TEXT_LICENSE = ("CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0/")


@dataclass(frozen=True)
class ImageInfo:
    thumb_url: str
    page_url: str  # Dateiseite (Quelle, Link zum Objekt)
    license: str  # z. B. "CC BY-SA 3.0", "Public domain"
    license_url: str = ""
    artist: str = ""  # Urheber als Text (ohne HTML)


@dataclass(frozen=True)
class Summary:
    title: str
    extract: str
    url: str  # Artikel
    lang: str
    image_file: str = ""  # Dateiname ohne "Datei:"


def article_parts(url: str) -> tuple[str, str] | None:
    """(Sprache, Titel) eines Wikipedia-Artikels oder None."""
    m = _ARTICLE_RE.match(url or "")
    if not m:
        return None
    title = unquote(m.group(2).split("#", 1)[0]).replace("_", " ")
    return (m.group(1), title) if title else None


def file_name(url: str) -> str:
    """Dateiname aus einer upload.wikimedia.org-URL (ohne Query, ohne Vorschau-Präfix)."""
    path = urlparse(url).path
    if "/thumb/" in path:  # …/thumb/1/18/Datei.jpg/330px-Datei.jpg -> Datei.jpg
        path = path.rsplit("/", 1)[0]
    return unquote(path.rsplit("/", 1)[-1])


def plain_text(value: str, limit: int = 160) -> str:
    """HTML aus extmetadata als kurzer Text."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", value or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def fetch_summary(url: str, http: CachedClient) -> Summary | None:
    """Zusammenfassung des Artikels ``url``; None ohne Artikel, bei Begriffsklärung oder Fehler."""
    parts = article_parts(url)
    if not parts:
        return None
    lang, title = parts
    api = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{quote(title.replace(' ', '_'), safe='')}"
    try:
        data = http.get_json(api, ttl=TTL_IMAGES, source="wikipedia").data
    except SourceError as e:
        log.info("Zusammenfassung %s/%s nicht verfügbar: %s", lang, title, e)
        return None
    if data.get("type") not in ("standard", None) or not data.get("extract"):
        return None
    image = (data.get("originalimage") or data.get("thumbnail") or {}).get("source", "")
    return Summary(title=data.get("title", title), extract=data["extract"], url=url, lang=lang,
                   image_file=file_name(image) if image else "")


def _image_params(titles: list[str], width: int) -> dict:
    return {
        "action": "query", "titles": "|".join(f"File:{t}" for t in titles), "prop": "imageinfo",
        "iiprop": "url|extmetadata", "iiurlwidth": width,
        "iiextmetadatafilter": "LicenseShortName|LicenseUrl|Artist", "format": "json", "formatversion": 2,
    }


def _image_info(page: dict) -> ImageInfo | None:
    info = (page.get("imageinfo") or [{}])[0]
    meta = {k: v.get("value", "") for k, v in (info.get("extmetadata") or {}).items()}
    license_name = plain_text(meta.get("LicenseShortName", ""), 60)
    if not license_name or not info.get("thumburl") or not info.get("descriptionurl"):
        return None
    return ImageInfo(
        thumb_url=info["thumburl"], page_url=info["descriptionurl"], license=license_name,
        license_url=meta.get("LicenseUrl", "").replace("http://", "https://", 1),
        artist=plain_text(meta.get("Artist", "")),
    )


def fetch_image_info(file: str, http: CachedClient, api: str = COMMONS_API, width: int = 480) -> ImageInfo | None:
    """Vorschaubild, Dateiseite, Lizenz, Urheber. None, wenn die Lizenz unbekannt ist."""
    if not file:
        return None
    try:
        data = http.get_json(api, params=_image_params([file], width), ttl=TTL_IMAGES, source="bildinfo").data
    except SourceError as e:
        log.info("Bildangaben zu %s nicht verfügbar: %s", file, e)
        return None
    pages = data.get("query", {}).get("pages") or [{}]
    return _image_info(pages[0])


IMAGE_BATCH = 50  # Höchstzahl Titel je Anfrage der MediaWiki-API


def fetch_image_infos(files: list[str], http: CachedClient, api: str = COMMONS_API,
                      width: int = 320) -> dict[str, ImageInfo]:
    """Wie ``fetch_image_info`` für viele Dateien, 50 je Anfrage. Ohne Lizenz: fehlt im Ergebnis."""
    files = list(dict.fromkeys(f for f in files if f))
    out: dict[str, ImageInfo] = {}
    for i in range(0, len(files), IMAGE_BATCH):
        batch = files[i:i + IMAGE_BATCH]
        try:
            data = http.get_json(api, params=_image_params(batch, width), ttl=TTL_IMAGES, source="bildinfo").data
        except SourceError as e:
            log.info("Bildangaben (%d Dateien) nicht verfügbar: %s", len(batch), e)
            continue
        query = data.get("query", {})
        # Die API vereinheitlicht Titel ("A_b.jpg" -> "A b.jpg"): zurück auf die angefragten Namen
        renamed = {n.get("to", ""): n.get("from", "") for n in query.get("normalized", [])}
        for page in query.get("pages", []):
            title = renamed.get(page.get("title", ""), page.get("title", ""))
            info = _image_info(page)
            if info:
                out[title.split(":", 1)[-1]] = info
    return out


def wiki_api(lang: str) -> str:
    return f"https://{lang}.wikipedia.org/w/api.php"
