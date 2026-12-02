"""Unit and property tests for Gemini_Processor and Storage."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from src.gemini_processor import (
    GeminiError,
    GeminiQuotaError,
    Gemini_Processor,
)
from src.models import Article, PipelineConfig, SentRecord
from src.storage import Storage, compute_article_id, normalize_url, title_similarity


class ScriptedGeminiClient:
    def __init__(self, responses: list[str | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def generate(self, model: str, prompt: str) -> str:
        self.calls.append((model, prompt))
        if not self._responses:
            raise RuntimeError("No scripted response left")
        nxt = self._responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def _sample_pipeline(name: str = "general", max_publish: int | None = None) -> PipelineConfig:
    return PipelineConfig(
        name=name,
        enabled=True,
        feed_urls=[],
        keywords=["armenia"],
        excluded_topics=[],
        max_fetch=10,
        body_word_limit=120,
        flag="🇮🇩" if name == "indonesia" else "🇦🇲",
        region="Indonesia" if name == "indonesia" else "Armenia",
        max_publish=max_publish,
    )


def _sample_article(title: str = "Armenia signs deal", pipeline: str = "general") -> Article:
    return Article(
        title=title,
        description="Official announcement in Yerevan.",
        link="https://news.am/eng/news/100.html",
        guid="100",
        published="2026-06-09T10:00:00Z",
        source="News.am",
        pipeline=pipeline,
    )


@given(
    bad_first=st.sampled_from(
        [
            "NOT JSON",
            "SKIP",
            '{"decision": "MAYBE", "category": "politics", "headline": "x", "body": "y", "reason": "z"}',
            '{"decision": "PUBLISH", "category": "unknown_cat", "headline": "x", "body": "y", "reason": "z"}',
        ]
    ),
    second_valid=st.booleans(),
)
@settings(max_examples=100)
def test_property_repair_retry_exactly_once(bad_first: str, second_valid: bool) -> None:
    valid_json = json.dumps(
        {
            "decision": "PUBLISH",
            "category": "diplomacy",
            "headline": "Armenia Teken Kerja Sama Regional",
            "body": "Paragraf satu.\n\nParagraf dua.",
            "reason": "relevant",
            "importance": 8,
        }
    )
    second = valid_json if second_valid else "STILL BROKEN"
    client = ScriptedGeminiClient([bad_first, second])
    proc = Gemini_Processor(client)

    if second_valid:
        res = proc.process_article(_sample_article(), _sample_pipeline())
        assert res.decision == "PUBLISH"
        assert res.category == "diplomacy"
    else:
        with pytest.raises(GeminiError):
            proc.process_article(_sample_article(), _sample_pipeline())

    assert len(client.calls) == 2


def test_gemini_quota_error_raised_immediately() -> None:
    client = ScriptedGeminiClient([RuntimeError("429 RESOURCE_EXHAUSTED quota exceeded")])
    proc = Gemini_Processor(client)
    with pytest.raises(GeminiQuotaError):
        proc.process_article(_sample_article(), _sample_pipeline())
    assert len(client.calls) == 1


def test_batch_triage_ranks_respects_caps_and_min_importance() -> None:
    p_gen = _sample_pipeline("general", max_publish=1)
    p_id = _sample_pipeline("indonesia", max_publish=2)
    candidates = [
        (_sample_article("Armenia border talks", "general"), p_gen),
        (_sample_article("Armenia minor event", "general"), p_gen),
        (_sample_article("Bank Indonesia tahan suku bunga", "indonesia"), p_id),
        (_sample_article("Berita ringan skor bola", "indonesia"), p_id),
    ]
    triage_json = json.dumps(
        {
            "selected": [
                {"index": 1, "importance": 7, "category": "politics", "reason": "ok"},
                {"index": 0, "importance": 9, "category": "diplomacy", "reason": "major"},
                {"index": 2, "importance": 8, "category": "economy", "reason": "major ID"},
                {"index": 3, "importance": 3, "category": "national", "reason": "too low"},
            ],
            "skipped": [],
        }
    )
    client = ScriptedGeminiClient([triage_json])
    proc = Gemini_Processor(client)
    winners = proc.triage_batch(
        candidates,
        recent_headlines=["[general] Berita lama"],
        max_winners=3,
        min_importance=6,
    )
    assert [w.index for w in winners] == [0, 2]
    assert len(client.calls) == 1


def test_generate_digest_returns_headline_and_body() -> None:
    now = datetime(2026, 6, 9, 15, 0, tzinfo=timezone.utc).isoformat()
    records = [
        SentRecord("id1", "T1", "https://news.am/1", "News.am", "general", "", now, "sent", "Headline AM", "politics"),
        SentRecord("id2", "T2", "https://antaranews.com/2", "Antara News", "indonesia", "", now, "sent", "Headline ID", "economy"),
    ]
    client = ScriptedGeminiClient(
        [json.dumps({"headline": "Ringkasan Berita Hari Ini", "body": "🇦🇲 Sorotan Armenia\n- A\n\n🇮🇩 Sorotan Indonesia\n- B"})]
    )
    proc = Gemini_Processor(client)
    hl, body = proc.generate_digest(records)
    assert "Ringkasan" in hl
    assert "Armenia" in body and "Indonesia" in body


@given(
    utm=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=10),
    frag=st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=10),
    trailing_slash=st.booleans(),
)
@settings(max_examples=100)
def test_property_article_id_stability(utm: str, frag: str, trailing_slash: bool) -> None:
    base = "https://news.am/eng/news/12345"
    variant = f"HTTPS://NEWS.AM:443/eng/news/12345{'/' if trailing_slash else ''}?utm_source={utm}&fbclid=abc#{frag}"
    assert normalize_url(base) == normalize_url(variant)
    a1 = Article("T", "D", base, "g1", "", "News.am", "general")
    a2 = Article("T", "D", variant, "g2", "", "News.am", "crime")
    assert compute_article_id(a1) == compute_article_id(a2)


def test_storage_dedup_recovery_pruning_and_atomic_save(tmp_path: Path) -> None:
    store_path = tmp_path / "sent_articles.json"

    store_path.write_text("{corrupt json", encoding="utf-8")
    storage = Storage(str(store_path))
    storage.load()
    assert storage.count == 0
    assert storage.changed is False
    assert storage.save() is False

    now = datetime(2026, 6, 10, 12, 0, tzinfo=timezone.utc)
    old_ts = (now - timedelta(days=45)).isoformat()
    fresh_ts = (now - timedelta(hours=3)).isoformat()

    storage.record_sent(
        SentRecord("https://news.am/old", "Old story", "https://news.am/old", "News.am", "general", "", old_ts, "sent", "Old HL", "politics")
    )
    storage.record_sent(
        SentRecord("https://news.am/new", "Armenia signs energy deal with Georgia", "https://news.am/new", "News.am", "general", "", fresh_ts, "sent", "Armenia Teken Kesepakatan Energi", "economy")
    )

    assert storage.is_duplicate("https://news.am/new")
    assert storage.is_duplicate_for_send("https://news.am/new")
    assert storage.is_similar_title("Armenia signs new energy deal with Georgia", threshold=0.65)
    assert title_similarity("Armenia signs energy deal", "Bank Indonesia rate decision") < 0.2

    assert storage.save() is True
    assert storage.changed is False
    assert [p.name for p in tmp_path.iterdir()] == ["sent_articles.json"]

    reloaded = Storage(str(store_path))
    reloaded.load()
    assert reloaded.count == 2
    pruned = reloaded.prune(retention_days=30, now=now)
    assert pruned == 1
    assert reloaded.count == 1
    assert not reloaded.is_duplicate("https://news.am/old")
    assert reloaded.is_duplicate("https://news.am/new")
    assert len(reloaded.records_since(hours=24, now=now)) == 1
    assert len(reloaded.recent_headlines(limit=10)) == 1
