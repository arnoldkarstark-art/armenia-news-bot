"""Unit and property tests for config loading and structured redacting logger."""

from __future__ import annotations

import io
import logging
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from src.config import (
    ConfigError,
    Secrets,
    TelegramTarget,
    load_config,
    load_secrets,
    parse_telegram_targets,
    validate_required_env,
)
from src.logger import REDACTION_PLACEHOLDER, configure_logger


def test_real_config_yaml_loads_all_three_pipelines() -> None:
    cfg = load_config("config.yaml")
    names = [p.name for p in cfg.pipelines]
    assert names == ["general", "crime", "indonesia"]
    flags = {p.name: p.flag for p in cfg.pipelines}
    assert flags == {"general": "🇦🇲", "crime": "🇦🇲", "indonesia": "🇮🇩"}
    assert cfg.triage.enabled is True
    assert cfg.quiet_hours.enabled is True
    assert cfg.image.include_video is True
    assert len(cfg.telegram_targets) == 2
    assert cfg.telegram_targets[0].chat_id == "-1003753977960"
    assert cfg.telegram_targets[0].message_thread_id is None
    assert cfg.telegram_targets[1].chat_id == "-1003992801500"
    assert cfg.telegram_targets[1].message_thread_id == 2351


def test_parse_telegram_targets_supports_urls_usernames_and_topics() -> None:
    parsed = parse_telegram_targets(
        "https://t.me/ArmeniaUpdateID, https://t.me/OrangIndonesiadiArmenia/2351, @ArmeniaUpdateID"
    )
    assert parsed == [
        TelegramTarget(chat_id="@ArmeniaUpdateID", message_thread_id=None),
        TelegramTarget(chat_id="@OrangIndonesiadiArmenia", message_thread_id=2351),
    ]


def test_validate_required_env_reports_all_missing() -> None:
    with pytest.raises(ConfigError) as exc_info:
        validate_required_env({"TELEGRAM_BOT_TOKEN": "   "})
    msg = str(exc_info.value)
    assert "TELEGRAM_BOT_TOKEN" in msg
    assert "TELEGRAM_CHAT_ID" in msg
    assert "GEMINI_API_KEY" in msg


def test_missing_or_corrupt_config_raises_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_config(str(tmp_path / "does_not_exist.yaml"))

    bad = tmp_path / "bad.yaml"
    bad.write_text("pipelines: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(str(bad))


def test_disabled_pipeline_excluded_from_app_config(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        """
gemini_model: "gemini-2.5-flash"
http_timeout_seconds: 10
max_published_per_run: 5
post_delay_seconds: 0
dry_run: true
retention_days: 30
log_level: "INFO"
storage_path: "data/sent_articles.json"
footer:
  enabled: true
  text: "@ArmeniaUpdateID"
image:
  min_width: 200
  min_height: 200
  reject_patterns: ["1x1"]
  disable_link_preview: false
pipelines:
  general:
    enabled: true
    max_fetch: 5
    body_word_limit: 120
    feed_urls: ["https://news.am/eng/rss/"]
    keywords: ["armenia"]
    excluded_topics: []
  indonesia:
    enabled: false
    max_fetch: 5
    body_word_limit: 110
    feed_urls: ["https://www.antaranews.com/rss/terkini.xml"]
    keywords: ["indonesia"]
    excluded_topics: []
""",
        encoding="utf-8",
    )
    cfg = load_config(str(cfg_file))
    assert [p.name for p in cfg.pipelines] == ["general"]


def test_load_secrets_snapshots_by_value() -> None:
    env = {
        "TELEGRAM_BOT_TOKEN": "123:SECRET_TOKEN",
        "TELEGRAM_CHAT_ID": "@ArmeniaUpdateID",
        "GEMINI_API_KEY": "AIza-SECRET-KEY",
        "TELEGRAM_ADMIN_CHAT_ID": "999888777",
    }
    secrets = load_secrets(env)
    env.clear()
    assert secrets.telegram_bot_token == "123:SECRET_TOKEN"
    assert secrets.telegram_chat_id == "@ArmeniaUpdateID"
    assert secrets.gemini_api_key == "AIza-SECRET-KEY"
    assert secrets.telegram_admin_chat_id == "999888777"


@given(
    token=st.text(
        alphabet=st.characters(whitelist_categories=("Lu", "Ll", "Nd")),
        min_size=8,
        max_size=24,
    ),
    chat_id=st.text(
        alphabet=st.characters(whitelist_categories=("Lu", "Ll", "Nd")),
        min_size=6,
        max_size=18,
    ),
    api_key=st.text(
        alphabet=st.characters(whitelist_categories=("Lu", "Ll", "Nd")),
        min_size=8,
        max_size=24,
    ),
    extra=st.text(min_size=0, max_size=40),
)
@settings(max_examples=100)
def test_property_credentials_never_appear_in_logs(
    token: str, chat_id: str, api_key: str, extra: str
) -> None:
    secrets = Secrets(
        telegram_bot_token=token,
        telegram_chat_id=chat_id,
        gemini_api_key=api_key,
    )
    logger = configure_logger("DEBUG", secrets)
    buf = io.StringIO()
    logger.handlers[0].stream = buf  # type: ignore[attr-defined]

    logger.info("Sending to %s with token=%s key=%s %s", chat_id, token, api_key, extra)
    try:
        raise RuntimeError(f"boom token={token} key={api_key}")
    except RuntimeError:
        logger.exception("Failure for %s", chat_id)

    output = buf.getvalue()
    assert token not in output
    assert chat_id not in output
    assert api_key not in output
    assert REDACTION_PLACEHOLDER in output
