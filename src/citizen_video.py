"""Load editor-approved eyewitness clips for the regular news workflow."""

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from src.models import Article, ArticleMedia, GeminiResult


QUEUE_PATH = Path(__file__).resolve().parents[1] / "data" / "citizen_videos.json"
PIPELINES = {"ID": "indonesia", "AM": "general"}


def _text(entry: dict, field: str, max_length: int) -> str:
    value = entry[field]
    if not isinstance(value, str) or not 0 < len(value.strip()) <= max_length:
        raise ValueError(f"invalid {field}")
    return value.strip()


def _https_url(entry: dict, field: str, *, mp4: bool = False) -> str:
    value = _text(entry, field, 2048)
    parts = urlsplit(value)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or any(char.isspace() for char in value)
        or (mp4 and not parts.path.lower().endswith(".mp4"))
    ):
        raise ValueError(f"invalid {field}")
    return value


def read_citizen_videos(now: datetime, logger: logging.Logger, path: Path = QUEUE_PATH):
    """Yield approved clips in queue order, with at most 48 hours of freshness."""
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(entries, list):
            raise ValueError("expected a JSON list")
    except (OSError, ValueError) as exc:
        logger.warning("Cannot read citizen video queue: %s", exc)
        return

    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict) or entry.get("reuse_approved") is not True:
            continue
        try:
            recorded_at = datetime.fromisoformat(_text(entry, "recorded_at", 35))
            if recorded_at.utcoffset() is None:
                raise ValueError("recorded_at requires a timezone")
            if not timedelta(0) <= now - recorded_at <= timedelta(hours=48):
                continue
            pipeline = PIPELINES[_text(entry, "country", 2)]
            headline = _text(entry, "headline", 100)
            location = _text(entry, "location", 80)
            summary = _text(entry, "summary", 430)
            credit = _text(entry, "credit", 80)
            source_url = _https_url(entry, "source_url")
            video_url = _https_url(entry, "video_url", mp4=True)
        except (KeyError, ValueError) as exc:
            logger.warning("Invalid citizen video queue entry %d: %s", index, exc)
            continue

        body = f"{location} · {recorded_at:%d/%m/%Y %H:%M %z}\n{summary}\n\nVideo warga: {credit}"
        article = Article(
            title=headline,
            description=body,
            link=source_url,
            guid="",
            published=recorded_at.isoformat(),
            source="Video warga",
            pipeline=pipeline,
        )
        result = GeminiResult(
            decision="PUBLISH", category="national", headline=headline, body=body, reason=""
        )
        yield article, result, ArticleMedia(video_url=video_url, resolved_url=source_url)
