"""Local keyword/rule-based Prefilter (Req 3, 4, 5)."""

from __future__ import annotations

import re
import unicodedata

from src.models import Article, PipelineConfig

_WORD_RE = re.compile(r"\w+", re.UNICODE)
_WHITESPACE_RE = re.compile(r"\s+", re.UNICODE)

_MIN_STEM_LEN = 3

_SUFFIX_RULES: tuple[tuple[str, str], ...] = (
    ("ization", "ize"),
    ("isation", "ise"),
    ("ating", "ate"),
    ("ations", "ate"),
    ("ation", "ate"),
    ("ions", "ion"),
    ("ies", "y"),
    ("ied", "y"),
    ("ates", "ate"),
    ("ated", "ate"),
    ("ing", ""),
    ("ion", ""),
    ("es", ""),
    ("ed", ""),
    ("s", ""),
)


def normalize(text: str) -> str:
    """Lowercase, NFKC-normalize, and collapse whitespace."""
    if not text:
        return ""
    normalized = unicodedata.normalize("NFKC", text)
    normalized = normalized.lower()
    normalized = _WHITESPACE_RE.sub(" ", normalized)
    return normalized.strip()


def word_stem(token: str) -> str:
    """Strip a common inflectional suffix to map word families to a shared stem."""
    if not token:
        return ""
    token = unicodedata.normalize("NFKC", token).lower()
    if len(token) <= _MIN_STEM_LEN:
        return token

    for suffix, replacement in _SUFFIX_RULES:
        if token.endswith(suffix) and len(suffix) > 0:
            stem = token[: len(token) - len(suffix)]
            if len(stem) >= _MIN_STEM_LEN:
                return stem + replacement
    return token


def _stem_tokens(text: str) -> set[str]:
    return {word_stem(tok) for tok in _WORD_RE.findall(text)}


def matches_keyword(text: str, keyword: str) -> bool:
    """Return True if ``keyword`` matches ``text`` (case-insensitive)."""
    norm_text = normalize(text)
    norm_keyword = normalize(keyword)
    if not norm_keyword:
        return False

    if norm_keyword in norm_text:
        return True

    keyword_tokens = _WORD_RE.findall(norm_keyword)
    if not keyword_tokens:
        return False

    text_stems = _stem_tokens(norm_text)
    keyword_stems = {word_stem(tok) for tok in keyword_tokens}
    return keyword_stems.issubset(text_stems)


def passes_prefilter(article: Article, pipeline: PipelineConfig) -> bool:
    """Decide whether an article is eligible to proceed to Gemini."""
    haystack = normalize(article.title) + " " + normalize(article.description)

    for excluded in pipeline.excluded_topics:
        if matches_keyword(haystack, excluded):
            return False

    for keyword in pipeline.keywords:
        if matches_keyword(haystack, keyword):
            return True

    return False
