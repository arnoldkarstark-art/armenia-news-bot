"""Structured logging with credential redaction for the Armenia News Bot.

This module configures a structured logger (timestamp, level, logger name,
message) at a configured level (Req 13.2, 13.4) and installs a ``logging.Filter``
that redacts the Telegram bot token, Telegram chat ID, and Gemini API key from
every emitted record (Req 16.3, 16.4).

It also provides :class:`CriticalLogFailure` and :func:`log_or_die` so that if
the logger itself fails to record a failure, the Bot stops rather than
continuing unlogged (Req 13.5).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.config import Secrets


REDACTION_PLACEHOLDER = "***REDACTED***"

LOG_FORMAT = "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%dT%H:%M:%S%z"

LOGGER_NAME = "armenia_news_bot"


class CriticalLogFailure(Exception):
    """Raised when the Logger itself fails to record a message."""


class RedactionFilter(logging.Filter):
    """A logging filter that strips credential values from every record."""

    def __init__(self, secret_values: list[str]) -> None:
        super().__init__()
        self._secret_values = sorted(
            {value for value in secret_values if value},
            key=len,
            reverse=True,
        )

    def redact(self, text: str) -> str:
        """Replace every occurrence of any known secret value in ``text``."""
        for secret in self._secret_values:
            if secret in text:
                text = text.replace(secret, REDACTION_PLACEHOLDER)
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            formatted = record.getMessage()
        except Exception:
            formatted = str(record.msg)

        record.msg = self.redact(formatted)
        record.args = None

        if record.exc_info:
            if not record.exc_text:
                record.exc_text = logging.Formatter().formatException(
                    record.exc_info
                )
            record.exc_text = self.redact(record.exc_text)
        if record.stack_info:
            record.stack_info = self.redact(record.stack_info)

        return True


def configure_logger(level: str, secrets: "Secrets") -> logging.Logger:
    """Configure and return the structured application logger."""
    logger = logging.getLogger(LOGGER_NAME)

    numeric_level = logging.getLevelName(str(level).upper())
    if not isinstance(numeric_level, int):
        numeric_level = logging.INFO
    logger.setLevel(numeric_level)

    redaction_filter = RedactionFilter(
        [
            secrets.telegram_bot_token,
            secrets.telegram_chat_id,
            secrets.gemini_api_key,
            getattr(secrets, "telegram_admin_chat_id", ""),
        ]
    )

    logger.handlers.clear()
    logger.filters.clear()

    handler = logging.StreamHandler()
    handler.setLevel(numeric_level)
    handler.setFormatter(logging.Formatter(fmt=LOG_FORMAT, datefmt=DATE_FORMAT))
    handler.addFilter(redaction_filter)
    logger.addFilter(redaction_filter)
    logger.addHandler(handler)

    logger.propagate = False

    return logger


def log_or_die(logger: logging.Logger, level: int, msg: str, *args: object) -> None:
    """Log a message, raising :class:`CriticalLogFailure` if logging fails."""
    try:
        logger.log(level, msg, *args)
    except Exception as exc:  # noqa: BLE001
        raise CriticalLogFailure(
            "Logger failed to record a message; stopping to avoid "
            "continuing without recording the failure."
        ) from exc
