"""Gemini_Processor: batched triage, Indonesian journalistic rewriting, and daily digest.

Uses an injected :class:`GeminiClient` (backed in production by the modern
``google-genai`` SDK with native JSON responses) so every test runs
deterministically with scripted fakes.

Key features:
- ``triage_batch``: Evaluates up to ~30 prefiltered candidates in ONE Gemini
  call, removes semantic duplicates of recently published headlines, scores
  importance (1–10), and returns only the highest-impact winners.
- ``process_article``: Rewrites a single winning article into natural,
  mobile-friendly Indonesian JSON tailored to its pipeline (Armenia general,
  Armenia crime with allegation-safe wording, or major Indonesia news for
  Indonesians in Armenia). Retries exactly once on JSON/schema error.
- ``generate_digest``: Produces a daily evening roundup of Armenia & Indonesia
  highlights from the last 24 hours.
"""

from __future__ import annotations

import json
import re
from typing import Any, Sequence

from src.models import (
    Article,
    GeminiClient,
    GeminiResult,
    PipelineConfig,
    SentRecord,
    TriageSelection,
)

ALLOWED_DECISIONS: frozenset[str] = frozenset({"PUBLISH", "SKIP"})
ALLOWED_CATEGORIES: frozenset[str] = frozenset(
    {
        "breaking",
        "crime",
        "security",
        "government",
        "politics",
        "diplomacy",
        "economy",
        "international",
        "national",
        "disaster",
    }
)

_CODE_FENCE_RE = re.compile(
    r"^\s*```(?:json)?\s*(.*?)\s*```\s*$",
    re.DOTALL | re.IGNORECASE,
)


class GeminiError(Exception):
    """Raised when Gemini output fails validation even after the repair retry."""


class GeminiQuotaError(GeminiError):
    """Raised when Gemini returns a quota / rate-limit error (e.g. HTTP 429)."""


class GoogleGenAIClient:
    """Production :class:`GeminiClient` built on the official ``google-genai`` SDK."""

    def __init__(self, api_key: str, timeout: float = 30.0) -> None:
        self._api_key = api_key
        self._timeout = timeout
        self._client: Any = None

    def _ensure_client(self) -> Any:
        if self._client is None:
            from google import genai  # lazy import so tests don't require SDK

            self._client = genai.Client(api_key=self._api_key)
        return self._client

    def generate(self, model: str, prompt: str) -> str:
        from google.genai import types

        client = self._ensure_client()
        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.3,
            ),
        )
        text = getattr(response, "text", None)
        return text if isinstance(text, str) else ""


