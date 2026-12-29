"""Centralized configuration and strategic model routing for Sleep Helper."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class ModelRoutingConfig:
    """Strategic model routing across agent tiers.

    - ``coordinator``: Balanced model for empathy, triage, and delegation.
    - ``planner``: High-reasoning model for tailored sleep script planning & strict JSON output.
    - ``fast_tool``: Low-latency, cost-efficient model for deterministic tool execution.
    - ``tts``: Dedicated expressive Gemini text-to-speech model.
    - ``lyria``: Dedicated ambient sleep music generation model.
    """

    coordinator: str
    planner: str
    fast_tool: str
    tts: str
    lyria: str


def get_model_routing() -> ModelRoutingConfig:
    """Resolve active model routing from environment overrides or verified defaults."""
    return ModelRoutingConfig(
        coordinator=os.getenv("SLEEP_COORDINATOR_MODEL", "gemini-helium"),
        planner=os.getenv("SLEEP_PLANNER_MODEL", "gemini-4-neon"),
        fast_tool=os.getenv("SLEEP_FAST_TOOL_MODEL", "gemini-3.5-flash-lite"),
        tts=os.getenv("SLEEP_TTS_MODEL", "gemini-3.8-flash-tts"),
        lyria=os.getenv("SLEEP_LYRIA_MODEL", "lyria-3-clip-preview"),
    )


MODELS = get_model_routing()

# Prebuilt Gemini TTS voices well-suited for gentle sleep narration.
SOOTHING_VOICES: dict[str, str] = {
    "Kore": "Calm, steady, and grounded",
    "Aoede": "Warm, melodic, and soothing (default)",
    "Leda": "Soft, gentle, and reassuring",
    "Zephyr": "Light, airy, and relaxed",
    "Enceladus": "Deep, slow, and mellow",
}
DEFAULT_VOICE = os.getenv("SLEEP_DEFAULT_VOICE", "Aoede")

# Context compaction & caching settings (ADK App-level controls).
COMPACTION_INTERVAL = int(os.getenv("SLEEP_COMPACTION_INTERVAL", "6"))
COMPACTION_OVERLAP = int(os.getenv("SLEEP_COMPACTION_OVERLAP", "2"))
COMPACTION_TOKEN_THRESHOLD = int(os.getenv("SLEEP_COMPACTION_TOKEN_THRESHOLD", "12000"))
COMPACTION_EVENT_RETENTION = int(os.getenv("SLEEP_COMPACTION_EVENT_RETENTION", "4"))

# Persistence defaults (SQLite for zero-config local dev; override with Cloud/managed URIs).
DEFAULT_JOURNAL_DB_PATH = os.getenv("SLEEP_JOURNAL_DB_PATH", ".adk/sleep_journal.db")

# Audio safety & demo bounds.
MAX_SCRIPT_CHARS = 3500
MAX_BREATHING_CYCLES = 8
MAX_SOUNDSCAPE_SECONDS = 90
DEFAULT_SAMPLE_RATE = 24000
