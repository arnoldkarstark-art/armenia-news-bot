"""Telegram formatting and Bot API delivery (HTML, Photo, Video, Inline Buttons).

Supports:
- HTML-escaped Telegram posts with category emoji, region flag (🇦🇲 / 🇮🇩),
  category/source badge, clean body, optional footer, and inline URL buttons
  ("Baca Sumber Asli" and "Tonton Video").
- Direct video delivery via ``sendVideo`` (with automatic fallback to
  ``sendPhoto`` -> ``sendMessage`` if Telegram rejects the remote video).
- Photo delivery via ``sendPhoto`` with automatic 1024-char caption-limit
  handling (single call when within limit, else media + text follow-up) and
  fallback to ``sendMessage``.
- Embedded video support (YouTube/Vimeo) via inline button and rich preview.
- Quiet hours (silent ``disable_notification`` for non-breaking posts at night).
- Exponential backoff on transient errors, ``429 Retry-After`` honoring,
  strict credential redaction, dry-run previews, and optional admin alerts.
"""

from __future__ import annotations

import html
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from urllib.parse import urlsplit

from src.config import (
    FooterConfig,
    QuietHoursConfig,
    Secrets,
    TelegramTarget,
    deduplicate_targets,
    parse_telegram_targets,
)
from src.logger import REDACTION_PLACEHOLDER
from src.models import Article, ArticleMedia, GeminiResult, HttpClient, PipelineConfig, Post

CAPTION_LIMIT = 1024
MESSAGE_LIMIT = 4096

CATEGORY_EMOJI: dict[str, str] = {
    "breaking": "⚡",
    "crime": "🚨",
    "security": "🛡️",
    "government": "🏛️",
    "politics": "🏛️",
    "diplomacy": "🤝",
    "economy": "💰",
    "international": "🌍",
    "national": "📰",
    "disaster": "🌋",
}

CATEGORY_LABEL_ID: dict[str, str] = {
    "breaking": "BREAKING",
    "crime": "KRIMINAL",
    "security": "KEAMANAN",
    "government": "PEMERINTAHAN",
    "politics": "POLITIK",
    "diplomacy": "DIPLOMASI",
    "economy": "EKONOMI",
    "international": "INTERNASIONAL",
    "national": "NASIONAL",
    "disaster": "BENCANA",
}

_HASHTAG_RE = re.compile(r"(?<!\w)#\w+", re.UNICODE)
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")


class FormatError(Exception):
    """Raised when a Telegram post cannot be formatted."""


class TelegramError(Exception):
    """Raised when Telegram delivery fails after retries."""


def is_quiet_hours(
    config: QuietHoursConfig,
    now: datetime | None = None,
) -> bool:
    """Return True if ``now`` falls inside configured quiet hours."""
    if not config.enabled:
        return False
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    local_dt = ref + timedelta(hours=config.timezone_offset_hours)
    hour = local_dt.hour
    start = config.start_hour % 24
    end = config.end_hour % 24
    if start == end:
        return False
    if start < end:
        return start <= hour < end
    # Wraps across midnight, e.g. 23:00 -> 06:00.
    return hour >= start or hour < end


def strip_hashtags(text: str) -> str:
    """Remove any #hashtag tokens while preserving paragraph line breaks."""
    cleaned = _HASHTAG_RE.sub("", text)
    lines = [_MULTI_SPACE_RE.sub(" ", line).strip() for line in cleaned.splitlines()]
    return _MULTI_NEWLINE_RE.sub("\n\n", "\n".join(lines)).strip()


def _is_http_url(url: str | None) -> bool:
    if not url or not isinstance(url, str):
        return False
    parts = urlsplit(url.strip())
    return parts.scheme.lower() in ("http", "https") and bool(parts.netloc)


def build_inline_keyboard(
    source_url: str,
    video_url: str | None = None,
) -> dict[str, Any] | None:
    """Build a Telegram ``inline_keyboard`` reply markup when valid URLs exist."""
    buttons: list[dict[str, str]] = []
    if _is_http_url(source_url):
        buttons.append({"text": "📰 Baca Sumber Asli", "url": source_url.strip()})
    if _is_http_url(video_url):
        buttons.append({"text": "🎬 Tonton Video", "url": str(video_url).strip()})
    if not buttons:
        return None
    return {"inline_keyboard": [buttons]}


