"""Deduplication storage, URL normalization, and semantic-overlap helpers.

Maintains ``data/sent_articles.json`` with atomic writes (temp file +
``os.replace``), automatic recovery from missing or corrupt files, retention
pruning, two-stage cross-pipeline deduplication, local title-similarity checks
across outlets, and query helpers for Gemini triage context and daily digests.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from src.models import Article, SentRecord
from src.prefilter import normalize

_TRACKING_PARAM_PREFIXES = ("utm_", "mtm_", "pk_")
_TRACKING_PARAMS = frozenset(
    {
        "fbclid",
        "gclid",
        "dclid",
        "msclkid",
        "mc_cid",
        "mc_eid",
        "ref",
        "ref_src",
        "ref_url",
        "si",
        "oc",
        "igsh",
        "igshid",
        "spm",
    }
)

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "have",
        "has",
        "was",
        "were",
        "are",
        "into",
        "over",
        "after",
        "about",
        "says",
        "said",
        "dan",
        "yang",
        "dari",
        "untuk",
        "dengan",
        "pada",
        "dalam",
        "akan",
        "telah",
        "atau",
        "juga",
        "oleh",
        "atas",
        "soal",
    }
)


def normalize_url(url: str) -> str:
    """Return a canonical URL suitable for stable deduplication."""
    if not url or not isinstance(url, str):
        return ""
    raw = url.strip()
    if not raw:
        return ""

    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.netloc:
        return ""

    host = (parts.hostname or "").lower()
    if not host:
        return ""
    port = parts.port
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None
    netloc = f"{host}:{port}" if port else host

    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")

    kept_params: list[tuple[str, str]] = []
    for k, v in parse_qsl(parts.query, keep_blank_values=False):
        kl = k.lower()
        if kl in _TRACKING_PARAMS or any(
            kl.startswith(prefix) for prefix in _TRACKING_PARAM_PREFIXES
        ):
            continue
        kept_params.append((k, v))
    kept_params.sort()
    query = urlencode(kept_params, doseq=True)

    return urlunsplit((scheme, netloc, path, query, ""))


CITIZEN_VIDEO_ID_PREFIX = "citizen-video:"


def compute_article_id(article: Article, canonical_url: str = "") -> str:
    """Compute a stable ``Article_ID`` from canonical URL, GUID, or title hash."""
    norm_url = normalize_url(canonical_url) or normalize_url(article.link)
    if norm_url:
        return norm_url

    guid = (article.guid or "").strip()
    if guid:
        return f"guid:{guid}"

    norm_title = normalize(article.title)
    digest = hashlib.sha256(norm_title.encode("utf-8")).hexdigest()
    return f"title:{digest}"


def title_tokens(text: str) -> set[str]:
    """Extract meaningful normalized tokens from a headline for similarity checks."""
    norm = normalize(text)
    return {
        tok
        for tok in _TOKEN_RE.findall(norm)
        if len(tok) > 2 and tok not in _STOPWORDS
    }


def title_similarity(title_a: str, title_b: str) -> float:
    """Return Jaccard token similarity in ``[0.0, 1.0]`` between two headlines."""
    tokens_a = title_tokens(title_a)
    tokens_b = title_tokens(title_b)
    if not tokens_a or not tokens_b:
        return 0.0
    intersection = len(tokens_a & tokens_b)
    union = len(tokens_a | tokens_b)
    return intersection / union if union else 0.0


class Storage:
    """Persistent cross-pipeline deduplication store backed by JSON on disk."""

    def __init__(
        self,
        path: str = "data/sent_articles.json",
        logger: logging.Logger | None = None,
    ) -> None:
        self._path = path
        self._logger = logger
        self._records: dict[str, SentRecord] = {}
        self._seen_this_run: set[str] = set()
        self._seen_titles_this_run: list[str] = []
        self._changed = False

    @property
    def path(self) -> str:
        return self._path

    @property
    def changed(self) -> bool:
        return self._changed

    @property
    def count(self) -> int:
        return len(self._records)

    def load(self) -> None:
        """Load records from disk; recover empty store on missing or corrupt file."""
        self._records.clear()
        self._changed = False

        if not os.path.exists(self._path):
            return

        try:
            with open(self._path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            if self._logger:
                self._logger.warning(
                    "Dedup store %s is unreadable/corrupt (%s); recovering empty store.",
                    self._path,
                    exc,
                )
            return

        if not isinstance(payload, dict):
            if self._logger:
                self._logger.warning(
                    "Dedup store %s had invalid root type %s; recovering empty store.",
                    self._path,
                    type(payload).__name__,
                )
            return

        raw_articles = payload.get("articles", [])
        if not isinstance(raw_articles, list):
            if self._logger:
                self._logger.warning(
                    "Dedup store %s had invalid 'articles' field; recovering empty store.",
                    self._path,
                )
            return

        for item in raw_articles:
            if not isinstance(item, dict):
                continue
            rec_id = str(item.get("id", "")).strip()
            if not rec_id:
                continue
            self._records[rec_id] = SentRecord(
                id=rec_id,
                title=str(item.get("title", "")),
                url=str(item.get("url", "")),
                source=str(item.get("source", "")),
                pipeline=str(item.get("pipeline", "")),
                published_ts=str(item.get("published_ts", "")),
                sent_ts=str(item.get("sent_ts", "")),
                status=str(item.get("status", "sent")),
                headline=str(item.get("headline", "")),
                category=str(item.get("category", "")),
            )

    def is_duplicate(self, article_id: str) -> bool:
        """Stage 1 check: True if already in the persisted dedup store."""
        return article_id in self._records

    def is_duplicate_for_send(self, article_id: str) -> bool:
        """Stage 2 check: True if persisted OR already seen/sent in this run."""
        return article_id in self._records or article_id in self._seen_this_run

    def is_similar_title(self, title: str, threshold: float = 0.65) -> bool:
        """Return True if ``title`` closely overlaps any persisted or in-run title."""
        if not title or threshold <= 0.0:
            return False
        for rec in self._records.values():
            if rec.id.startswith(CITIZEN_VIDEO_ID_PREFIX):
                continue
            if title_similarity(title, rec.title) >= threshold:
                return True
            if rec.headline and title_similarity(title, rec.headline) >= threshold:
                return True
        for seen_title in self._seen_titles_this_run:
            if title_similarity(title, seen_title) >= threshold:
                return True
        return False

    def mark_seen_this_run(self, article_id: str, title: str = "") -> None:
        """Record an article as seen/sent in this run for Stage 2 cross-pipeline dedup."""
        if article_id:
            self._seen_this_run.add(article_id)
        if title:
            self._seen_titles_this_run.append(title)

    def record_sent(self, record: SentRecord) -> None:
        """Persist a confirmed successful send and mark the store as changed."""
        self._records[record.id] = record
        self._seen_this_run.add(record.id)
        if record.title:
            self._seen_titles_this_run.append(record.title)
        if record.headline:
            self._seen_titles_this_run.append(record.headline)
        self._changed = True

    def prune(
        self,
        retention_days: int,
        now: datetime | None = None,
    ) -> int:
        """Remove entries older than ``retention_days``. Returns pruned count."""
        if retention_days < 0:
            return 0
        reference = now or datetime.now(timezone.utc)
        if reference.tzinfo is None:
            reference = reference.replace(tzinfo=timezone.utc)
        cutoff = reference - timedelta(days=retention_days)

        to_remove: list[str] = []
        for rec_id, rec in self._records.items():
            parsed = _parse_iso_ts(rec.sent_ts)
            if parsed is not None and parsed < cutoff:
                to_remove.append(rec_id)

        for rec_id in to_remove:
            del self._records[rec_id]

        if to_remove:
            self._changed = True
        return len(to_remove)

    def recent_headlines(self, limit: int = 20) -> list[str]:
        """Return up to ``limit`` most-recent published headlines (newest first)."""
        if limit <= 0:
            return []
        ordered = sorted(
            (rec for rec in self._records.values() if not rec.id.startswith(CITIZEN_VIDEO_ID_PREFIX)),
            key=lambda r: _parse_iso_ts(r.sent_ts) or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
        out: list[str] = []
        for rec in ordered[:limit]:
            label = rec.headline or rec.title
            if label:
                out.append(f"[{rec.pipeline}] {label}")
        return out

    def records_since(
        self,
        hours: float = 24.0,
        now: datetime | None = None,
    ) -> list[SentRecord]:
        """Return sent records from the last ``hours`` hours (newest first)."""
        reference = now or datetime.now(timezone.utc)
        if reference.tzinfo is None:
            reference = reference.replace(tzinfo=timezone.utc)
        cutoff = reference - timedelta(hours=hours)

        recent: list[tuple[datetime, SentRecord]] = []
        for rec in self._records.values():
            if rec.id.startswith(CITIZEN_VIDEO_ID_PREFIX):
                continue
            ts = _parse_iso_ts(rec.sent_ts)
            if ts is not None and ts >= cutoff:
                recent.append((ts, rec))
        recent.sort(key=lambda pair: pair[0], reverse=True)
        return [rec for _, rec in recent]

    def all_records(self) -> list[SentRecord]:
        return list(self._records.values())

    def save(self) -> bool:
        """Atomically write the store to disk ONLY when changed."""
        if not self._changed:
            return False

        parent = os.path.dirname(os.path.abspath(self._path))
        os.makedirs(parent, exist_ok=True)

        payload = {
            "version": 1,
            "articles": [
                {
                    "id": rec.id,
                    "title": rec.title,
                    "url": rec.url,
                    "source": rec.source,
                    "pipeline": rec.pipeline,
                    "published_ts": rec.published_ts,
                    "sent_ts": rec.sent_ts,
                    "status": rec.status,
                    "headline": rec.headline,
                    "category": rec.category,
                }
                for rec in sorted(self._records.values(), key=lambda r: r.sent_ts)
            ],
        }

        serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=parent,
                prefix=".sent_articles_",
                suffix=".tmp",
                delete=False,
            ) as tmp:
                tmp_path = tmp.name
                tmp.write(serialized)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp_path, self._path)
            tmp_path = None
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

        self._changed = False
        return True


def _parse_iso_ts(raw: str) -> datetime | None:
    if not raw:
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt
