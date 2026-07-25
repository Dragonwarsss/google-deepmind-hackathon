"""Structured logging restricted to an allowlist of non-sensitive fields.

Document bodies, snippets, embeddings, bearer tokens, and full user queries must
never reach a log record. The allowlist here is the enforcement point: any field
an event tries to add that is not listed is dropped, not redacted in place, so a
new caller cannot leak by accident.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Final

LOGGER_NAME: Final = "local_knowledge"

SAFE_FIELDS: Final = frozenset(
    {
        "attempt_count",
        "block_count",
        "byte_size",
        "candidates",
        "chunk_count",
        "chunk_id",
        "duration_ms",
        "error_code",
        "event",
        "extension",
        "health",
        "job_id",
        "job_kind",
        "job_state",
        "limit",
        "page_count",
        "queued_jobs",
        "reason",
        "result_count",
        "root_id",
        "slide_count",
        "source_count",
        "source_id",
        "status",
        "token_count",
        "transport",
        "version",
    }
)


class SafeFieldFilter(logging.Filter):
    """Drop any structured field that is not explicitly allowlisted."""

    def filter(self, record: logging.LogRecord) -> bool:
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            record.fields = {
                key: value for key, value in fields.items() if key in SAFE_FIELDS
            }
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        fields = getattr(record, "fields", {})
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if isinstance(fields, dict) and fields:
            payload["fields"] = fields
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"{LOGGER_NAME}.{name}")


def log_event(
    logger: logging.Logger,
    level: int,
    event: str,
    **fields: object,
) -> None:
    """Emit one structured event. Unsafe fields are dropped by the filter."""
    logger.log(level, event, extra={"fields": {"event": event, **fields}})


def configure_logging(log_dir: Path | None, level: int = logging.INFO) -> None:
    """Attach one JSON handler with the safe-field filter to the root logger."""
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False
    for existing in tuple(logger.handlers):
        logger.removeHandler(existing)
        existing.close()

    handler: logging.Handler
    if log_dir is None:
        handler = logging.StreamHandler()
    else:
        log_dir.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(log_dir / "local-knowledge.log", encoding="utf-8")
    handler.setFormatter(JsonFormatter())
    handler.addFilter(SafeFieldFilter())
    logger.addHandler(handler)