def format_post(
    result: GeminiResult,
    article: Article,
    footer: FooterConfig,
    image_url: str | None = None,
    disable_link_preview: bool = False,
    *,
    pipeline: PipelineConfig | None = None,
    media: ArticleMedia | None = None,
    poster_bytes: bytes | None = None,
    inline_buttons: bool = True,
    disable_notification: bool = False,
    logger: logging.Logger | None = None,
) -> Post:
    """Build a validated, broadcast-grade HTML :class:`Post` ready for Telegram."""
    if not result.headline or not result.headline.strip():
        raise FormatError("Cannot format post: headline is empty.")
    if not result.body or not result.body.strip():
        raise FormatError("Cannot format post: body is empty.")

    category = (result.category or "international").strip().lower()
    if category not in CATEGORY_EMOJI:
        raise FormatError(f"Unsupported category {result.category!r} for formatting.")

    emoji = CATEGORY_EMOJI[category]
    label = CATEGORY_LABEL_ID.get(category, category.upper())
    flag = pipeline.flag if pipeline else ("🇮🇩" if article.pipeline == "indonesia" else "🇦🇲")

    resolved_url = (
        (media.resolved_url if media and media.resolved_url else "")
        or article.link
        or ""
    ).strip()
    effective_image = image_url if image_url is not None else (media.image_url if media else None)
    direct_video = media.video_url if media else None
    embed_video = media.video_embed_url if media else None

    clean_headline = html.escape(strip_hashtags(result.headline))
    clean_body_raw = strip_hashtags(result.body)
    clean_relevance = (
        strip_hashtags(result.relevance).strip()
        if getattr(result, "relevance", "")
        else ""
    )
    clean_source = html.escape(article.source.strip()) if article.source else ""

    header_line = f"{emoji} {flag} <b>{clean_headline}</b>"
    meta_line = (
        f"<code>{label} • {clean_source}</code>"
        if clean_source
        else f"<code>{label}</code>"
    )

    # Premium editorial layout:
    # - When a branded poster PNG is attached, Paragraph 1 and the WNI relevance
    #   briefing are ALREADY rendered inside the poster. Keep the Telegram
    #   caption crisp and non-redundant: headline + meta (for Telegram search),
    #   only continuation paragraphs (paragraphs[1:]) if any, and source/footer.
    # - Without a poster (video / raw photo / text-only), include the full body
    #   and the standout WNI relevance <blockquote>.
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", clean_body_raw) if p.strip()]
    sections = [f"{header_line}\n{meta_line}"]

    if poster_bytes:
        extra_paragraphs = paragraphs[1:] if len(paragraphs) >= 2 else []
        if extra_paragraphs:
            sections.append("\n\n".join(html.escape(p) for p in extra_paragraphs))
    else:
        if clean_relevance:
            body_html = "\n\n".join(html.escape(p) for p in paragraphs)
        elif len(paragraphs) >= 2:
            lead_html = f"<blockquote>{html.escape(paragraphs[0])}</blockquote>"
            rest_html = "\n\n".join(html.escape(p) for p in paragraphs[1:])
            body_html = f"{lead_html}\n\n{rest_html}"
        else:
            body_html = html.escape(clean_body_raw)
        sections.append(body_html)

        if clean_relevance:
            sections.append(
                "<blockquote>💡 <b>Kenapa relevan untuk WNI di Armenia:</b>\n"
                f"{html.escape(clean_relevance)}</blockquote>"
            )

    # Embedded video link when there is no direct MP4 video.
    if embed_video and _is_http_url(embed_video) and not direct_video:
        escaped_vid = html.escape(embed_video, quote=True)
        sections.append(f'🎬 <a href="{escaped_vid}">Tonton video terkait</a>')

    # Compact attribution + brand footer on a single bottom line so full cards
    # stay comfortably inside Telegram's 1024-char media caption limit.
    source_fragment = ""
    if _is_http_url(resolved_url):
        escaped_url = html.escape(resolved_url, quote=True)
        source_label = clean_source or "Sumber Asli"
        source_fragment = f'🔗 <a href="{escaped_url}">Sumber: {source_label}</a>'
    elif resolved_url:
        source_fragment = f"🔗 Sumber: {html.escape(resolved_url)}"

    if source_fragment:
        sections.append(source_fragment)

    base_text = "\n\n".join(sections)

    # Append optional footer with overflow protection for media captions.
    final_text = base_text
    if footer.enabled and footer.text.strip():
        footer_clean = html.escape(strip_hashtags(footer.text))
        if source_fragment:
            candidate = f"{base_text}  •  <b>{footer_clean}</b>"
        else:
            candidate = f"{base_text}\n\n<b>{footer_clean}</b>"
        has_media = bool(direct_video or effective_image or poster_bytes)
        if has_media and len(base_text) <= CAPTION_LIMIT and len(candidate) > CAPTION_LIMIT:
            if logger:
                logger.warning(
                    "Omitting footer to stay within Telegram %d-char caption limit.",
                    CAPTION_LIMIT,
                )
        else:
            final_text = candidate

    if len(final_text) > MESSAGE_LIMIT:
        final_text = final_text[: MESSAGE_LIMIT - 3].rsplit(" ", 1)[0] + "..."

    reply_markup = (
        build_inline_keyboard(resolved_url, video_url=embed_video or direct_video)
        if inline_buttons
        else None
    )

    effective_disable_preview = (
        False
        if (embed_video and not direct_video and not effective_image and not poster_bytes)
        else disable_link_preview
    )

    return Post(
        text=final_text,
        image_url=effective_image,
        disable_link_preview=effective_disable_preview,
        video_url=direct_video,
        video_embed_url=embed_video,
        poster_bytes=poster_bytes,
        source_url=resolved_url,
        source_name=article.source,
        parse_mode="HTML",
        reply_markup=reply_markup,
        disable_notification=disable_notification,
    )


