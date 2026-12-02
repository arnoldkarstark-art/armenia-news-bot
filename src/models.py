"""Config_Loader for the Armenia & Indonesia News Bot.

Responsibilities:
- Parse ``config.yaml`` with PyYAML and build typed, immutable config
  dataclasses, failing fast with actionable errors.
- Read and validate the ``Required_Env_Vars`` exactly once at startup,
  naming every missing/empty variable.
- Snapshot secrets by value so the Bot never re-reads the environment
  after startup. Secrets are never hard-coded.
- Build ``PipelineConfig`` objects only for pipelines with ``enabled: true``
  so disabled pipelines are skipped structurally.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
import re
from typing import Any, Mapping
from urllib.parse import urlsplit

import yaml

from src.models import PipelineConfig


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class ConfigError(Exception):
    """Raised for any configuration or environment validation failure."""


# ---------------------------------------------------------------------------
# Typed config dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Secrets:
    """Immutable snapshot of the Required_Env_Vars + optional admin chat ID."""

    telegram_bot_token: str
    telegram_chat_id: str
    gemini_api_key: str
    telegram_admin_chat_id: str = ""


@dataclass(frozen=True)
class ImageConfig:
    """Media extraction/validation settings."""

    min_width: int
    min_height: int
    reject_patterns: list[str]
    disable_link_preview: bool
    include_video: bool = True
    poster_fallback: bool = True
    poster_mode: str = "always"   # "always" | "fallback" | "off"
    max_article_chars: int = 1800
    inline_buttons: bool = True


@dataclass(frozen=True)
class FooterConfig:
    """Optional channel attribution footer."""

    enabled: bool
    text: str


@dataclass(frozen=True)
class TriageConfig:
    """Batched Gemini importance triage and cross-outlet dedup settings."""

    enabled: bool = True
    min_importance: int = 6
    recent_headlines_context: int = 20
    max_candidates: int = 30
    title_similarity_threshold: float = 0.65


@dataclass(frozen=True)
class QuietHoursConfig:
    """Quiet hours during which non-breaking posts are sent silently."""

    enabled: bool = False
    timezone_offset_hours: int = 7
    start_hour: int = 23
    end_hour: int = 6


@dataclass(frozen=True)
class TelegramTarget:
    """A single Telegram destination (channel, group, or forum topic)."""

    chat_id: str
    message_thread_id: int | None = None
    label: str = ""


@dataclass(frozen=True)
class AppConfig:
    """Fully validated application configuration loaded from config.yaml."""

    pipelines: list[PipelineConfig]
    gemini_model: str
    post_delay_seconds: float
    dry_run: bool
    retention_days: int
    log_level: str
    image: ImageConfig
    footer: FooterConfig
    http_timeout_seconds: float
    storage_path: str
    max_published_per_run: int
    triage: TriageConfig = TriageConfig()
    quiet_hours: QuietHoursConfig = QuietHoursConfig()
    telegram_targets: list[TelegramTarget] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Required environment variables
# ---------------------------------------------------------------------------

REQUIRED_ENV_VARS: tuple[str, ...] = (
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
    "GEMINI_API_KEY",
)


# ---------------------------------------------------------------------------
# Config loading
# ---------------------------------------------------------------------------


def load_config(config_path: str = "config.yaml") -> AppConfig:
    """Load and validate configuration from ``config.yaml``.

    Raises ``ConfigError`` identifying the problem if the file is missing or
    cannot be parsed. Only pipelines with ``enabled: true`` are materialized
    into ``AppConfig.pipelines``.
    """
    try:
        with open(config_path, "r", encoding="utf-8") as handle:
            raw_text = handle.read()
    except FileNotFoundError as exc:
        raise ConfigError(
            f"Configuration file not found: {config_path!r}"
        ) from exc
    except OSError as exc:
        raise ConfigError(
            f"Could not read configuration file {config_path!r}: {exc}"
        ) from exc

    try:
        data = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ConfigError(
            f"Could not parse configuration file {config_path!r}: {exc}"
        ) from exc

    if data is None:
        raise ConfigError(
            f"Configuration file {config_path!r} is empty."
        )
    if not isinstance(data, dict):
        raise ConfigError(
            f"Configuration file {config_path!r} must contain a mapping at the "
            f"top level, got {type(data).__name__}."
        )

    pipelines = _build_pipelines(data.get("pipelines"), config_path)
    image = _build_image_config(data.get("image"), config_path)
    footer = _build_footer_config(data.get("footer"), config_path)
    triage = _build_triage_config(data.get("triage"), config_path)
    quiet_hours = _build_quiet_hours_config(data.get("quiet_hours"), config_path)
    telegram_targets = _build_telegram_targets(data.get("telegram_targets"), config_path)

    try:
        return AppConfig(
            pipelines=pipelines,
            gemini_model=_require_str(data, "gemini_model", config_path),
            post_delay_seconds=_require_float(data, "post_delay_seconds", config_path),
            dry_run=_require_bool(data, "dry_run", config_path),
            retention_days=_require_int(data, "retention_days", config_path),
            log_level=_require_str(data, "log_level", config_path),
            image=image,
            footer=footer,
            http_timeout_seconds=_require_float(data, "http_timeout_seconds", config_path),
            storage_path=_require_str(data, "storage_path", config_path),
            max_published_per_run=_require_int(data, "max_published_per_run", config_path),
            triage=triage,
            quiet_hours=quiet_hours,
            telegram_targets=telegram_targets,
        )
    except ConfigError:
        raise
    except Exception as exc:  # pragma: no cover - defensive
        raise ConfigError(
            f"Invalid configuration in {config_path!r}: {exc}"
        ) from exc


def _build_pipelines(raw_pipelines: Any, config_path: str) -> list[PipelineConfig]:
    """Build PipelineConfig objects for enabled pipelines only."""
    if raw_pipelines is None:
        raise ConfigError(
            f"Configuration file {config_path!r} is missing the required "
            f"'pipelines' section."
        )
    if not isinstance(raw_pipelines, dict):
        raise ConfigError(
            f"'pipelines' in {config_path!r} must be a mapping of pipeline "
            f"name to settings, got {type(raw_pipelines).__name__}."
        )

    pipelines: list[PipelineConfig] = []
    for name, raw in raw_pipelines.items():
        if not isinstance(raw, dict):
            raise ConfigError(
                f"Pipeline {name!r} in {config_path!r} must be a mapping, got "
                f"{type(raw).__name__}."
            )

        enabled = bool(raw.get("enabled", False))
        if not enabled:
            continue

        raw_max_publish = raw.get("max_publish")
        max_publish = (
            _coerce_int(raw_max_publish, f"pipelines.{name}.max_publish", config_path)
            if raw_max_publish is not None
            else None
        )

        default_flag = "🇮🇩" if str(name).lower() == "indonesia" else "🇦🇲"
        default_region = "Indonesia" if str(name).lower() == "indonesia" else "Armenia"
        default_lang = "id" if str(name).lower() == "indonesia" else "en"

        try:
            pipelines.append(
                PipelineConfig(
                    name=str(name),
                    enabled=True,
                    feed_urls=_as_str_list(raw.get("feed_urls", []), f"pipelines.{name}.feed_urls", config_path),
                    keywords=_as_str_list(raw.get("keywords", []), f"pipelines.{name}.keywords", config_path),
                    excluded_topics=_as_str_list(raw.get("excluded_topics", []), f"pipelines.{name}.excluded_topics", config_path),
                    max_fetch=_coerce_int(raw.get("max_fetch"), f"pipelines.{name}.max_fetch", config_path),
                    body_word_limit=_coerce_int(raw.get("body_word_limit"), f"pipelines.{name}.body_word_limit", config_path),
                    flag=str(raw.get("flag", default_flag)),
                    region=str(raw.get("region", default_region)),
                    source_language=str(raw.get("source_language", default_lang)),
                    max_publish=max_publish,
                )
            )
        except ConfigError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            raise ConfigError(
                f"Invalid configuration for pipeline {name!r} in {config_path!r}: {exc}"
            ) from exc

    return pipelines


def _build_image_config(raw_image: Any, config_path: str) -> ImageConfig:
    """Build the ImageConfig section."""
    if raw_image is None:
        raise ConfigError(
            f"Configuration file {config_path!r} is missing the required "
            f"'image' section."
        )
    if not isinstance(raw_image, dict):
        raise ConfigError(
            f"'image' in {config_path!r} must be a mapping, got "
            f"{type(raw_image).__name__}."
        )

    return ImageConfig(
        min_width=_coerce_int(raw_image.get("min_width"), "image.min_width", config_path),
        min_height=_coerce_int(raw_image.get("min_height"), "image.min_height", config_path),
        reject_patterns=_as_str_list(raw_image.get("reject_patterns", []), "image.reject_patterns", config_path),
        disable_link_preview=bool(raw_image.get("disable_link_preview", True)),
        include_video=bool(raw_image.get("include_video", True)),
        poster_fallback=bool(raw_image.get("poster_fallback", True)),
        poster_mode=str(raw_image.get("poster_mode", "always")).strip().lower(),
        max_article_chars=_coerce_int(
            raw_image.get("max_article_chars", 1800),
            "image.max_article_chars",
            config_path,
        ),
        inline_buttons=bool(raw_image.get("inline_buttons", True)),
    )


def _build_footer_config(raw_footer: Any, config_path: str) -> FooterConfig:
    """Build the FooterConfig section."""
    if raw_footer is None:
        raise ConfigError(
            f"Configuration file {config_path!r} is missing the required "
            f"'footer' section."
        )
    if not isinstance(raw_footer, dict):
        raise ConfigError(
            f"'footer' in {config_path!r} must be a mapping, got "
            f"{type(raw_footer).__name__}."
        )

    return FooterConfig(
        enabled=bool(raw_footer.get("enabled", False)),
        text=str(raw_footer.get("text", "")),
    )


def _build_triage_config(raw_triage: Any, config_path: str) -> TriageConfig:
    """Build optional TriageConfig with sensible defaults when omitted."""
    if raw_triage is None:
        return TriageConfig()
    if not isinstance(raw_triage, dict):
        raise ConfigError(
            f"'triage' in {config_path!r} must be a mapping, got "
            f"{type(raw_triage).__name__}."
        )
    return TriageConfig(
        enabled=bool(raw_triage.get("enabled", True)),
        min_importance=_coerce_int(
            raw_triage.get("min_importance", 6),
            "triage.min_importance",
            config_path,
        ),
        recent_headlines_context=_coerce_int(
            raw_triage.get("recent_headlines_context", 20),
            "triage.recent_headlines_context",
            config_path,
        ),
        max_candidates=_coerce_int(
            raw_triage.get("max_candidates", 30),
            "triage.max_candidates",
            config_path,
        ),
        title_similarity_threshold=_coerce_float(
            raw_triage.get("title_similarity_threshold", 0.65),
            "triage.title_similarity_threshold",
            config_path,
        ),
    )


def _build_quiet_hours_config(raw_qh: Any, config_path: str) -> QuietHoursConfig:
    """Build optional QuietHoursConfig with defaults when omitted."""
    if raw_qh is None:
        return QuietHoursConfig()
    if not isinstance(raw_qh, dict):
        raise ConfigError(
            f"'quiet_hours' in {config_path!r} must be a mapping, got "
            f"{type(raw_qh).__name__}."
        )
    return QuietHoursConfig(
        enabled=bool(raw_qh.get("enabled", False)),
        timezone_offset_hours=_coerce_int(
            raw_qh.get("timezone_offset_hours", 7),
            "quiet_hours.timezone_offset_hours",
            config_path,
        ),
        start_hour=_coerce_int(
            raw_qh.get("start_hour", 23),
            "quiet_hours.start_hour",
            config_path,
        ),
        end_hour=_coerce_int(
            raw_qh.get("end_hour", 6),
            "quiet_hours.end_hour",
            config_path,
        ),
    )


def _build_telegram_targets(
    raw_targets: Any, config_path: str
) -> list[TelegramTarget]:
    """Build optional list of TelegramTarget destinations from config.yaml."""
    if raw_targets is None:
        return []
    if not isinstance(raw_targets, list):
        raise ConfigError(
            f"'telegram_targets' in {config_path!r} must be a list, got "
            f"{type(raw_targets).__name__}."
        )
    targets: list[TelegramTarget] = []
    for idx, item in enumerate(raw_targets):
        if isinstance(item, str):
            targets.extend(parse_telegram_targets(item))
            continue
        if not isinstance(item, dict):
            raise ConfigError(
                f"'telegram_targets[{idx}]' in {config_path!r} must be a mapping or string."
            )
        raw_chat = item.get("chat_id")
        if raw_chat is None or not str(raw_chat).strip():
            raise ConfigError(
                f"'telegram_targets[{idx}].chat_id' in {config_path!r} is required."
            )
        parsed = parse_telegram_targets(str(raw_chat))
        base = parsed[0] if parsed else TelegramTarget(chat_id=str(raw_chat).strip())
        raw_thread = item.get("message_thread_id")
        thread_id = (
            _coerce_int(raw_thread, f"telegram_targets[{idx}].message_thread_id", config_path)
            if raw_thread is not None
            else base.message_thread_id
        )
        label = str(item.get("label", "")).strip()
        targets.append(
            TelegramTarget(
                chat_id=base.chat_id,
                message_thread_id=thread_id,
                label=label,
            )
        )
    return deduplicate_targets(targets)


_THREAD_SPLIT_RE = re.compile(r"^(.+?)[/:](\d+)$")


def parse_telegram_targets(raw: str) -> list[TelegramTarget]:
    """Parse one or more comma-separated Telegram targets.

    Accepted formats:
    - ``@ArmeniaUpdateID``
    - ``@OrangIndonesiadiArmenia/2351`` or ``@OrangIndonesiadiArmenia:2351``
    - ``https://t.me/ArmeniaUpdateID``
    - ``https://t.me/OrangIndonesiadiArmenia/2351``
    - ``-1001234567890`` or ``-1001234567890/2351``
    """
    if not raw or not isinstance(raw, str):
        return []
    targets: list[TelegramTarget] = []
    for token in raw.split(","):
        item = token.strip()
        if not item:
            continue

        # Handle https://t.me/<username>[/<thread_id>] links directly.
        if item.lower().startswith(("http://", "https://")) or item.lower().startswith("t.me/"):
            url_str = item if "://" in item else "https://" + item
            parts = urlsplit(url_str)
            segments = [s for s in parts.path.split("/") if s]
            if segments:
                # Private supergroup links: t.me/c/<internal_id>/<thread_id>
                if segments[0] == "c" and len(segments) >= 2 and segments[1].isdigit():
                    chat_id = f"-100{segments[1]}"
                    thread_id = int(segments[2]) if len(segments) >= 3 and segments[2].isdigit() else None
                else:
                    username = segments[0].lstrip("@")
                    chat_id = f"@{username}"
                    thread_id = int(segments[1]) if len(segments) >= 2 and segments[1].isdigit() else None
                targets.append(TelegramTarget(chat_id=chat_id, message_thread_id=thread_id))
                continue

        match = _THREAD_SPLIT_RE.match(item)
        if match:
            chat_id = match.group(1).strip()
            thread_id = int(match.group(2))
            targets.append(TelegramTarget(chat_id=chat_id, message_thread_id=thread_id))
        else:
            targets.append(TelegramTarget(chat_id=item))

    return deduplicate_targets(targets)


def deduplicate_targets(targets: list[TelegramTarget]) -> list[TelegramTarget]:
    """Deduplicate targets by ``(chat_id.lower(), message_thread_id)`` preserving order."""
    seen: set[tuple[str, int | None]] = set()
    unique: list[TelegramTarget] = []
    for t in targets:
        key = (t.chat_id.lower(), t.message_thread_id)
        if key not in seen:
            seen.add(key)
            unique.append(t)
    return unique


# ---------------------------------------------------------------------------
# Environment / secrets handling
# ---------------------------------------------------------------------------


def validate_required_env(env: Mapping[str, str]) -> None:
    """Validate that all Required_Env_Vars are present and non-empty.

    Collects EVERY missing or empty variable (not just the first) and raises a
    single ``ConfigError`` that names each one.
    """
    missing: list[str] = []
    for name in REQUIRED_ENV_VARS:
        value = env.get(name)
        if value is None or value.strip() == "":
            missing.append(name)

    if missing:
        raise ConfigError(
            "Missing or empty required environment variable(s): "
            + ", ".join(missing)
        )


def load_secrets(env: Mapping[str, str] = os.environ) -> Secrets:
    """Read the Required_Env_Vars (+ optional admin chat ID) by value."""
    return Secrets(
        telegram_bot_token=str(env.get("TELEGRAM_BOT_TOKEN", "")).strip(),
        telegram_chat_id=str(env.get("TELEGRAM_CHAT_ID", "")).strip(),
        gemini_api_key=str(env.get("GEMINI_API_KEY", "")).strip(),
        telegram_admin_chat_id=str(env.get("TELEGRAM_ADMIN_CHAT_ID", "")).strip(),
    )


# ---------------------------------------------------------------------------
# Coercion helpers
# ---------------------------------------------------------------------------


def _require_str(data: Mapping[str, Any], key: str, config_path: str) -> str:
    if key not in data or data[key] is None:
        raise ConfigError(
            f"Configuration file {config_path!r} is missing required key {key!r}."
        )
    return str(data[key])


def _require_bool(data: Mapping[str, Any], key: str, config_path: str) -> bool:
    if key not in data or data[key] is None:
        raise ConfigError(
            f"Configuration file {config_path!r} is missing required key {key!r}."
        )
    return bool(data[key])


def _require_int(data: Mapping[str, Any], key: str, config_path: str) -> int:
    if key not in data or data[key] is None:
        raise ConfigError(
            f"Configuration file {config_path!r} is missing required key {key!r}."
        )
    return _coerce_int(data[key], key, config_path)


def _require_float(data: Mapping[str, Any], key: str, config_path: str) -> float:
    if key not in data or data[key] is None:
        raise ConfigError(
            f"Configuration file {config_path!r} is missing required key {key!r}."
        )
    return _coerce_float(data[key], key, config_path)


def _coerce_int(value: Any, key: str, config_path: str) -> int:
    if value is None:
        raise ConfigError(
            f"Configuration key {key!r} in {config_path!r} is required."
        )
    if isinstance(value, bool):
        raise ConfigError(
            f"Configuration key {key!r} in {config_path!r} must be an integer, "
            f"got a boolean."
        )
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(
            f"Configuration key {key!r} in {config_path!r} must be an integer, "
            f"got {value!r}."
        ) from exc


def _coerce_float(value: Any, key: str, config_path: str) -> float:
    if value is None:
        raise ConfigError(
            f"Configuration key {key!r} in {config_path!r} is required."
        )
    if isinstance(value, bool):
        raise ConfigError(
            f"Configuration key {key!r} in {config_path!r} must be a number, "
            f"got a boolean."
        )
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(
            f"Configuration key {key!r} in {config_path!r} must be a number, "
            f"got {value!r}."
        ) from exc


def _as_str_list(value: Any, key: str, config_path: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ConfigError(
            f"Configuration key {key!r} in {config_path!r} must be a list, got "
            f"{type(value).__name__}."
        )
    return [str(item) for item in value]