class Gemini_Processor:
    """Classifies, triages, translates, and rewrites articles via Gemini."""

    def __init__(self, client: GeminiClient, default_model: str = "gemini-2.5-flash") -> None:
        self._client = client
        self._default_model = default_model

    # ------------------------------------------------------------------
    # Step A: Batched importance triage + semantic dedup
    # ------------------------------------------------------------------

    def build_triage_prompt(
        self,
        candidates: Sequence[tuple[Article, PipelineConfig]],
        recent_headlines: Sequence[str],
        max_winners: int,
        min_importance: int,
    ) -> str:
        """Build a compact prompt to score and deduplicate all candidates in 1 call."""
        recent_block = (
            "\n".join(f"- {h}" for h in recent_headlines)
            if recent_headlines
            else "(none yet)"
        )

        items_lines: list[str] = []
        for idx, (article, pipeline) in enumerate(candidates):
            snippet = (article.description or "")[:240]
            items_lines.append(
                f"[{idx}] pipeline={pipeline.name} ({pipeline.region}) | "
                f"source={article.source} | title={article.title} | "
                f"snippet={snippet}"
            )
        items_block = "\n".join(items_lines)

        return (
            "You are the chief editor of @ArmeniaUpdateID, a Telegram news channel for "
            "Indonesians living in Armenia covering (1) Armenia & South Caucasus general news, "
            "(2) Armenia crime/public-safety news, and (3) major Indonesian national news.\n\n"
            "TASK: Review all candidate articles below in ONE pass and select ONLY the most "
            f"newsworthy, high-impact, NON-DUPLICATE stories (up to {max_winners} winners, "
            f"importance >= {min_importance} on a 1-10 scale).\n\n"
            "RULES:\n"
            "1. DEDUPLICATION: Skip any candidate covering the SAME event as any recently "
            "published headline below OR another higher-quality candidate in this batch "
            "(pick only the single best source per event).\n"
            "2. RELEVANCE:\n"
            "   - Armenia general: politics, government, economy, military, security, border, "
            "diplomacy, visas/flights, major South Caucasus developments. Skip sports, "
            "celebrity, archaeology, wildlife, fluff.\n"
            "   - Armenia crime: fraud, scam, gambling/casino raids, cybercrime, money "
            "laundering, corruption, police arrests, deportations, public safety.\n"
            "   - Indonesia: major national policy, president/cabinet/DPR, economy/rupiah/BI/BBM, "
            "major disasters/earthquakes, KPK/major legal cases, Kemlu/WNI/immigration/passport, "
            "major aviation/health/security updates. Skip gossip, celebrity, zodiac, recipes, "
            "football scores, clickbait.\n"
            "3. BALANCE (MANDATORY): Aim for a roughly 50/50 mix between Armenia and Indonesia "
            "stories! When good Indonesia candidates exist, select AT LEAST 2–3 major Indonesia "
            "stories alongside 2–3 Armenia stories (never let Armenia take all slots).\n\n"
            f"RECENTLY PUBLISHED HEADLINES (do NOT repeat these events):\n{recent_block}\n\n"
            f"CANDIDATES:\n{items_block}\n\n"
            "Return STRICT JSON ONLY with this exact schema:\n"
            "{\n"
            '  "selected": [\n'
            '    {"index": 0, "importance": 9, "category": "security", "reason": "short reason"}\n'
            "  ],\n"
            '  "skipped": [\n'
            '    {"index": 1, "reason": "duplicate or low impact"}\n'
            "  ]\n"
            "}\n"
            f"Allowed categories: {sorted(ALLOWED_CATEGORIES)}"
        )

    def triage_batch(
        self,
        candidates: Sequence[tuple[Article, PipelineConfig]],
        recent_headlines: Sequence[str],
        max_winners: int,
        min_importance: int = 6,
        model: str | None = None,
    ) -> list[TriageSelection]:
        """Rank and semantically deduplicate candidates in a single Gemini call."""
        if not candidates or max_winners <= 0:
            return []

        use_model = model or self._default_model
        prompt = self.build_triage_prompt(
            candidates, recent_headlines, max_winners, min_importance
        )

        raw = self._call_model(use_model, prompt)
        try:
            selections = self._validate_triage(raw, len(candidates))
        except GeminiError as first_err:
            repair_prompt = (
                f"{prompt}\n\n"
                f"PREVIOUS RESPONSE WAS INVALID ({first_err}). "
                "Reply ONLY with valid JSON matching the exact schema above, no markdown."
            )
            raw_retry = self._call_model(use_model, repair_prompt)
            selections = self._validate_triage(raw_retry, len(candidates))

        # Keep only items meeting min_importance, sorted highest importance first.
        eligible = [s for s in selections if s.importance >= min_importance]
        eligible.sort(key=lambda s: (-s.importance, s.index))

        # Respect per-pipeline max_publish caps and global max_winners cap.
        per_pipeline_counts: dict[str, int] = {}
        winners: list[TriageSelection] = []
        seen_indices: set[int] = set()

        for sel in eligible:
            if sel.index in seen_indices:
                continue
            _, pipeline = candidates[sel.index]
            if pipeline.max_publish is not None:
                if per_pipeline_counts.get(pipeline.name, 0) >= pipeline.max_publish:
                    continue
            winners.append(sel)
            seen_indices.add(sel.index)
            per_pipeline_counts[pipeline.name] = (
                per_pipeline_counts.get(pipeline.name, 0) + 1
            )
            if len(winners) >= max_winners:
                break

        return winners

    # ------------------------------------------------------------------
    # Step B: Single-article classification, translation & rewrite
    # ------------------------------------------------------------------

    def build_prompt(
        self,
        article: Article,
        pipeline: PipelineConfig,
        article_text: str = "",
    ) -> str:
        """Build the Indonesian editorial prompt tailored to ``pipeline``."""
        if pipeline.name == "crime":
            pipeline_guidance = (
                "PIPELINE: Armenia Crime & Public Safety.\n"
                "- Focus on fraud, scams, gambling/casino raids, cybercrime, money laundering, "
                "corruption, police investigations, arrests, prosecutions, deportations, public safety.\n"
                "- ALLEGATION SAFETY: Always use careful journalistic attribution such as "
                "'diduga', 'menurut kepolisian', 'dilaporkan', 'tersangka' unless a final "
                "court conviction is explicitly stated.\n"
                "- Keep body concise (~"
                f"{pipeline.body_word_limit} words max)."
            )
        elif pipeline.name == "indonesia":
            pipeline_guidance = (
                "PIPELINE: Major Indonesian National News (for Indonesian diaspora in Armenia).\n"
                "- ONLY PUBLISH genuinely important Indonesian national news: government policy, "
                "economy/rupiah/Bank Indonesia/BBM/taxes, major disasters/earthquakes, KPK/major "
                "corruption or legal rulings, Kemlu/WNI/immigration/passport/flight updates, "
                "national security/public health.\n"
                "- SKIP celebrity gossip, sports scores, recipes, zodiac, lifestyle fluff, or "
                "minor hyper-local clickbait.\n"
                "- Rewrite cleanly in sharp, neutral Indonesian news style (NOT clickbait). "
                f"Keep body concise (~{pipeline.body_word_limit} words max)."
            )
        else:
            pipeline_guidance = (
                "PIPELINE: Armenia & South Caucasus General News.\n"
                "- ONLY PUBLISH news relevant to Armenia, Yerevan, Armenian government, politics, "
                "economy, military, security, diplomacy, foreign relations, visas/flights, or "
                "regional South Caucasus developments affecting Armenia (Azerbaijan, Georgia, "
                "Russia, Turkey, Iran).\n"
                "- SKIP archaeology, fossils, ancient history, wildlife, entertainment, celebrities, "
                "sports, tourism ads, religion, festivals, lifestyle, or unrelated foreign accidents.\n"
                f"- Keep body concise (~{pipeline.body_word_limit} words max)."
            )

        body_context = (
            f"\nFull Article Excerpt:\n{article_text}\n"
            if article_text
            else ""
        )

        return (
            "You are a senior Indonesian news editor writing for Telegram channel @ArmeniaUpdateID.\n\n"
            f"{pipeline_guidance}\n\n"
            "EDITORIAL & STYLE RULES:\n"
            "- Write in crisp, high-end Indonesian news desk style (like Narasi / Bloomberg / Reuters) "
            "for Telegram channel @ArmeniaUpdateID (read by Indonesians living in Armenia).\n"
            "- Create a fresh, punchy Indonesian news headline (max 11 words, do NOT literally translate).\n"
            "- Write 2 tight, informative paragraphs separated by a blank line (keep total body concise, "
            f"max ~{pipeline.body_word_limit} words, so the entire Telegram card fits cleanly in one caption).\n"
            "- Preserve exact names, places, dates, numbers, currencies, and official titles.\n"
            "- RELEVANCE FOR WNI IN ARMENIA (REQUIRED): Write 1–2 concrete, practical sentences in "
            "Indonesian explaining WHY this news matters specifically for Indonesians living, working, "
            "or studying in Armenia (e.g., impact on safety/cost of living/visa/flights in Armenia, "
            "regional stability, rupiah/remittances to Indonesia, Kemlu/passport/travel rules, or "
            "major national policies affecting family/assets back home). Be specific — NEVER write "
            "generic filler like 'berita ini penting untuk diketahui'.\n"
            "- NO bullet points, NO numbered lists, NO section headers, NO hashtags (#).\n"
            "- NO AI filler phrases (never write 'Poin Utama', 'Dampak Ekonomi', 'Relevansi Geopolitik', "
            "'Secara keseluruhan', 'Dalam perkembangan terbaru').\n"
            "- NO personal opinions or speculation beyond the provided facts.\n\n"
            "SOURCE ARTICLE:\n"
            f"Pipeline: {pipeline.name} ({pipeline.region})\n"
            f"Source: {article.source}\n"
            f"URL: {article.link}\n"
            f"Title: {article.title}\n"
            f"Description: {article.description}\n"
            f"{body_context}\n"
            "Respond with STRICT JSON ONLY using this exact schema:\n"
            "{\n"
            '  "decision": "PUBLISH" or "SKIP",\n'
            '  "category": one of ' + json.dumps(sorted(ALLOWED_CATEGORIES)) + ",\n"
            '  "headline": "Fresh Indonesian headline (empty string if SKIP)",\n'
            '  "body": "2 tight Indonesian paragraphs (empty string if SKIP)",\n'
            '  "relevance": "1-2 concrete sentences why this matters for Indonesians in Armenia (empty string if SKIP)",\n'
            '  "reason": "Short internal explanation (never published)",\n'
            '  "importance": integer 1 to 10\n'
            "}"
        )

    def process_article(
        self,
        article: Article,
        pipeline: PipelineConfig,
        article_text: str = "",
        model: str | None = None,
    ) -> GeminiResult:
        """Call Gemini for a single article and validate JSON, retrying once on error."""
        use_model = model or self._default_model
        prompt = self.build_prompt(article, pipeline, article_text=article_text)

        raw = self._call_model(use_model, prompt)
        try:
            return self._validate_article_result(raw)
        except GeminiError as first_err:
            # Repair retry happens exactly once (even when model tried to SKIP).
            repair_prompt = (
                f"{prompt}\n\n"
                f"YOUR PREVIOUS OUTPUT FAILED VALIDATION: {first_err}\n"
                "Return ONLY a single valid JSON object with keys: "
                "decision (PUBLISH or SKIP), category, headline, body, reason, importance. "
                "Do not wrap in markdown or add commentary."
            )
            raw_retry = self._call_model(use_model, repair_prompt)
            return self._validate_article_result(raw_retry)

    # ------------------------------------------------------------------
    # Step C: Daily Digest generator
    # ------------------------------------------------------------------

    def generate_digest(
        self,
        records: Sequence[SentRecord],
        model: str | None = None,
    ) -> tuple[str, str]:
        """Generate ``(headline, body)`` for a daily evening Telegram roundup."""
        if not records:
            raise GeminiError("Cannot generate a digest with zero records.")

        armenia_items = [r for r in records if r.pipeline != "indonesia"]
        indonesia_items = [r for r in records if r.pipeline == "indonesia"]

        def _fmt(items: Sequence[SentRecord]) -> str:
            if not items:
                return "(tidak ada berita baru)"
            return "\n".join(
                f"- [{r.category or r.pipeline}] {r.headline or r.title} ({r.source})"
                for r in items[:10]
            )

        prompt = (
            "You are the editor of Telegram channel @ArmeniaUpdateID.\n"
            "Write a concise, engaging Indonesian Daily Digest ('Ringkasan Berita Hari Ini') "
            "for Indonesians living in Armenia summarizing today's top stories.\n\n"
            f"ARMENIA STORIES:\n{_fmt(armenia_items)}\n\n"
            f"INDONESIA STORIES:\n{_fmt(indonesia_items)}\n\n"
            "RULES:\n"
            "- Natural Indonesian, crisp, easy to scan on mobile (max 220 words total).\n"
            "- Group cleanly into two short sections when both exist: "
            "'🇦🇲 Sorotan Armenia' and '🇮🇩 Sorotan Indonesia', with concise 1-sentence points.\n"
            "- Do NOT invent facts not listed above. NO hashtags.\n\n"
            "Return STRICT JSON ONLY:\n"
            '{"headline": "Ringkasan Berita Armenia & Indonesia Hari Ini", "body": "..."}'
        )

        use_model = model or self._default_model
        raw = self._call_model(use_model, prompt)
        try:
            return self._validate_digest(raw)
        except GeminiError as first_err:
            repair_prompt = (
                f"{prompt}\n\n"
                f"INVALID PREVIOUS OUTPUT ({first_err}). "
                'Reply ONLY with valid JSON: {"headline": "...", "body": "..."}'
            )
            raw_retry = self._call_model(use_model, repair_prompt)
            return self._validate_digest(raw_retry)

    # ------------------------------------------------------------------
    # Internal call + validation helpers
    # ------------------------------------------------------------------

    def _call_model(self, model: str, prompt: str) -> str:
        try:
            raw = self._client.generate(model, prompt)
        except GeminiQuotaError:
            raise
        except Exception as exc:
            if _is_quota_error(exc):
                raise GeminiQuotaError(f"Gemini quota/rate-limit error: {exc}") from exc
            raise GeminiError(f"Gemini client call failed: {exc}") from exc

        if not isinstance(raw, str):
            raise GeminiError(f"Gemini returned non-string payload: {type(raw).__name__}")
        return raw

    def _validate_article_result(self, raw: str) -> GeminiResult:
        data = _parse_json_object(raw)

        for key in ("decision", "category", "headline", "body", "reason"):
            if key not in data:
                raise GeminiError(f"Missing required field {key!r} in Gemini JSON.")

        decision = str(data["decision"]).strip().upper()
        if decision not in ALLOWED_DECISIONS:
            raise GeminiError(
                f"Invalid decision {decision!r}; expected one of {sorted(ALLOWED_DECISIONS)}."
            )

        category = str(data["category"]).strip().lower()
        if category not in ALLOWED_CATEGORIES:
            raise GeminiError(
                f"Invalid category {category!r}; expected one of {sorted(ALLOWED_CATEGORIES)}."
            )

        headline = data["headline"]
        body = data["body"]
        reason = data["reason"]
        if not isinstance(headline, str) or not isinstance(body, str) or not isinstance(reason, str):
            raise GeminiError("Fields 'headline', 'body', and 'reason' must be strings.")

        importance = _coerce_importance(data.get("importance", 7))
        raw_rel = data.get("relevance", "")
        relevance = raw_rel.strip() if isinstance(raw_rel, str) else ""

        return GeminiResult(
            decision=decision,
            category=category,
            headline=headline.strip(),
            body=body.strip(),
            reason=reason.strip(),
            importance=importance,
            relevance=relevance,
        )

    def _validate_triage(self, raw: str, num_candidates: int) -> list[TriageSelection]:
        data = _parse_json_object(raw)
        raw_selected = data.get("selected")
        if not isinstance(raw_selected, list):
            raise GeminiError("Triage JSON must contain a 'selected' list.")

        selections: list[TriageSelection] = []
        for item in raw_selected:
            if not isinstance(item, dict):
                raise GeminiError("Each triage selection must be a JSON object.")
            idx = item.get("index")
            if isinstance(idx, bool) or not isinstance(idx, int):
                raise GeminiError(f"Invalid triage index: {idx!r}")
            if not (0 <= idx < num_candidates):
                continue  # Ignore out-of-range index defensively.

            importance = _coerce_importance(item.get("importance", 5))
            category = str(item.get("category", "international")).strip().lower()
            if category not in ALLOWED_CATEGORIES:
                category = "international"
            reason = str(item.get("reason", "")).strip()
            selections.append(
                TriageSelection(
                    index=idx,
                    importance=importance,
                    category=category,
                    reason=reason,
                )
            )
        return selections

    def _validate_digest(self, raw: str) -> tuple[str, str]:
        data = _parse_json_object(raw)
        headline = data.get("headline")
        body = data.get("body")
        if not isinstance(headline, str) or not headline.strip():
            raise GeminiError("Digest JSON must include a non-empty string 'headline'.")
        if not isinstance(body, str) or not body.strip():
            raise GeminiError("Digest JSON must include a non-empty string 'body'.")
        return headline.strip(), body.strip()


def _parse_json_object(raw: str) -> dict[str, Any]:
    cleaned = raw.strip()
    fence_match = _CODE_FENCE_RE.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise GeminiError(f"Malformed JSON from Gemini: {exc}") from exc

    if not isinstance(parsed, dict):
        raise GeminiError(
            f"Expected JSON object from Gemini, got {type(parsed).__name__}."
        )
    return parsed


def _coerce_importance(value: Any) -> int:
    if isinstance(value, bool):
        return 7
    try:
        num = int(value)
    except (TypeError, ValueError):
        return 7
    return max(1, min(10, num))


def _is_quota_error(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if status == 429:
        return True
    msg = f"{type(exc).__name__}: {exc}".lower()
    return any(
        token in msg
        for token in (
            "resource_exhausted",
            "resourceexhausted",
            "429",
            "quota",
            "rate limit",
            "rate_limit",
            "too many requests",
        )
    )