def format_digest_post(
    headline: str,
    body: str,
    footer: FooterConfig,
    *,
    poster_bytes: bytes | None = None,
    disable_notification: bool = False,
) -> Post:
    """Format a Daily Digest roundup post (with optional HD poster card)."""
    clean_headline = html.escape(strip_hashtags(headline))
    clean_body = html.escape(strip_hashtags(body))
    parts = [f"🗞️ <b>{clean_headline}</b>", clean_body]
    if footer.enabled and footer.text.strip():
        parts.append(f"<b>{html.escape(strip_hashtags(footer.text))}</b>")
    text = "\n\n".join(parts)
    if len(text) > MESSAGE_LIMIT:
        text = text[: MESSAGE_LIMIT - 3].rsplit(" ", 1)[0] + "..."
    return Post(
        text=text,
        image_url=None,
        disable_link_preview=True,
        poster_bytes=poster_bytes,
        parse_mode="HTML",
        disable_notification=disable_notification,
    )


class Telegram_Sender:
    """Delivers formatted :class:`Post` objects via the Telegram Bot API.

    Supports publishing to one or more :class:`TelegramTarget` destinations,
    including channels, supergroups, and Telegram Forum Topics via
    ``message_thread_id``.
    """

    def __init__(
        self,
        http: HttpClient,
        secrets: Secrets,
        *,
        targets: list[TelegramTarget] | None = None,
        timeout: float = 20.0,
        max_retries: int = 3,
        base_backoff: float = 1.0,
        sleep_fn: Callable[[float], None] = time.sleep,
        logger: logging.Logger | None = None,
    ) -> None:
        self._http = http
        self._secrets = secrets
        resolved = (
            deduplicate_targets(list(targets))
            if targets
            else parse_telegram_targets(secrets.telegram_chat_id)
        )
        if not resolved and secrets.telegram_chat_id:
            resolved = [TelegramTarget(chat_id=secrets.telegram_chat_id)]
        self._targets = resolved
        self._timeout = timeout
        self._max_retries = max(1, max_retries)
        self._base_backoff = base_backoff
        self._sleep = sleep_fn
        self._logger = logger

    @property
    def targets(self) -> list[TelegramTarget]:
        return list(self._targets)

    def send_post(
        self,
        post: Post,
        dry_run: bool = False,
        *,
        fallback_poster_fn: Callable[[], bytes | None] | None = None,
    ) -> bool:
        """Send ``post`` to all configured Telegram targets.

        Returns True iff delivered to at least one target. In ``dry_run`` mode,
        logs a sanitized preview and returns False so the caller never marks
        the article as sent.
        """
        if dry_run:
            mode = (
                "VIDEO"
                if post.video_url
                else (
                    "POSTER"
                    if post.poster_bytes
                    else ("PHOTO" if post.image_url else "TEXT")
                )
            )
            target_desc = ", ".join(
                f"{t.label or t.chat_id}"
                + (f" (topic={t.message_thread_id})" if t.message_thread_id is not None else "")
                for t in self._targets
            )
            preview = self._redact(
                f"[DRY-RUN][{mode}][silent={post.disable_notification}] "
                f"targets=[{target_desc}] "
                f"media={post.video_url or ('generated_poster.png' if post.poster_bytes else (post.image_url or 'none'))} "
                f"video_embed={post.video_embed_url or 'none'}\n{post.text}"
            )
            if self._logger:
                self._logger.info("%s", preview)
            else:
                print(preview)
            return False

        if not self._targets:
            raise TelegramError("No Telegram targets configured.")

        succeeded = 0
        errors: list[str] = []
        cached_poster: bytes | None = post.poster_bytes
        poster_generated = cached_poster is not None

        def _get_fallback_poster() -> bytes | None:
            nonlocal cached_poster, poster_generated
            if not poster_generated and fallback_poster_fn is not None:
                cached_poster = fallback_poster_fn()
                poster_generated = True
            return cached_poster

        for target in self._targets:
            try:
                self._send_to_target(target, post, _get_fallback_poster)
                succeeded += 1
            except TelegramError as exc:
                err_msg = self._redact(
                    f"Target {target.label or target.chat_id}"
                    f"{f' (topic={target.message_thread_id})' if target.message_thread_id is not None else ''}: {exc}"
                )
                errors.append(err_msg)
                if self._logger:
                    self._logger.warning("Delivery failed for %s", err_msg)

        if succeeded == 0:
            raise TelegramError("; ".join(errors))

        return True

    def _send_to_target(
        self,
        target: TelegramTarget,
        post: Post,
        get_poster: Callable[[], bytes | None],
    ) -> None:
        # 1) Direct video (MP4/WebM/MOV) with graceful fallback to photo/poster/text.
        if post.video_url:
            try:
                self._send_media_with_caption(
                    target, "sendVideo", "video", post.video_url, post
                )
                return
            except TelegramError as exc:
                if post.require_video:
                    raise
                if self._logger:
                    self._logger.warning(
                        "sendVideo failed (%s); falling back to photo/poster.",
                        self._redact(str(exc)),
                    )

        # 2) Pre-generated branded broadcast poster PNG (photo-composited or typographic).
        if post.poster_bytes:
            try:
                self._send_photo_bytes_with_caption(
                    target, post.poster_bytes, "news_poster.png", "image/png", post
                )
                return
            except TelegramError as exc:
                if self._logger:
                    self._logger.warning(
                        "Branded poster upload failed (%s); falling back to source photo/text.",
                        self._redact(str(exc)),
                    )

        # 3) Source photo by URL -> if Telegram rejects remote URL, try uploading bytes.
        if post.image_url:
            try:
                self._send_media_with_caption(
                    target, "sendPhoto", "photo", post.image_url, post
                )
                return
            except TelegramError as exc:
                if self._logger:
                    self._logger.warning(
                        "Remote sendPhoto failed (%s); trying direct byte upload.",
                        self._redact(str(exc)),
                    )
                downloaded = self.download_image_bytes(post.image_url)
                if downloaded:
                    try:
                        self._send_photo_bytes_with_caption(
                            target, downloaded, "source_photo.jpg", "image/jpeg", post
                        )
                        return
                    except TelegramError as upload_exc:
                        if self._logger:
                            self._logger.warning(
                                "Direct source photo upload failed (%s); trying poster fallback.",
                                self._redact(str(upload_exc)),
                            )

        # 4) Lazy fallback poster PNG when no eager poster was provided.
        if not post.poster_bytes:
            poster_bytes = get_poster()
            if poster_bytes:
                try:
                    self._send_photo_bytes_with_caption(
                        target, poster_bytes, "news_poster.png", "image/png", post
                    )
                    return
                except TelegramError as exc:
                    if self._logger:
                        self._logger.warning(
                            "Poster upload failed (%s); falling back to text-only message.",
                            self._redact(str(exc)),
                        )

        # 5) Text-only (or embedded YouTube preview) message.
        self._send_message(target, post)

    def send_admin_alert(self, message: str) -> bool:
        """Best-effort error alert to ``TELEGRAM_ADMIN_CHAT_ID`` if configured."""
        admin_chat = getattr(self._secrets, "telegram_admin_chat_id", "").strip()
        if not admin_chat or not self._secrets.telegram_bot_token:
            return False
        payload = {
            "chat_id": admin_chat,
            "text": f"⚠️ ArmeniaUpdateBot Alert:\n{self._redact(message)[:3500]}",
            "disable_web_page_preview": True,
        }
        try:
            self._api_post("sendMessage", payload)
            return True
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Internal delivery helpers
    # ------------------------------------------------------------------

    def _send_media_with_caption(
        self,
        target: TelegramTarget,
        method: str,
        media_field: str,
        media_url: str,
        post: Post,
    ) -> None:
        if len(post.text) <= CAPTION_LIMIT:
            payload: dict[str, Any] = {
                "chat_id": target.chat_id,
                media_field: media_url,
                "caption": post.text,
                "parse_mode": post.parse_mode,
                "disable_notification": post.disable_notification,
            }
            if target.message_thread_id is not None:
                payload["message_thread_id"] = target.message_thread_id
            if method == "sendVideo":
                payload["supports_streaming"] = True
            if post.reply_markup:
                payload["reply_markup"] = post.reply_markup
            self._api_post(method, payload)
        else:
            # Caption exceeds Telegram 1024-char limit: send media then full text.
            media_payload: dict[str, Any] = {
                "chat_id": target.chat_id,
                media_field: media_url,
                "disable_notification": post.disable_notification,
            }
            if target.message_thread_id is not None:
                media_payload["message_thread_id"] = target.message_thread_id
            if method == "sendVideo":
                media_payload["supports_streaming"] = True
            self._api_post(method, media_payload)
            self._send_message(target, post)

    def _send_photo_bytes_with_caption(
        self,
        target: TelegramTarget,
        image_bytes: bytes,
        filename: str,
        mime_type: str,
        post: Post,
    ) -> None:
        files = {"photo": (filename, image_bytes, mime_type)}
        if len(post.text) <= CAPTION_LIMIT:
            form: dict[str, Any] = {
                "chat_id": target.chat_id,
                "caption": post.text,
                "parse_mode": post.parse_mode,
                "disable_notification": str(post.disable_notification).lower(),
            }
            if target.message_thread_id is not None:
                form["message_thread_id"] = str(target.message_thread_id)
            if post.reply_markup:
                form["reply_markup"] = json.dumps(post.reply_markup)
            self._api_post("sendPhoto", data=form, files=files)
        else:
            form = {
                "chat_id": target.chat_id,
                "disable_notification": str(post.disable_notification).lower(),
            }
            if target.message_thread_id is not None:
                form["message_thread_id"] = str(target.message_thread_id)
            self._api_post("sendPhoto", data=form, files=files)
            self._send_message(target, post)

    def download_image_bytes(self, image_url: str) -> bytes | None:
        """Best-effort download of a source image for poster compositing or direct upload."""
        try:
            resp = self._http.get(
                image_url,
                timeout=self._timeout,
                headers={"User-Agent": "ArmeniaUpdateBot/2.0"},
            )
        except TypeError:
            try:
                resp = self._http.get(image_url, timeout=self._timeout)
            except Exception:
                return None
        except Exception:
            return None

        status = getattr(resp, "status_code", 0)
        content = getattr(resp, "content", b"")
        if not (200 <= status < 300) or not content or len(content) < 512:
            return None
        # Telegram sendPhoto multipart limit is 10 MB.
        if len(content) > 10 * 1024 * 1024:
            return None
        return bytes(content)

    def _download_image_bytes(self, image_url: str) -> bytes | None:
        return self.download_image_bytes(image_url)

    def _send_message(self, target: TelegramTarget, post: Post) -> None:
        payload: dict[str, Any] = {
            "chat_id": target.chat_id,
            "text": post.text,
            "parse_mode": post.parse_mode,
            "disable_web_page_preview": post.disable_link_preview,
            "disable_notification": post.disable_notification,
        }
        if target.message_thread_id is not None:
            payload["message_thread_id"] = target.message_thread_id
        if post.reply_markup:
            payload["reply_markup"] = post.reply_markup
        self._api_post("sendMessage", payload)

    def _api_post(
        self,
        method: str,
        payload: dict[str, Any] | None = None,
        *,
        data: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"https://api.telegram.org/bot{self._secrets.telegram_bot_token}/{method}"
        last_error: str = ""

        for attempt in range(1, self._max_retries + 1):
            try:
                if files is not None:
                    response = self._http.post(
                        url, timeout=self._timeout, data=data, files=files
                    )
                else:
                    response = self._http.post(url, timeout=self._timeout, json=payload)
            except Exception as exc:
                last_error = self._redact(f"Network error calling {method}: {exc}")
                if attempt < self._max_retries:
                    self._sleep(self._base_backoff * (2 ** (attempt - 1)))
                    continue
                raise TelegramError(last_error) from None

            status = getattr(response, "status_code", 200)

            # Honor Telegram 429 Retry-After header or JSON parameters.retry_after.
            if status == 429:
                retry_after = self._extract_retry_after(response)
                last_error = f"Telegram 429 rate limit on {method} (retry_after={retry_after}s)"
                if attempt < self._max_retries:
                    self._sleep(retry_after)
                    continue
                raise TelegramError(last_error)

            # Retry transient 5xx responses with exponential backoff.
            if status >= 500:
                last_error = self._redact(
                    f"Telegram {status} server error on {method}"
                )
                if attempt < self._max_retries:
                    self._sleep(self._base_backoff * (2 ** (attempt - 1)))
                    continue
                raise TelegramError(last_error)

            # Non-retryable 4xx error.
            if not (200 <= status < 300):
                body_snippet = self._redact(str(getattr(response, "text", ""))[:300])
                raise TelegramError(
                    f"Telegram {method} failed with HTTP {status}: {body_snippet}"
                )

            try:
                data = response.json()
            except Exception:
                data = {"ok": True}

            if isinstance(data, dict) and data.get("ok") is False:
                desc = self._redact(str(data.get("description", "unknown error")))
                raise TelegramError(f"Telegram {method} returned ok=false: {desc}")

            return data if isinstance(data, dict) else {"ok": True}

        raise TelegramError(last_error or f"Telegram {method} failed after retries.")

    def _extract_retry_after(self, response: Any) -> float:
        headers = getattr(response, "headers", None) or {}
        for key, val in headers.items():
            if str(key).lower() == "retry-after":
                try:
                    return max(0.0, float(val))
                except (TypeError, ValueError):
                    pass
        try:
            body = response.json()
            if isinstance(body, dict):
                params = body.get("parameters") or {}
                if isinstance(params, dict) and "retry_after" in params:
                    return max(0.0, float(params["retry_after"]))
        except Exception:
            pass
        return self._base_backoff

    def _redact(self, text: str) -> str:
        redacted = text
        for secret in sorted(
            {
                s
                for s in (
                    self._secrets.telegram_bot_token,
                    self._secrets.telegram_chat_id,
                    self._secrets.gemini_api_key,
                    getattr(self._secrets, "telegram_admin_chat_id", ""),
                )
                if s
            },
            key=len,
            reverse=True,
        ):
            if secret in redacted:
                redacted = redacted.replace(secret, REDACTION_PLACEHOLDER)
        return redacted
