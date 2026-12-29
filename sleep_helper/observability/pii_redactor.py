"""Active PII redaction pipeline for logs, traces, and persistent memory storage.

Supports deterministic local regex scrubbing by default and optional Google Cloud
Sensitive Data Protection (Cloud DLP) inspection/de-identification when
``ENABLE_CLOUD_DLP=true`` and ``GOOGLE_CLOUD_PROJECT`` are configured.
"""

from __future__ import annotations

import os
import re
from typing import Any

_PII_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # API keys / Bearer tokens
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{20,64}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-._~+/]+=*\b"), "Bearer [REDACTED_TOKEN]"),
    # Email addresses
    (
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
    # US Social Security Numbers
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[REDACTED_SSN]"),
    # Credit card numbers (13-19 digits with optional dashes/spaces)
    (re.compile(r"\b(?:\d[ -]*?){13,19}\b"), "[REDACTED_CARD]"),
    # International & US phone numbers
    (
        re.compile(
            r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)|\d{2,4})[\s.-]\d{3,4}[\s.-]\d{3,4}(?!\w)"
        ),
        "[REDACTED_PHONE]",
    ),
    # IPv4 addresses
    (
        re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\b"),
        "[REDACTED_IP]",
    ),
]


def _redact_with_cloud_dlp(text: str) -> str | None:
    """Optionally de-identify text via Google Cloud DLP when ENABLE_CLOUD_DLP=true."""
    if os.getenv("ENABLE_CLOUD_DLP", "false").strip().lower() not in {"1", "true", "yes"}:
        return None
    project_id = os.getenv("GOOGLE_CLOUD_PROJECT")
    if not project_id:
        return None
    try:
        from google.cloud import dlp_v2  # type: ignore[import-untyped]

        client = dlp_v2.DlpServiceClient()
        parent = f"projects/{project_id}/locations/global"
        inspect_config = {
            "info_types": [
                {"name": "EMAIL_ADDRESS"},
                {"name": "PHONE_NUMBER"},
                {"name": "PERSON_NAME"},
                {"name": "STREET_ADDRESS"},
                {"name": "US_SOCIAL_SECURITY_NUMBER"},
                {"name": "CREDIT_CARD_NUMBER"},
            ]
        }
        deidentify_config = {
            "info_type_transformations": {
                "transformations": [
                    {
                        "primitive_transformation": {
                            "replace_with_info_type_config": {}
                        }
                    }
                ]
            }
        }
        response = client.deidentify_content(
            request={
                "parent": parent,
                "deidentify_config": deidentify_config,
                "inspect_config": inspect_config,
                "item": {"value": text},
            }
        )
        return response.item.value
    except Exception:  # noqa: BLE001
        return None


def redact_text(text: str) -> tuple[str, bool]:
    """Scrub PII from a string.

    Returns:
        Tuple of ``(scrubbed_text, was_modified)``.
    """
    if not text:
        return text, False

    scrubbed = _redact_with_cloud_dlp(text) or text
    for pattern, replacement in _PII_PATTERNS:
        scrubbed = pattern.sub(replacement, scrubbed)
    return scrubbed, scrubbed != text


def redact_payload(value: Any) -> Any:
    """Recursively scrub PII from strings, dicts, lists, and tuples."""
    if isinstance(value, str):
        scrubbed, _ = redact_text(value)
        return scrubbed
    if isinstance(value, dict):
        return {str(k): redact_payload(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_payload(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_payload(item) for item in value)
    return value
