"""Domain models and injectable-client protocols for the Armenia & Indonesia News Bot.

This module defines the immutable (frozen) dataclasses that flow through the
pipeline (Article -> TriageSelection -> ArticleMedia -> GeminiResult -> Post,
plus SentRecord and PipelineConfig) and lightweight ``typing.Protocol``
interfaces that let external clients (HTTP, Gemini) be injected and faked in
tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Protocol


# ---------------------------------------------------------------------------
# Domain models
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Article:
    """A single article parsed from an RSS feed."""

    title: str
    description: str
    link: str
    guid: str
    published: str          # ISO8601/RFC2822 or "" when absent
    source: str
    pipeline: str           # "general" | "crime" | "indonesia"
    enclosure_url: str = ""
    media_url: str = ""
    rss_image_url: str = ""
    enclosure_video_url: str = ""
    media_video_url: str = ""


@dataclass(frozen=True)
class ArticleMedia:
    """Enriched media, clean lead text, and resolved URL for a winning article."""

    image_url: str | None = None
    video_url: str | None = None          # direct playable video URL (.mp4/.webm/.mov)
    video_embed_url: str | None = None    # watchable video page (e.g. YouTube/Vimeo)
    article_text: str = ""                # clean extracted lead paragraphs
    resolved_url: str = ""                # canonical/final URL after redirect resolution


@dataclass(frozen=True)
class TriageSelection:
    """A candidate chosen during batched Gemini importance triage."""

    index: int
    importance: int         # 1..10
    category: str
    reason: str = ""


@dataclass(frozen=True)
class GeminiResult:
    """Validated structured output returned by the Gemini model."""

    decision: str           # "PUBLISH" | "SKIP"
    category: str           # breaking|crime|security|government|politics|diplomacy|economy|international|national|disaster
    headline: str
    body: str
    reason: str             # internal only; never published
    importance: int = 7     # 1..10 score
    relevance: str = ""     # why this story matters for Indonesians in Armenia


@dataclass(frozen=True)
class Post:
    """A fully formatted Telegram post ready for delivery."""

    text: str               # fully formatted caption/message
    image_url: str | None
    disable_link_preview: bool
    video_url: str | None = None
    video_embed_url: str | None = None
    poster_bytes: bytes | None = None     # generated HD editorial PNG fallback
    source_url: str = ""
    source_name: str = ""
    parse_mode: str = "HTML"
    reply_markup: dict[str, Any] | None = None
    disable_notification: bool = False
    require_video: bool = False


@dataclass(frozen=True)
class SentRecord:
    """A deduplication-store entry for a confirmed successful send."""

    id: str                 # Article_ID
    title: str
    url: str
    source: str
    pipeline: str
    published_ts: str
    sent_ts: str
    status: str             # "sent"
    headline: str = ""      # published Indonesian headline (for semantic dedup & digest)
    category: str = ""


@dataclass(frozen=True)
class PipelineConfig:
    """Per-pipeline configuration driving the shared processing engine."""

    name: str               # "general" | "crime" | "indonesia"
    enabled: bool
    feed_urls: list[str]
    keywords: list[str]
    excluded_topics: list[str]
    max_fetch: int
    body_word_limit: int
    flag: str = "🇦🇲"
    region: str = "Armenia"
    source_language: str = "en"
    max_publish: int | None = None


# ---------------------------------------------------------------------------
# Injectable-client protocols
# ---------------------------------------------------------------------------


class HttpResponse(Protocol):
    """Structural type for an HTTP response object."""

    status_code: int
    content: bytes
    text: str
    headers: Mapping[str, str]

    def json(self) -> Any: ...


class HttpClient(Protocol):
    """Satisfied by httpx.Client (production) and test fakes."""

    def get(
        self,
        url: str,
        *,
        timeout: float,
        headers: Mapping[str, str] | None = ...,
    ) -> HttpResponse: ...

    def post(
        self,
        url: str,
        *,
        timeout: float,
        json: Any | None = ...,
        data: Any | None = ...,
        files: Any | None = ...,
    ) -> HttpResponse: ...


class GeminiClient(Protocol):
    """Satisfied by a thin wrapper over google-genai (production)
    and scripted test fakes."""

    def generate(self, model: str, prompt: str) -> str:
        """Return the raw text/JSON body produced by the model."""
        ...
