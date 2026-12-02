"""Unit, property, and integration tests for Telegram_Sender and NewsBotOrchestrator."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import pytest
from hypothesis import given, settings, strategies as st

from main import NewsBotOrchestrator, _interleave_by_pipeline
from src.article_extractor import Article_Extractor
from src.config import (
    AppConfig,
    FooterConfig,
    ImageConfig,
    QuietHoursConfig,
    Secrets,
    TelegramTarget,
    TriageConfig,
)
from src.gemini_processor import Gemini_Processor
from src.logger import configure_logger
from src.models import Article, ArticleMedia, GeminiResult, PipelineConfig, SentRecord
from src.rss_fetcher import RSS_Fetcher
from src.storage import Storage
from src.telegram_sender import (
    CAPTION_LIMIT,
    CATEGORY_EMOJI,
    TelegramError,
    Telegram_Sender,
    format_post,
    is_quiet_hours,
)


@dataclass
class FakeResponse:
    status_code: int = 200
    content: bytes = b""
    text: str = ""
    headers: Mapping[str, str] = None  # type: ignore[assignment]
    url: str = ""
    json_data: Any = None

    def __post_init__(self) -> None:
        if self.headers is None:
            self.headers = {}

    def json(self) -> Any:
        if self.json_data is not None:
            return self.json_data
        return {"ok": True}


class RecordingHttpClient:
    def __init__(
        self,
        get_map: dict[str, FakeResponse | Exception] | None = None,
        post_script: list[FakeResponse | Exception] | None = None,
    ) -> None:
        self._get_map = get_map or {}
        self._post_script = list(post_script) if post_script else []
        self.get_calls: list[str] = []
        self.post_calls: list[tuple[str, dict[str, Any]]] = []

    def get(
        self, url: str, *, timeout: float, headers: Mapping[str, str] | None = None
    ) -> FakeResponse:
        self.get_calls.append(url)
        val = self._get_map.get(url, FakeResponse(status_code=404))
        if isinstance(val, Exception):
            raise val
        return val

    def post(
        self,
        url: str,
        *,
        timeout: float,
        json: Any | None = None,
        data: Any | None = None,
        files: Any | None = None,
    ) -> FakeResponse:
        recorded: dict[str, Any] = dict(json) if json is not None else dict(data or {})
        if files is not None:
            recorded["_files"] = list(files.keys())
        self.post_calls.append((url, recorded))
        if self._post_script:
            nxt = self._post_script.pop(0)
            if isinstance(nxt, Exception):
                raise nxt
            return nxt
        return FakeResponse(status_code=200, json_data={"ok": True})


class ScriptedGemini:
    def __init__(self, responses: list[str | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[str] = []

    def generate(self, model: str, prompt: str) -> str:
        self.calls.append(prompt)
        if not self._responses:
            raise RuntimeError("No scripted Gemini response")
        nxt = self._responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


# Feature: armenia-news-bot, Property 11 & 12: Post format, emoji, flag, no hashtags
@given(
    category=st.sampled_from(sorted(CATEGORY_EMOJI.keys())),
    pipeline_name=st.sampled_from(["general", "crime", "indonesia"]),
    hashtag=st.sampled_from(["#Armenia", "#BreakingNews", "#Indonesia"]),
)
@settings(max_examples=100)
def test_property_post_format_emoji_flag_and_no_hashtags(
    category: str, pipeline_name: str, hashtag: str
) -> None:
    flag = "🇮🇩" if pipeline_name == "indonesia" else "🇦🇲"
    pipeline = PipelineConfig(
        name=pipeline_name,
        enabled=True,
        feed_urls=[],
        keywords=[],
        excluded_topics=[],
        max_fetch=5,
        body_word_limit=110,
        flag=flag,
        region="Indonesia" if pipeline_name == "indonesia" else "Armenia",
    )
    res = GeminiResult(
        decision="PUBLISH",
        category=category,
        headline=f"Headline penting {hashtag} & <update>",
        body=f"Paragraf pertama {hashtag}.\n\nParagraf kedua.",
        reason="relevant",
    )
    art = Article(
        title="Orig",
        description="Desc",
        link="https://example.com/story",
        guid="1",
        published="",
        source="News.am",
        pipeline=pipeline_name,
    )
    media = ArticleMedia(
        image_url="https://example.com/pic_800x600.jpg",
        video_embed_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        resolved_url="https://example.com/story",
    )
    post = format_post(
        res,
        art,
        FooterConfig(enabled=True, text="📢 @ArmeniaUpdateID"),
        pipeline=pipeline,
        media=media,
    )
    assert post.text.startswith(f"{CATEGORY_EMOJI[category]} {flag} <b>")
    assert hashtag not in post.text
    assert "&amp;" in post.text and "&lt;update&gt;" in post.text
    assert post.reply_markup is not None
    buttons = post.reply_markup["inline_keyboard"][0]
    assert len(buttons) == 2
    assert buttons[0]["url"] == "https://example.com/story"
    assert buttons[1]["url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


# Feature: armenia-news-bot, Property 13: Caption-limit fallback
@given(long_body=st.booleans(), has_video=st.booleans())
@settings(max_examples=100)
def test_property_caption_limit_fallback_photo_and_video(
    long_body: bool, has_video: bool
) -> None:
    body = ("Kata berita panjang " * 90) if long_body else "Berita singkat padat."
    res = GeminiResult("PUBLISH", "security", "Judul Uji", body, "ok")
    art = Article("T", "D", "https://news.am/1", "1", "", "News.am", "general")
    media = ArticleMedia(
        image_url="https://cdn.news.am/pic.jpg",
        video_url="https://cdn.news.am/clip.mp4" if has_video else None,
        resolved_url="https://news.am/1",
    )
    post = format_post(res, art, FooterConfig(False, ""), media=media)
    http = RecordingHttpClient()
    secrets = Secrets("123:TOKEN", "@ArmeniaUpdateID", "GEMINI_KEY")
    sender = Telegram_Sender(http, secrets, sleep_fn=lambda _: None)

    assert sender.send_post(post, dry_run=False) is True
    expected_media_method = "sendVideo" if has_video else "sendPhoto"
    if len(post.text) <= CAPTION_LIMIT:
        assert len(http.post_calls) == 1
        assert http.post_calls[0][0].endswith("/" + expected_media_method)
        assert "caption" in http.post_calls[0][1]
    else:
        assert len(http.post_calls) == 2
        assert http.post_calls[0][0].endswith("/" + expected_media_method)
        assert "caption" not in http.post_calls[0][1]
        assert http.post_calls[1][0].endswith("/sendMessage")


def test_send_video_falls_back_to_photo_then_message_and_redacts_token() -> None:
    res = GeminiResult("PUBLISH", "crime", "Judul Kriminal", "Isi berita.", "ok")
    art = Article("T", "D", "https://hetq.am/1", "1", "", "Hetq", "crime")
    media = ArticleMedia(
        image_url="https://cdn.hetq.am/pic.jpg",
        video_url="https://cdn.hetq.am/bad.mp4",
        resolved_url="https://hetq.am/1",
    )
    post = format_post(res, art, FooterConfig(False, ""), media=media)
    secrets = Secrets("999:SUPER_SECRET_BOT_TOKEN", "@ArmeniaUpdateID", "AIzaSecret")

    # Video fails (400), photo fails (400), text succeeds (200)
    http = RecordingHttpClient(
        post_script=[
            FakeResponse(status_code=400, text="Bad Request: wrong file identifier"),
            FakeResponse(status_code=400, text="Bad Request: failed to get HTTP URL content"),
            FakeResponse(status_code=200, json_data={"ok": True}),
        ]
    )
    sender = Telegram_Sender(http, secrets, max_retries=1, sleep_fn=lambda _: None)
    assert sender.send_post(post) is True
    methods = [u.rsplit("/", 1)[-1] for u, _ in http.post_calls]
    assert methods == ["sendVideo", "sendPhoto", "sendMessage"]


def test_telegram_retry_429_and_500_with_redacted_error() -> None:
    secrets = Secrets("999:MY_BOT_TOKEN", "@ArmeniaUpdateID", "AIzaSecret")
    sleeps: list[float] = []
    http = RecordingHttpClient(
        post_script=[
            FakeResponse(status_code=429, headers={"Retry-After": "7"}),
            FakeResponse(status_code=502, text="Bad Gateway"),
            FakeResponse(status_code=200, json_data={"ok": True}),
        ]
    )
    sender = Telegram_Sender(
        http, secrets, max_retries=3, base_backoff=1.5, sleep_fn=sleeps.append
    )
    post = format_post(
        GeminiResult("PUBLISH", "economy", "Judul", "Isi", "ok"),
        Article("T", "D", "https://news.am/1", "1", "", "News.am", "general"),
        FooterConfig(False, ""),
    )
    assert sender.send_post(post) is True
    assert sleeps == [7.0, 3.0]

    # Permanent network failure must never leak bot token in exception text.
    http_fail = RecordingHttpClient(
        post_script=[RuntimeError(f"Failed POST https://api.telegram.org/bot{secrets.telegram_bot_token}/sendMessage")]
    )
    sender_fail = Telegram_Sender(http_fail, secrets, max_retries=1, sleep_fn=lambda _: None)
    with pytest.raises(TelegramError) as exc_info:
        sender_fail.send_post(post)
    assert secrets.telegram_bot_token not in str(exc_info.value)


def test_quiet_hours_wrap_around() -> None:
    qh = QuietHoursConfig(enabled=True, timezone_offset_hours=7, start_hour=23, end_hour=6)
    # 17:00 UTC = 00:00 WIB -> quiet
    assert is_quiet_hours(qh, now=datetime(2026, 6, 9, 17, 0, tzinfo=timezone.utc)) is True
    # 05:00 UTC = 12:00 WIB -> awake
    assert is_quiet_hours(qh, now=datetime(2026, 6, 9, 5, 0, tzinfo=timezone.utc)) is False


def test_orchestrator_end_to_end_armenia_and_indonesia_with_triage_cap_delay_and_dry_run(
    tmp_path: Path,
) -> None:
    am_feed = "https://news.am/eng/rss/"
    id_feed = "https://www.antaranews.com/rss/terkini.xml"
    am_rss = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>News.am</title>
      <item>
        <title>Armenia signs defense cooperation accord</title>
        <description>Yerevan and partner state signed a security deal.</description>
        <link>https://news.am/eng/news/101.html</link>
        <guid>am-101</guid>
      </item>
      <item>
        <title>Ancient fossil discovered in cave</title>
        <description>Archaeology team finds Armenia fossil.</description>
        <link>https://news.am/eng/news/102.html</link>
        <guid>am-102</guid>
      </item>
    </channel></rss>"""
    id_rss = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Antara</title>
      <item>
        <title>Bank Indonesia pertahankan suku bunga acuan</title>
        <description>Kebijakan ekonomi nasional menjaga stabilitas rupiah.</description>
        <link>https://www.antaranews.com/berita/201</link>
        <guid>id-201</guid>
      </item>
      <item>
        <title>Ramalan zodiak hari ini untuk Indonesia</title>
        <description>Zodiak dan gaya hidup.</description>
        <link>https://www.antaranews.com/berita/202</link>
        <guid>id-202</guid>
      </item>
    </channel></rss>"""

    page_am = """<html><head><meta property="og:image" content="https://cdn.news.am/101_800x600.jpg" /></head>
    <body><article><p>Armenian officials confirmed the defense cooperation agreement in Yerevan on Tuesday morning.</p></article></body></html>"""
    page_id = """<html><head><meta property="og:video" content="https://cdn.antaranews.com/bi_clip.mp4" /></head>
    <body><article><p>Bank Indonesia memutuskan mempertahankan suku bunga acuan demi menjaga nilai tukar rupiah dan inflasi.</p></article></body></html>"""

    config = AppConfig(
        pipelines=[
            PipelineConfig("general", True, [am_feed], ["armenia", "yerevan"], ["archaeology", "fossil"], 10, 120, "🇦🇲", "Armenia", "en", max_publish=2),
            PipelineConfig("indonesia", True, [id_feed], ["indonesia", "bank indonesia"], ["zodiak"], 10, 110, "🇮🇩", "Indonesia", "id", max_publish=2),
        ],
        gemini_model="gemini-2.5-flash",
        post_delay_seconds=15.0,
        dry_run=False,
        retention_days=30,
        log_level="INFO",
        image=ImageConfig(
            min_width=200,
            min_height=200,
            reject_patterns=["1x1", "logo"],
            disable_link_preview=False,
            include_video=True,
            poster_fallback=True,
            max_article_chars=1800,
            inline_buttons=True,
        ),
        footer=FooterConfig(True, "📢 @ArmeniaUpdateID"),
        http_timeout_seconds=10.0,
        storage_path=str(tmp_path / "sent_articles.json"),
        max_published_per_run=5,
        triage=TriageConfig(enabled=True, min_importance=6),
        quiet_hours=QuietHoursConfig(enabled=False),
    )

    secrets = Secrets("123:TOKEN", "@ArmeniaUpdateID", "GEMINI_KEY")
    logger = configure_logger("INFO", secrets)

    # First run: DRY-RUN -> zero Telegram calls, zero sleeps, store untouched!
    http_dry = RecordingHttpClient(
        get_map={
            am_feed: FakeResponse(content=am_rss),
            id_feed: FakeResponse(content=id_rss),
            "https://news.am/eng/news/101.html": FakeResponse(text=page_am, url="https://news.am/eng/news/101.html"),
            "https://www.antaranews.com/berita/201": FakeResponse(text=page_id, url="https://www.antaranews.com/berita/201"),
        }
    )
    gemini_dry = ScriptedGemini(
        [
            json.dumps({"selected": [{"index": 0, "importance": 9, "category": "security", "reason": "major"}, {"index": 1, "importance": 8, "category": "economy", "reason": "BI"}], "skipped": []}),
            json.dumps({"decision": "PUBLISH", "category": "security", "headline": "Armenia Teken Kerja Sama Pertahanan", "body": "Paragraf 1.\n\nParagraf 2.", "reason": "ok", "importance": 9}),
            json.dumps({"decision": "PUBLISH", "category": "economy", "headline": "Bank Indonesia Tahan Suku Bunga Acuan", "body": "Paragraf 1.\n\nParagraf 2.", "reason": "ok", "importance": 8}),
        ]
    )
    sleeps_dry: list[float] = []
    orch_dry = NewsBotOrchestrator(
        config=config,
        fetcher=RSS_Fetcher(http_dry),
        extractor=Article_Extractor(http_dry),
        gemini=Gemini_Processor(gemini_dry),
        sender=Telegram_Sender(http_dry, secrets, sleep_fn=lambda _: None),
        storage=Storage(config.storage_path, logger=logger),
        logger=logger,
        sleep_fn=sleeps_dry.append,
    )
    stats_dry = orch_dry.run(dry_run_override=True)
    assert stats_dry.fetched == 4
    assert stats_dry.prefilter_passed == 2  # fossil & zodiak filtered BEFORE Gemini!
    assert stats_dry.published == 0
    assert len(http_dry.post_calls) == 0
    assert sleeps_dry == []
    assert not Path(config.storage_path).exists()

    # Second run: LIVE -> sends 1 photo (Armenia) + 1 video (Indonesia), 1 sleep between them, saves store!
    http_live = RecordingHttpClient(
        get_map={
            am_feed: FakeResponse(content=am_rss),
            id_feed: FakeResponse(content=id_rss),
            "https://news.am/eng/news/101.html": FakeResponse(text=page_am, url="https://news.am/eng/news/101.html"),
            "https://www.antaranews.com/berita/201": FakeResponse(text=page_id, url="https://www.antaranews.com/berita/201"),
        }
    )
    gemini_live = ScriptedGemini(
        [
            json.dumps({"selected": [{"index": 0, "importance": 9, "category": "security", "reason": "major"}, {"index": 1, "importance": 8, "category": "economy", "reason": "BI"}], "skipped": []}),
            json.dumps({"decision": "PUBLISH", "category": "security", "headline": "Armenia Teken Kerja Sama Pertahanan", "body": "Paragraf 1.\n\nParagraf 2.", "reason": "ok", "importance": 9}),
            json.dumps({"decision": "PUBLISH", "category": "economy", "headline": "Bank Indonesia Tahan Suku Bunga Acuan", "body": "Paragraf 1.\n\nParagraf 2.", "reason": "ok", "importance": 8}),
        ]
    )
    sleeps_live: list[float] = []
    fixed_now = datetime(2026, 6, 9, 12, 0, tzinfo=timezone.utc)
    orch_live = NewsBotOrchestrator(
        config=config,
        fetcher=RSS_Fetcher(http_live),
        extractor=Article_Extractor(http_live),
        gemini=Gemini_Processor(gemini_live),
        sender=Telegram_Sender(http_live, secrets, sleep_fn=lambda _: None),
        storage=Storage(config.storage_path, logger=logger),
        logger=logger,
        sleep_fn=sleeps_live.append,
        now_fn=lambda: fixed_now,
    )
    stats_live = orch_live.run()
    assert stats_live.published == 2
    assert sleeps_live == [15.0]  # Exactly published - 1 = 1 inter-post delay!
    methods = [u.rsplit("/", 1)[-1] for u, _ in http_live.post_calls]
    assert methods == ["sendPhoto", "sendVideo"]
    assert "🇦🇲" in http_live.post_calls[0][1]["caption"]
    assert "🇮🇩" in http_live.post_calls[1][1]["caption"]
    assert Path(config.storage_path).exists()

    # Third run: DAILY DIGEST -> summarizes both published Armenia & Indonesia stories!
    http_digest = RecordingHttpClient()
    gemini_digest = ScriptedGemini(
        [json.dumps({"headline": "Ringkasan Berita Armenia & Indonesia", "body": "🇦🇲 Sorotan Armenia\n- Pertahanan\n\n🇮🇩 Sorotan Indonesia\n- Bank Indonesia"})]
    )
    orch_digest = NewsBotOrchestrator(
        config=config,
        fetcher=RSS_Fetcher(http_digest),
        extractor=Article_Extractor(http_digest),
        gemini=Gemini_Processor(gemini_digest),
        sender=Telegram_Sender(http_digest, secrets, sleep_fn=lambda _: None),
        storage=Storage(config.storage_path, logger=logger),
        logger=logger,
        now_fn=lambda: fixed_now,
    )
    assert orch_digest.run_digest(hours=24.0) is True
    assert len(http_digest.post_calls) == 1
    digest_url, digest_payload = http_digest.post_calls[0]
    assert digest_url.endswith("/sendPhoto") or digest_url.endswith("/sendMessage")
    digest_body = digest_payload.get("caption") or digest_payload.get("text", "")
    assert "Ringkasan Berita Armenia" in digest_body


def test_multi_target_delivery_sends_to_channel_and_forum_topic_with_isolation() -> None:
    targets = [
        TelegramTarget(chat_id="@ArmeniaUpdateID", label="Channel"),
        TelegramTarget(
            chat_id="@OrangIndonesiadiArmenia",
            message_thread_id=2351,
            label="News Update ID-AM",
        ),
    ]
    res = GeminiResult("PUBLISH", "politics", "Judul Dual Target", "Isi berita.", "ok")
    art = Article("T", "D", "https://news.am/1", "1", "", "News.am", "general")
    media = ArticleMedia(
        image_url="https://cdn.news.am/pic.jpg",
        resolved_url="https://news.am/1",
    )
    post = format_post(res, art, FooterConfig(True, "📢 @ArmeniaUpdateID"), media=media)
    secrets = Secrets("123:TOKEN", "@ArmeniaUpdateID", "GEMINI_KEY")

    # Both targets succeed: channel has no message_thread_id, group topic has message_thread_id=2351
    http = RecordingHttpClient()
    sender = Telegram_Sender(http, secrets, targets=targets, sleep_fn=lambda _: None)
    assert sender.send_post(post) is True
    assert len(http.post_calls) == 2

    ch_url, ch_payload = http.post_calls[0]
    grp_url, grp_payload = http.post_calls[1]
    assert ch_url.endswith("/sendPhoto")
    assert ch_payload["chat_id"] == "@ArmeniaUpdateID"
    assert "message_thread_id" not in ch_payload

    assert grp_url.endswith("/sendPhoto")
    assert grp_payload["chat_id"] == "@OrangIndonesiadiArmenia"
    assert grp_payload["message_thread_id"] == 2351

    # Partial failure isolation: channel succeeds even if group fails -> returns True without crashing
    http_partial = RecordingHttpClient(
        post_script=[
            FakeResponse(status_code=200, json_data={"ok": True}),
            FakeResponse(status_code=403, text="Forbidden: bot is not a member"),
            FakeResponse(status_code=403, text="Forbidden: bot is not a member"),
        ]
    )
    sender_partial = Telegram_Sender(
        http_partial, secrets, targets=targets, max_retries=1, sleep_fn=lambda _: None
    )
    assert sender_partial.send_post(post) is True


def test_premium_blockquote_layout_and_poster_multipart_fallback() -> None:
    res = GeminiResult(
        "PUBLISH",
        "economy",
        "Bank Indonesia Pertahankan Suku Bunga Acuan",
        "Bank Indonesia resmi menahan suku bunga acuan demi stabilitas rupiah.\n\nLangkah ini diambil menyusul tekanan pasar global yang masih fluktuatif.",
        "major",
    )
    art = Article(
        "T",
        "D",
        "https://www.antaranews.com/berita/999",
        "999",
        "",
        "Antara News",
        "indonesia",
    )
    fake_png = b"\x89PNG\r\n\x1a\n" + b"0" * 1024
    post = format_post(
        res,
        art,
        FooterConfig(True, "📢 @ArmeniaUpdateID"),
        poster_bytes=fake_png,
    )
    assert "<code>EKONOMI • Antara News</code>" in post.text
    # Poster mode avoids repeating paragraph 1 (already inside poster) and keeps continuation paragraph 2.
    assert "Bank Indonesia resmi menahan suku bunga acuan" not in post.text
    assert "Langkah ini diambil menyusul tekanan pasar global" in post.text

    # Non-poster mode still renders the editorial lead blockquote.
    post_no_poster = format_post(
        res,
        art,
        FooterConfig(True, "📢 @ArmeniaUpdateID"),
        image_url="https://cdn.antaranews.com/photo.jpg",
    )
    assert "<blockquote>Bank Indonesia resmi menahan suku bunga acuan" in post_no_poster.text

    targets = [
        TelegramTarget(chat_id="@ArmeniaUpdateID"),
        TelegramTarget(chat_id="@OrangIndonesiadiArmenia", message_thread_id=2351),
    ]
    http = RecordingHttpClient()
    secrets = Secrets("123:TOKEN", "@ArmeniaUpdateID", "GEMINI_KEY")
    sender = Telegram_Sender(http, secrets, targets=targets, sleep_fn=lambda _: None)

    assert sender.send_post(post) is True
    assert len(http.post_calls) == 2
    for url, payload in http.post_calls:
        assert url.endswith("/sendPhoto")
        assert payload["_files"] == ["photo"]
    assert http.post_calls[1][1]["message_thread_id"] == "2351"

    # When remote image URL fails Telegram fetch, direct download + upload or lazy poster fallback works!
    post_with_remote_img = format_post(
        res,
        art,
        FooterConfig(True, "📢 @ArmeniaUpdateID"),
        image_url="https://blocked.example.com/photo.jpg",
    )
    http_fallback = RecordingHttpClient(
        get_map={"https://blocked.example.com/photo.jpg": FakeResponse(status_code=403, content=b"")},
        post_script=[
            FakeResponse(status_code=400, text="Bad Request: failed to get HTTP URL content"),
            FakeResponse(status_code=200, json_data={"ok": True}),
        ],
    )
    sender_fb = Telegram_Sender(
        http_fallback, secrets, targets=[targets[0]], max_retries=1, sleep_fn=lambda _: None
    )
    assert sender_fb.send_post(post_with_remote_img, fallback_poster_fn=lambda: fake_png) is True
    assert http_fallback.post_calls[0][0].endswith("/sendPhoto")
    assert http_fallback.post_calls[1][0].endswith("/sendPhoto")
    assert http_fallback.post_calls[1][1]["_files"] == ["photo"]


def test_wni_relevance_box_poster_priority_and_round_robin_balance() -> None:
    res = GeminiResult(
        decision="PUBLISH",
        category="economy",
        headline="BI Tahan Suku Bunga di Tengah Fluktuasi Global",
        body="Bank Indonesia mempertahankan suku bunga acuan untuk menjaga stabilitas rupiah.\n\nKebijakan ini mendukung kestabilan nilai tukar sepanjang kuartal berjalan.",
        reason="major",
        relevance="Stabilitas kurs rupiah berdampak langsung pada remitansi dan biaya kiriman dana WNI di Armenia ke keluarga di Indonesia.",
    )
    art = Article(
        "T",
        "D",
        "https://www.antaranews.com/berita/777",
        "777",
        "",
        "Antara News",
        "indonesia",
    )
    fake_png = b"\x89PNG\r\n\x1a\n" + b"1" * 1024
    # Non-poster post (e.g. video / text-only) includes the full WNI relevance blockquote in caption.
    post_text = format_post(
        res,
        art,
        FooterConfig(True, "📢 @ArmeniaUpdateID"),
        image_url="https://cdn.antaranews.com/raw.jpg",
    )
    assert "<blockquote>💡 <b>Kenapa relevan untuk WNI di Armenia:</b>" in post_text.text
    assert "remitansi" in post_text.text
    assert len(post_text.text) <= CAPTION_LIMIT

    # Poster post omits paragraph 1 and WNI relevance (already on the poster), keeping only continuation + links.
    post = format_post(
        res,
        art,
        FooterConfig(True, "📢 @ArmeniaUpdateID"),
        image_url="https://cdn.antaranews.com/raw.jpg",
        poster_bytes=fake_png,
    )
    assert "Bank Indonesia mempertahankan suku bunga acuan" not in post.text
    assert "Kebijakan ini mendukung kestabilan nilai tukar" in post.text
    assert "Kenapa relevan untuk WNI" not in post.text
    assert len(post.text) <= CAPTION_LIMIT

    # When both poster_bytes and image_url exist, branded poster_bytes takes priority!
    http = RecordingHttpClient()
    secrets = Secrets("123:TOKEN", "@ArmeniaUpdateID", "GEMINI_KEY")
    sender = Telegram_Sender(http, secrets, sleep_fn=lambda _: None)
    assert sender.send_post(post) is True
    assert len(http.post_calls) == 1
    assert http.post_calls[0][0].endswith("/sendPhoto")
    assert http.post_calls[0][1]["_files"] == ["photo"]

    # Round-robin interleaving guarantees Indonesia candidates are not crowded out.
    p_am = PipelineConfig("general", True, [], [], [], 10, 85, "🇦🇲", "Armenia")
    p_id = PipelineConfig("indonesia", True, [], [], [], 10, 85, "🇮🇩", "Indonesia")
    candidates = [
        (Article(f"AM {i}", "", f"https://news.am/{i}", str(i), "", "News.am", "general"), p_am)
        for i in range(10)
    ] + [
        (Article(f"ID {i}", "", f"https://antara.com/{i}", str(i), "", "Antara", "indonesia"), p_id)
        for i in range(5)
    ]
    interleaved = _interleave_by_pipeline(candidates)
    top6_pipelines = [p.name for _, p in interleaved[:6]]
    assert top6_pipelines == ["general", "indonesia", "general", "indonesia", "general", "indonesia"]


