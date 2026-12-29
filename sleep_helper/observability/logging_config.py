"""Structured JSON logging with automatic PII redaction and OpenTelemetry correlation."""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timezone
from typing import Any

from .pii_redactor import redact_payload, redact_text
from .tracing import get_current_trace_context


class StructuredJsonFormatter(logging.Formatter):
    """Emit Cloud-Logging-compatible single-line JSON log records."""

    def format(self, record: logging.LogRecord) -> str:
        raw_message = record.getMessage()
        clean_message, _ = redact_text(raw_message)
        trace_ctx = get_current_trace_context()

        log_entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "severity": record.levelname,
            "logger": record.name,
            "message": clean_message,
            "event": getattr(record, "event", "log"),
            "trace_id": getattr(record, "trace_id", None) or trace_ctx["trace_id"],
            "span_id": getattr(record, "span_id", None) or trace_ctx["span_id"],
        }

        extra_fields = getattr(record, "structured_fields", None)
        if isinstance(extra_fields, dict):
            log_entry["payload"] = redact_payload(extra_fields)

        if record.exc_info:
            log_entry["exception"] = self.formatException(record.exc_info)

        return json.dumps(log_entry, ensure_ascii=False, default=str)


def configure_structured_logging(level: str | None = None) -> logging.Logger:
    """Configure the ``sleep_helper`` package logger with structured JSON output."""
    log_level = (level or os.getenv("SLEEP_LOG_LEVEL", "INFO")).upper()
    pkg_logger = logging.getLogger("sleep_helper")
    pkg_logger.setLevel(getattr(logging, log_level, logging.INFO))

    if not any(
        isinstance(h.formatter, StructuredJsonFormatter) for h in pkg_logger.handlers
    ):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(StructuredJsonFormatter())
        pkg_logger.addHandler(handler)
        pkg_logger.propagate = False

    return pkg_logger


def log_structured_event(
    logger: logging.Logger,
    event: str,
    message: str,
    *,
    level: int = logging.INFO,
    **fields: Any,
) -> dict[str, Any]:
    """Emit a PII-redacted structured JSON log event correlated to the active OTel span.

    Returns the redacted field payload for convenient observability assertions.
    """
    redacted = redact_payload(fields)
    logger.log(
        level,
        message,
        extra={"event": event, "structured_fields": redacted},
    )
    return redacted
