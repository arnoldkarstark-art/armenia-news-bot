"""Main orchestrator and CLI entry point for the Armenia & Indonesia News Bot.

Run flow:
1. Load ``config.yaml`` and validate required environment variables once.
2. Configure structured redacting logger and load/prune dedup ``Storage``.
3. Fetch RSS articles across enabled pipelines (Armenia General, Armenia Crime,
   Indonesia Major News) with full feed/pipeline fault isolation.
4. Apply local prefilter + Stage 1 deduplication (URL/GUID/title similarity)
   so irrelevant or duplicate stories never consume Gemini calls.
5. Run batched Gemini importance triage (1 call across all candidates + recent
   published headlines) to select only the top non-duplicate winners.
6. For each winner: single-fetch ``Article_Extractor.extract_enriched`` (resolve
   redirects + lead text + photo/video) -> ``Gemini_Processor.process_article``
   -> publishing safety gate -> Stage 2 dedup -> HTML/video ``Telegram_Sender``
   -> persist confirmed send -> inter-post delay.
7. Optionally run ``--digest`` mode for a daily evening roundup post.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Callable, Sequence

import httpx

from src.article_extractor import Article_Extractor
from src.config import (
    AppConfig,
    ConfigError,
    Secrets,
    deduplicate_targets,
    load_config,
    load_secrets,
    parse_telegram_targets,
    validate_required_env,
)
from src.citizen_video import read_citizen_videos
from src.gemini_processor import (
    GeminiError,
    GeminiQuotaError,
    Gemini_Processor,
    GoogleGenAIClient,
)
from src.logger import CriticalLogFailure, configure_logger, log_or_die
from src.models import (
    Article,
    GeminiClient,
    HttpClient,
    PipelineConfig,
    SentRecord,
)
from src.poster_generator import generate_news_poster
from src.prefilter import passes_prefilter
from src.rss_fetcher import FeedError, RSS_Fetcher, infer_source_name
from src.storage import CITIZEN_VIDEO_ID_PREFIX, Storage, compute_article_id
from src.telegram_sender import (
    FormatError,
    TelegramError,
    Telegram_Sender,
    format_digest_post,
    format_post,
    is_quiet_hours,
)


@dataclass
class RunStats:
    """Structured counters returned by :class:`NewsBotOrchestrator`."""

    fetched: int = 0
    prefilter_passed: int = 0
    triaged: int = 0
    published: int = 0
    skipped: int = 0
    errors: int = 0
    quota_hit: bool = False


class NewsBotOrchestrator:
    """Coordinates fetching, filtering, batch triage, rewriting, and publishing."""

    def __init__(
        self,
        config: AppConfig,
        fetcher: RSS_Fetcher,
        extractor: Article_Extractor,
        gemini: Gemini_Processor,
        sender: Telegram_Sender,
        storage: Storage,
        logger: logging.Logger,
        *,
        sleep_fn: Callable[[float], None] = time.sleep,
        now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._config = config
        self._fetcher = fetcher
        self._extractor = extractor
        self._gemini = gemini
        self._sender = sender
        self._storage = storage
        self._logger = logger
        self._sleep = sleep_fn
        self._now = now_fn

    def run(
        self,
        *,
        dry_run_override: bool | None = None,
        pipeline_filter: str = "all",
    ) -> RunStats:
        stats = self._run_rss_news(
            dry_run_override=dry_run_override, pipeline_filter=pipeline_filter
        )
        dry_run = self._config.dry_run if dry_run_override is None else dry_run_override
        active_pipelines = [
            pipeline
            for pipeline in self._config.pipelines
            if pipeline_filter == "all" or pipeline.name == pipeline_filter
        ]
        if active_pipelines:
            self._publish_citizen_video(active_pipelines, dry_run, stats)
        return stats

    def _run_rss_news(
        self,
        *,
        dry_run_override: bool | None = None,
        pipeline_filter: str = "all",
    ) -> RunStats:
        """Execute a full multi-pipeline news collection and publishing run."""
        stats = RunStats()
        dry_run = self._config.dry_run if dry_run_override is None else dry_run_override

        self._storage.load()
        pruned = self._storage.prune(self._config.retention_days, now=self._now())
        if pruned:
            log_or_die(self._logger, logging.INFO, "Pruned %d expired dedup record(s).", pruned)

        active_pipelines = [
            p
            for p in self._config.pipelines
            if pipeline_filter == "all" or p.name == pipeline_filter
        ]
        if not active_pipelines:
            log_or_die(
                self._logger,
                logging.WARNING,
                "No enabled pipelines matched filter=%r.",
                pipeline_filter,
            )
            return stats

        # ------------------------------------------------------------------
        # Stage 1: Fetch feeds, apply local prefilter & Stage 1 dedup
        # ------------------------------------------------------------------
        candidates: list[tuple[Article, PipelineConfig]] = []
        seen_candidate_ids: set[str] = set()
        seen_candidate_titles: list[str] = []

        for pipeline in active_pipelines:
            try:
                self._collect_pipeline_candidates(
                    pipeline,
                    candidates,
                    seen_candidate_ids,
                    seen_candidate_titles,
                    stats,
                )
            except CriticalLogFailure:
                raise
            except Exception as exc:
                stats.errors += 1
                log_or_die(
                    self._logger,
                    logging.ERROR,
                    "Pipeline %s failed unexpectedly: %s",
                    pipeline.name,
                    exc,
                )

        if not candidates:
            log_or_die(
                self._logger,
                logging.INFO,
                "Run complete: fetched=%d, prefiltered=0, published=0.",
                stats.fetched,
            )
            if not dry_run:
                self._storage.save()
            return stats

        # ------------------------------------------------------------------
        # Stage 2: Batched Gemini Triage (1 call ranks & semantically dedups)
        # ------------------------------------------------------------------
        # Interleave candidates round-robin across pipelines so Armenia feeds
        # never crowd out Indonesia candidates before slicing max_candidates.
        balanced_candidates = _interleave_by_pipeline(candidates)

        winners: list[tuple[Article, PipelineConfig]]
        if self._config.triage.enabled and len(balanced_candidates) > 0:
            batch = balanced_candidates[: self._config.triage.max_candidates]
            recent = self._storage.recent_headlines(
                limit=self._config.triage.recent_headlines_context
            )
            try:
                selections = self._gemini.triage_batch(
                    batch,
                    recent_headlines=recent,
                    max_winners=self._config.max_published_per_run,
                    min_importance=self._config.triage.min_importance,
                    model=self._config.gemini_model,
                )
                winners = [batch[sel.index] for sel in selections]
                stats.triaged = len(winners)
                log_or_die(
                    self._logger,
                    logging.INFO,
                    "Batch triage selected %d/%d candidate(s).",
                    len(winners),
                    len(batch),
                )
            except GeminiQuotaError as exc:
                stats.quota_hit = True
                stats.errors += 1
                log_or_die(
                    self._logger,
                    logging.ERROR,
                    "Gemini quota hit during triage; aborting run: %s",
                    exc,
                )
                self._sender.send_admin_alert(f"Gemini quota hit during triage: {exc}")
                return stats
            except GeminiError as exc:
                stats.errors += 1
                log_or_die(
                    self._logger,
                    logging.WARNING,
                    "Batch triage failed (%s); falling back to sequential processing.",
                    exc,
                )
                winners = batch
        else:
            winners = balanced_candidates

        # ------------------------------------------------------------------
        # Stage 3: Enrich, Rewrite, Validate, and Publish winners
        # ------------------------------------------------------------------
        per_pipeline_published: dict[str, int] = {}

        for article, pipeline in winners:
            if stats.published >= self._config.max_published_per_run:
                break
            if (
                pipeline.max_publish is not None
                and per_pipeline_published.get(pipeline.name, 0) >= pipeline.max_publish
            ):
                stats.skipped += 1
                continue

            try:
                published = self._process_single_winner(
                    article,
                    pipeline,
                    dry_run=dry_run,
                    stats=stats,
                )
            except GeminiQuotaError as exc:
                stats.quota_hit = True
                stats.errors += 1
                log_or_die(
                    self._logger,
                    logging.ERROR,
                    "Gemini quota exhausted; stopping remaining articles: %s",
                    exc,
                )
                self._sender.send_admin_alert(f"Gemini quota exhausted: {exc}")
                break
            except CriticalLogFailure:
                raise
            except Exception as exc:
                stats.errors += 1
                log_or_die(
                    self._logger,
                    logging.ERROR,
                    "Unhandled error on article %r (%s): %s",
                    article.title,
                    pipeline.name,
                    exc,
                )
                continue

            if published:
                stats.published += 1
                per_pipeline_published[pipeline.name] = (
                    per_pipeline_published.get(pipeline.name, 0) + 1
                )

        # Save dedup store atomically only if NOT dry-run and changes exist.
        if not dry_run:
            saved = self._storage.save()
            log_or_die(
                self._logger,
                logging.INFO,
                "Run finished: fetched=%d prefiltered=%d triaged=%d published=%d skipped=%d errors=%d store_saved=%s",
                stats.fetched,
                stats.prefilter_passed,
                stats.triaged,
                stats.published,
                stats.skipped,
                stats.errors,
                saved,
            )
        else:
            log_or_die(
                self._logger,
                logging.INFO,
                "Dry-run finished: fetched=%d prefiltered=%d triaged=%d skipped=%d errors=%d (store untouched)",
                stats.fetched,
                stats.prefilter_passed,
                stats.triaged,
                stats.skipped,
                stats.errors,
            )

        return stats

    def _publish_citizen_video(
        self,
        pipelines: Sequence[PipelineConfig],
        dry_run: bool,
        stats: RunStats,
    ) -> None:
        if not self._config.image.include_video:
            return

        active = {pipeline.name: pipeline for pipeline in pipelines}
        for article, result, media in read_citizen_videos(self._now(), self._logger):
            pipeline = active.get(article.pipeline)
            if pipeline is None:
                continue
            article_id = CITIZEN_VIDEO_ID_PREFIX + compute_article_id(article)
            if self._storage.is_duplicate_for_send(article_id):
                continue

            try:
                post = format_post(
                    result,
                    article,
                    self._config.footer,
                    pipeline=pipeline,
                    media=media,
                    disable_link_preview=self._config.image.disable_link_preview,
                    inline_buttons=self._config.image.inline_buttons,
                    disable_notification=is_quiet_hours(self._config.quiet_hours, now=self._now()),
                    logger=self._logger,
                )
                if not dry_run and stats.published > 0 and self._config.post_delay_seconds > 0:
                    self._sleep(self._config.post_delay_seconds)
                sent = self._sender.send_post(replace(post, require_video=True), dry_run=dry_run)
            except (FormatError, TelegramError) as exc:
                stats.errors += 1
                log_or_die(self._logger, logging.WARNING, "Citizen video failed: %s", exc)
                continue

            if sent:
                self._storage.record_sent(
                    SentRecord(
                        id=article_id,
                        title=article.title,
                        url=article.link,
                        source=article.source,
                        pipeline=pipeline.name,
                        published_ts=article.published,
                        sent_ts=self._now().isoformat(),
                        status="sent",
                        headline=result.headline,
                        category=result.category,
                    )
                )
                self._storage.save()
                stats.published += 1
                return
            if dry_run:
                return

    def run_digest(
        self,
        *,
        hours: float = 24.0,
        dry_run_override: bool | None = None,
    ) -> bool:
        """Generate and send a Daily Digest summarizing the last ``hours`` hours."""
        dry_run = self._config.dry_run if dry_run_override is None else dry_run_override
        self._storage.load()
        recent_records = self._storage.records_since(hours=hours, now=self._now())
        if not recent_records:
            log_or_die(
                self._logger,
                logging.INFO,
                "Daily digest skipped: no published articles in the last %.1f hours.",
                hours,
            )
            return False

        headline, body = self._gemini.generate_digest(
            recent_records, model=self._config.gemini_model
        )
        silent = is_quiet_hours(self._config.quiet_hours, now=self._now())
        digest_poster = (
            generate_news_poster(
                headline,
                category="digest",
                region="Armenia-Indonesia",
                source="Daily Digest",
                excerpt=f"{len(recent_records)} berita pilihan Armenia & Indonesia dalam 24 jam terakhir.",
                brand=self._brand_handle(),
                date_label=self._now().strftime("%d %b %Y").upper(),
            )
            if self._config.image.poster_fallback
            else None
        )
        post = format_digest_post(
            headline,
            body,
            self._config.footer,
            poster_bytes=digest_poster,
            disable_notification=silent,
        )
        sent = self._sender.send_post(post, dry_run=dry_run)
        log_or_die(
            self._logger,
            logging.INFO,
            "Daily digest processed (records=%d, sent=%s, dry_run=%s).",
            len(recent_records),
            sent,
            dry_run,
        )
        return sent

    # ------------------------------------------------------------------
    # Internal pipeline helpers
    # ------------------------------------------------------------------

    def _collect_pipeline_candidates(
        self,
        pipeline: PipelineConfig,
        candidates: list[tuple[Article, PipelineConfig]],
        seen_candidate_ids: set[str],
        seen_candidate_titles: list[str],
        stats: RunStats,
    ) -> None:
        from src.storage import title_similarity

        sim_threshold = self._config.triage.title_similarity_threshold

        for feed_url in pipeline.feed_urls:
            source_name = infer_source_name(feed_url)
            try:
                articles = self._fetcher.fetch_articles(
                    feed_url=feed_url,
                    pipeline=pipeline.name,
                    source=source_name,
                    max_fetch=pipeline.max_fetch,
                    timeout=self._config.http_timeout_seconds,
                )
            except FeedError as exc:
                stats.errors += 1
                log_or_die(
                    self._logger,
                    logging.WARNING,
                    "Feed error [%s | %s]: %s",
                    pipeline.name,
                    feed_url,
                    exc,
                )
                continue

            stats.fetched += len(articles)

            for article in articles:
                # Local prefilter runs BEFORE any Gemini call.
                try:
                    passed = passes_prefilter(article, pipeline)
                except Exception as exc:
                    # Req 5.3: Crime pipeline falls open to Gemini on matcher error.
                    if pipeline.name == "crime":
                        passed = True
                        log_or_die(
                            self._logger,
                            logging.WARNING,
                            "Crime prefilter error (%s); allowing to Gemini.",
                            exc,
                        )
                    else:
                        passed = False
                        stats.errors += 1
                        log_or_die(
                            self._logger,
                            logging.WARNING,
                            "Prefilter error [%s]: %s",
                            pipeline.name,
                            exc,
                        )

                if not passed:
                    stats.skipped += 1
                    continue

                # Stage 1 deduplication (persisted store + in-batch dedup + title similarity).
                article_id = compute_article_id(article)
                if (
                    article_id in seen_candidate_ids
                    or self._storage.is_duplicate(article_id)
                    or self._storage.is_similar_title(article.title, threshold=sim_threshold)
                    or any(
                        title_similarity(article.title, seen_t) >= sim_threshold
                        for seen_t in seen_candidate_titles
                    )
                ):
                    stats.skipped += 1
                    continue

                seen_candidate_ids.add(article_id)
                if article.title:
                    seen_candidate_titles.append(article.title)
                candidates.append((article, pipeline))
                stats.prefilter_passed += 1

    def _process_single_winner(
        self,
        article: Article,
        pipeline: PipelineConfig,
        *,
        dry_run: bool,
        stats: RunStats,
    ) -> bool:
        """Enrich, rewrite, format, send, and persist one candidate article."""
        # Single-fetch enriched extraction (URL resolution + lead text + image/video).
        media = self._extractor.extract_enriched(
            article,
            timeout=self._config.http_timeout_seconds,
            max_chars=self._config.image.max_article_chars,
            include_video=self._config.image.include_video,
        )

        # Re-check Stage 2 dedup using both initial and resolved canonical URLs.
        initial_id = compute_article_id(article)
        canonical_id = compute_article_id(article, canonical_url=media.resolved_url)
        if self._storage.is_duplicate_for_send(initial_id) or self._storage.is_duplicate_for_send(
            canonical_id
        ):
            stats.skipped += 1
            return False

        # Call Gemini to classify, translate & rewrite.
        try:
            result = self._gemini.process_article(
                article,
                pipeline,
                article_text=media.article_text,
                model=self._config.gemini_model,
            )
        except GeminiQuotaError:
            raise
        except GeminiError as exc:
            stats.errors += 1
            log_or_die(
                self._logger,
                logging.WARNING,
                "Gemini failed for %r (%s): %s",
                article.title,
                pipeline.name,
                exc,
            )
            return False

        # Publishing safety gate: only valid PUBLISH with non-empty headline/body.
        if result.decision != "PUBLISH" or not result.headline or not result.body:
            stats.skipped += 1
            log_or_die(
                self._logger,
                logging.INFO,
                "Skipped [%s] %r (decision=%s, reason=%s)",
                pipeline.name,
                article.title,
                result.decision,
                result.reason,
            )
            return False

        # Quiet hours: silence non-breaking posts during configured night window.
        silent = (
            result.category != "breaking"
            and is_quiet_hours(self._config.quiet_hours, now=self._now())
        )

        # Prepare branded 1200x900 broadcast poster:
        # - poster_mode == "always": composite the source photo (when available)
        #   into a magazine-style editorial card, or render dark-mode typographic
        #   card when no valid source photo exists.
        # - poster_mode == "fallback": render poster only when no video/photo exists.
        lead_excerpt = (
            result.body.split("\n\n", 1)[0].strip() if result.body else ""
        )
        poster_mode = (self._config.image.poster_mode or "always").strip().lower()

        def _make_poster(source_image_bytes: bytes | None = None) -> bytes | None:
            return generate_news_poster(
                result.headline,
                category=result.category,
                region=pipeline.region,
                source=article.source,
                excerpt=lead_excerpt,
                brand=self._brand_handle(),
                date_label=self._now().strftime("%d %b %Y").upper(),
                source_image_bytes=source_image_bytes,
                relevance=result.relevance,
                variant_key=article.link or result.headline,
            )

        poster_bytes: bytes | None = None
        if poster_mode == "always" and not media.video_url:
            src_bytes = (
                self._sender.download_image_bytes(media.image_url)
                if media.image_url
                else None
            )
            poster_bytes = _make_poster(source_image_bytes=src_bytes)
        elif (
            poster_mode == "fallback"
            and self._config.image.poster_fallback
            and not media.video_url
            and not media.image_url
        ):
            poster_bytes = _make_poster(source_image_bytes=None)

        try:
            post = format_post(
                result,
                article,
                self._config.footer,
                image_url=media.image_url,
                disable_link_preview=self._config.image.disable_link_preview,
                pipeline=pipeline,
                media=media,
                poster_bytes=poster_bytes,
                inline_buttons=self._config.image.inline_buttons,
                disable_notification=silent,
                logger=self._logger,
            )
        except FormatError as exc:
            stats.errors += 1
            log_or_die(
                self._logger,
                logging.WARNING,
                "Format error for %r: %s",
                article.title,
                exc,
            )
            return False

        # Inter-post delay applies ONLY between confirmed sent posts (never on dry-run).
        if not dry_run and stats.published > 0 and self._config.post_delay_seconds > 0:
            self._sleep(self._config.post_delay_seconds)

        try:
            sent = self._sender.send_post(
                post,
                dry_run=dry_run,
                fallback_poster_fn=_make_poster if self._config.image.poster_fallback else None,
            )
        except TelegramError as exc:
            stats.errors += 1
            log_or_die(
                self._logger,
                logging.ERROR,
                "Telegram delivery failed for %r: %s",
                article.title,
                exc,
            )
            return False

        # Record ONLY on confirmed send (never in dry-run).
        if sent:
            sent_ts = self._now().isoformat()
            record = SentRecord(
                id=canonical_id,
                title=article.title,
                url=media.resolved_url or article.link,
                source=article.source,
                pipeline=pipeline.name,
                published_ts=article.published,
                sent_ts=sent_ts,
                status="sent",
                headline=result.headline,
                category=result.category,
            )
            self._storage.record_sent(record)
            self._storage.mark_seen_this_run(initial_id, title=article.title)
            self._storage.mark_seen_this_run(canonical_id, title=result.headline)
            log_or_die(
                self._logger,
                logging.INFO,
                "Published [%s | %s] %s",
                pipeline.name,
                result.category,
                result.headline,
            )
            return True

        return False

    def _brand_handle(self) -> str:
        text = (self._config.footer.text or "").strip()
        for token in text.split():
            if token.startswith("@"):
                return token
        return "@ArmeniaUpdateID"


def _interleave_by_pipeline(
    candidates: list[tuple[Article, PipelineConfig]],
) -> list[tuple[Article, PipelineConfig]]:
    """Round-robin interleave candidates across pipelines so every region gets fair triage slots."""
    buckets: dict[str, list[tuple[Article, PipelineConfig]]] = {}
    order: list[str] = []
    for item in candidates:
        name = item[1].name
        if name not in buckets:
            buckets[name] = []
            order.append(name)
        buckets[name].append(item)

    interleaved: list[tuple[Article, PipelineConfig]] = []
    idx = 0
    while True:
        added = False
        for name in order:
            bucket = buckets[name]
            if idx < len(bucket):
                interleaved.append(bucket[idx])
                added = True
        if not added:
            break
        idx += 1
    return interleaved


def build_services(
    config_path: str = "config.yaml",
    env: dict[str, str] | None = None,
    *,
    http_client: HttpClient | None = None,
    gemini_client: GeminiClient | None = None,
    target_override: str | None = None,
) -> tuple[NewsBotOrchestrator, AppConfig, Secrets, logging.Logger, httpx.Client | None]:
    """Bootstrap configuration, secrets, logger, and all subsystems."""
    env_map = os.environ if env is None else env
    config = load_config(config_path)
    validate_required_env(env_map)
    secrets = load_secrets(env_map)
    logger = configure_logger(config.log_level, secrets)

    owned_http: httpx.Client | None = None
    if http_client is None:
        owned_http = httpx.Client(follow_redirects=True)
        http_client = owned_http

    if gemini_client is None:
        gemini_client = GoogleGenAIClient(
            api_key=secrets.gemini_api_key,
            timeout=config.http_timeout_seconds,
        )

    if target_override:
        resolved_targets = parse_telegram_targets(target_override)
    elif config.telegram_targets:
        # Use explicit config.yaml targets directly so setting TELEGRAM_CHAT_ID
        # to an @username alias (e.g. @ArmeniaUpdateID) never double-posts to
        # the same numeric chat_id (e.g. -1003753977960).
        resolved_targets = deduplicate_targets(list(config.telegram_targets))
    else:
        resolved_targets = parse_telegram_targets(secrets.telegram_chat_id)

    fetcher = RSS_Fetcher(http_client)
    extractor = Article_Extractor(
        http_client,
        min_width=config.image.min_width,
        min_height=config.image.min_height,
        reject_patterns=config.image.reject_patterns,
    )
    gemini = Gemini_Processor(gemini_client, default_model=config.gemini_model)
    sender = Telegram_Sender(
        http_client,
        secrets,
        targets=resolved_targets,
        timeout=config.http_timeout_seconds,
        logger=logger,
    )
    storage = Storage(path=config.storage_path, logger=logger)
    orchestrator = NewsBotOrchestrator(
        config=config,
        fetcher=fetcher,
        extractor=extractor,
        gemini=gemini,
        sender=sender,
        storage=storage,
        logger=logger,
    )
    return orchestrator, config, secrets, logger, owned_http


def _load_dotenv_if_present(dotenv_path: str = ".env") -> None:
    """Lightweight .env loader for local development without extra dependencies."""
    if not os.path.exists(dotenv_path):
        return
    try:
        with open(dotenv_path, "r", encoding="utf-8") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
    except OSError:
        pass


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Armenia & Indonesia Telegram News Bot (@ArmeniaUpdateID)"
    )
    parser.add_argument(
        "--config",
        default="config.yaml",
        help="Path to config.yaml (default: config.yaml)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview formatted posts without sending to Telegram or saving dedup state.",
    )
    parser.add_argument(
        "--pipeline",
        default="all",
        help="Run a single pipeline (general, crime, indonesia) or 'all'.",
    )
    parser.add_argument(
        "--digest",
        action="store_true",
        help="Generate and post a Daily Digest summarizing the last 24 hours.",
    )
    parser.add_argument(
        "--digest-hours",
        type=float,
        default=24.0,
        help="Lookback window in hours for --digest mode (default: 24).",
    )
    parser.add_argument(
        "--target",
        default=None,
        help="Override destination target(s), e.g. '@MyTestChannel' or '@Group/2351'.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    _load_dotenv_if_present()
    args = parse_args(argv)

    try:
        orchestrator, _config, _secrets, logger, owned_http = build_services(
            config_path=args.config,
            target_override=args.target,
        )
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    try:
        dry_run_override = True if args.dry_run else None
        if args.digest:
            orchestrator.run_digest(
                hours=args.digest_hours,
                dry_run_override=dry_run_override,
            )
        else:
            orchestrator.run(
                dry_run_override=dry_run_override,
                pipeline_filter=args.pipeline,
            )
        return 0
    except CriticalLogFailure as exc:
        print(f"Critical logging failure: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        logger.error("Fatal unhandled error: %s", exc)
        return 1
    finally:
        if owned_http is not None:
            owned_http.close()


if __name__ == "__main__":
    raise SystemExit(main())
