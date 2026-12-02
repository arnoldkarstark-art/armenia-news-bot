"""RSS_Fetcher: retrieve and parse RSS feeds into Article records.

Downloads raw feed bytes through an injected :class:`HttpClient` using a
request timeout, parses them with ``feedparser``, strips noisy HTML from
descriptions, extracts both image and video enclosure/media URLs, and derives
clean publisher names (including ``<source>`` tags from Google News RSS).
"""

from __future__ import annotations

import html
import re
from urllib.parse import urlsplit

import feedparser

from src.models import Article, HttpClient

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_VIDEO_EXTENSIONS = (".mp4", ".webm", ".mov", ".m4v")

_KNOWN_SOURCES: dict[str, str] = {
    "news.am": "News.am",
    "armenpress.am": "Armenpress",
    "hetq.am": "Hetq",
    "oc-media.org": "OC Media",
    "civilnet.am": "CivilNet",
    "evnreport.com": "EVN Report",
    "antaranews.com": "Antara News",
    "cnnindonesia.com": "CNN Indonesia",
    "tempo.co": "Tempo",
    "rss.tempo.co": "Tempo",
    "detik.com": "Detik",
    "news.detik.com": "Detik",
    "cnbcindonesia.com": "CNBC Indonesia",
    "kompas.com": "Kompas",
    "news.google.com": "Google News",
}


class FeedError(Exception):
    """Raised when a feed cannot be fetched or parsed."""


def infer_source_name(feed_url: str, fallback: str = "") -> str:
    """Derive a clean human-readable source name from a feed URL."""
    host = (urlsplit(feed_url).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host in _KNOWN_SOURCES:
        return _KNOWN_SOURCES[host]
    for domain, label in _KNOWN_SOURCES.items():
        if host.endswith("." + domain):
            return label
    return fallback or host or "RSS"


class RSS_Fetcher:
    """Fetches and parses RSS feeds into :class:`Article` records."""

    def __init__(self, http: HttpClient) -> None:
        self._http = http

    def fetch_articles(
        self,
        feed_url: str,
        pipeline: str,
        source: str,
        max_fetch: int,
        timeout: float,
    ) -> list[Article]:
        """Fetch up to ``max_fetch`` recent articles for a feed."""
        try:
            response = self._http.get(
                feed_url,
                timeout=timeout,
                headers={"User-Agent": "ArmeniaUpdateBot/2.0 (+https://t.me/ArmeniaUpdateID)"},
            )
        except TypeError:
            try:
                response = self._http.get(feed_url, timeout=timeout)
            except Exception as exc:
                raise FeedError(f"Failed to fetch feed {feed_url}: {exc}") from exc
        except Exception as exc:
            raise FeedError(f"Failed to fetch feed {feed_url}: {exc}") from exc

        status = getattr(response, "status_code", None)
        if status is not None and not (200 <= status < 300):
            raise FeedError(f"Feed {feed_url} returned HTTP status {status}")

        content = getattr(response, "content", None)
        if content is None:
            raise FeedError(f"Feed {feed_url} returned no content")

        parsed = feedparser.parse(content)
        entries = getattr(parsed, "entries", []) or []

        if getattr(parsed, "bozo", 0) and not entries:
            exc = getattr(parsed, "bozo_exception", None)
            raise FeedError(f"Malformed feed {feed_url}: {exc}")

        if max_fetch is not None and max_fetch >= 0:
            entries = entries[:max_fetch]

        default_source = source or infer_source_name(feed_url)
        return [
            self._build_article(entry, pipeline, default_source)
            for entry in entries
        ]

    def _build_article(self, entry: object, pipeline: str, source: str) -> Article:
        """Build an :class:`Article` from a single feedparser entry."""
        title = _clean_text(self._get_str(entry, "title"))
        raw_desc = self._get_str(entry, "summary") or self._get_str(
            entry, "description"
        )
        description = _clean_text(raw_desc)
        link = self._get_str(entry, "link")
        guid = self._get_str(entry, "id") or self._get_str(entry, "guid")
        published = self._get_str(entry, "published") or self._get_str(
            entry, "updated"
        )

        entry_source = self._extract_entry_source(entry) or source

        enc_img, enc_vid = self._extract_enclosure_urls(entry)
        media_img, media_vid = self._extract_media_urls(entry)

        return Article(
            title=title,
            description=description,
            link=link,
            guid=guid,
            published=published,
            source=entry_source,
            pipeline=pipeline,
            enclosure_url=enc_img,
            media_url=media_img,
            rss_image_url=self._extract_rss_image_url(entry),
            enclosure_video_url=enc_vid,
            media_video_url=media_vid,
        )

    @staticmethod
    def _get_str(entry: object, key: str) -> str:
        value = None
        if hasattr(entry, "get"):
            value = entry.get(key)  # type: ignore[attr-defined]
        else:
            value = getattr(entry, key, None)
        if value is None:
            return ""
        if not isinstance(value, str):
            return str(value)
        return value.strip()

    @staticmethod
    def _extract_entry_source(entry: object) -> str:
        get = getattr(entry, "get", None)
        src = get("source") if get else getattr(entry, "source", None)
        if not src:
            return ""
        if isinstance(src, str):
            return src.strip()
        title = _mapping_get(src, "title")
        return title.strip() if title else ""

    @staticmethod
    def _extract_enclosure_urls(entry: object) -> tuple[str, str]:
        """Return ``(image_url, video_url)`` from RSS enclosures/links."""
        get = getattr(entry, "get", None)
        image_url = ""
        video_url = ""

        candidates: list[tuple[str, str]] = []
        enclosures = get("enclosures") if get else None
        if enclosures:
            for enc in enclosures:
                href = _mapping_get(enc, "href") or _mapping_get(enc, "url")
                mime = (_mapping_get(enc, "type") or "").lower()
                if href:
                    candidates.append((href.strip(), mime))

        links = get("links") if get else None
        if links:
            for link in links:
                if _mapping_get(link, "rel") == "enclosure":
                    href = _mapping_get(link, "href")
                    mime = (_mapping_get(link, "type") or "").lower()
                    if href:
                        candidates.append((href.strip(), mime))

        for href, mime in candidates:
            if _looks_like_video(href, mime):
                if not video_url:
                    video_url = href
            elif not mime or mime.startswith("image/") or not mime.startswith("audio/"):
                if not image_url:
                    image_url = href

        return image_url, video_url

    @staticmethod
    def _extract_media_urls(entry: object) -> tuple[str, str]:
        """Return ``(image_url, video_url)`` from Media RSS ``media_content``."""
        get = getattr(entry, "get", None)
        image_url = ""
        video_url = ""

        media_content = get("media_content") if get else None
        if media_content:
            for media in media_content:
                url = _mapping_get(media, "url")
                if not url:
                    continue
                url = url.strip()
                mime = (_mapping_get(media, "type") or "").lower()
                medium = (_mapping_get(media, "medium") or "").lower()
                if medium == "video" or _looks_like_video(url, mime):
                    if not video_url:
                        video_url = url
                else:
                    if not image_url:
                        image_url = url

        if not image_url:
            thumbs = get("media_thumbnail") if get else None
            if thumbs:
                for thumb in thumbs:
                    url = _mapping_get(thumb, "url")
                    if url:
                        image_url = url.strip()
                        break

        return image_url, video_url

    @staticmethod
    def _extract_rss_image_url(entry: object) -> str:
        get = getattr(entry, "get", None)
        image = get("image") if get else None
        if not image:
            return ""
        if isinstance(image, str):
            return image.strip()
        href = _mapping_get(image, "href") or _mapping_get(image, "url")
        return href.strip() if href else ""


def _looks_like_video(url: str, mime: str = "") -> bool:
    if mime.startswith("video/"):
        return True
    path = urlsplit(url).path.lower()
    return any(path.endswith(ext) for ext in _VIDEO_EXTENSIONS)


def _clean_text(text: str) -> str:
    """Strip HTML tags, unescape entities, and collapse whitespace."""
    if not text:
        return ""
    stripped = _HTML_TAG_RE.sub(" ", text)
    unescaped = html.unescape(stripped)
    return _WS_RE.sub(" ", unescaped).strip()


def _mapping_get(obj: object, key: str) -> str | None:
    value = None
    if hasattr(obj, "get"):
        value = obj.get(key)  # type: ignore[attr-defined]
    elif hasattr(obj, key):
        value = getattr(obj, key)
    if value is None:
        return None
    return value if isinstance(value, str) else str(value)
