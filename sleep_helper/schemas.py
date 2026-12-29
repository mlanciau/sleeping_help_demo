"""Strict Pydantic JSON schemas for agent outputs, tool inputs, and tool results."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictSchema(BaseModel):
    """Base schema rejecting undeclared fields to keep LLM tool calls deterministic."""

    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# Structured error & recovery contract (Guided Error Handling)
# ---------------------------------------------------------------------------


class ToolErrorResponse(StrictSchema):
    """Standardized error envelope giving the LLM explicit recovery steps."""

    status: Literal["error"] = "error"
    error_code: str = Field(..., description="Machine-readable error category.")
    message: str = Field(..., description="Human-readable description of what failed.")
    recovery_steps: list[str] = Field(
        ...,
        min_length=1,
        description="Concrete next actions the agent can take to recover gracefully.",
    )
    fallback_tool: str | None = Field(
        default=None,
        description="Optional alternative tool name the agent can invoke instead.",
    )


# ---------------------------------------------------------------------------
# Planner agent output schemas (Structured JSON handoffs in SequentialAgents)
# ---------------------------------------------------------------------------


class BroadcastChapter(StrictSchema):
    """Single spoken chapter inside a ~1-hour sleep broadcast or vocal lesson."""

    chapter_number: int = Field(..., ge=1, le=16)
    chapter_title: str = Field(..., min_length=2, max_length=90)
    estimated_minutes: float = Field(default=5.0, ge=1.0, le=15.0)
    spoken_script: str = Field(
        ...,
        min_length=40,
        max_length=3500,
        description=(
            "Voice-only spoken text (zero visual references). Supports subtle Gemini TTS cues "
            "like <short pause> and <sigh>."
        ),
    )


class SleepBroadcastPlan(StrictSchema):
    """Structured ~1-hour sleep audio plan for World News, AI News, or Custom Vocal Topics."""

    title: str = Field(
        ...,
        min_length=3,
        max_length=72,
        description="Calm broadcast title used to name the saved audio & loop-player artifacts.",
    )
    track: Literal["world_news_1h", "ai_news_1h", "custom_topic_1h"] = Field(
        ...,
        description="Selected sleep audio track.",
    )
    topic_focus: str = Field(
        ...,
        min_length=3,
        max_length=160,
        description="Specific topic focus (e.g., 'Beginner Mandarin Chinese Vocal Class').",
    )
    target_duration_minutes: int = Field(
        default=60,
        ge=5,
        le=90,
        description="Target broadcast duration in minutes (defaults to ~60 minutes / 1 hour).",
    )
    loop_all_night: bool = Field(
        default=True,
        description="Whether to prepare seamless head-to-tail crossfade and an all-night loop player.",
    )
    voice_name: Literal["Aoede", "Kore", "Leda", "Zephyr", "Enceladus"] = Field(
        default="Aoede",
        description="Prebuilt soothing Gemini TTS voice.",
    )
    speaking_style: str = Field(
        ...,
        min_length=5,
        max_length=200,
        description="Delivery instructions passed to Gemini TTS SpeechMetadata.style.",
    )
    language_note: str = Field(
        default="English",
        max_length=160,
        description="Spoken language notes (e.g., 'English with slow Mandarin Chinese pronunciation').",
    )
    chapters: list[BroadcastChapter] = Field(
        ...,
        min_length=1,
        max_length=12,
        description="Ordered spoken chapters forming the sleep broadcast or vocal lesson.",
    )


class SleepNarrationPlan(StrictSchema):
    """Structured short sleep narration blueprint (guided meditation / bedtime story)."""

    title: str = Field(..., min_length=3, max_length=64)
    technique: Literal[
        "guided_body_scan",
        "cognitive_shuffle",
        "cozy_bedtime_story",
        "breath_and_release",
        "worry_parking",
    ]
    voice_name: Literal["Aoede", "Kore", "Leda", "Zephyr", "Enceladus"] = "Aoede"
    speaking_style: str = Field(..., min_length=5, max_length=180)
    script: str = Field(..., min_length=40, max_length=3500)
    recommended_soundscape: Literal["none", "brown_noise", "ocean_waves", "warm_hum"] = "none"


# ---------------------------------------------------------------------------
# Tool input validation & structured output schemas
# ---------------------------------------------------------------------------


class NewsBriefingInput(StrictSchema):
    """Validated arguments for fetching calm world news or latest AI news briefings."""

    category: Literal["world_news", "ai_news"]
    focus: str = Field(default="", max_length=200)
    max_stories: int = Field(default=8, ge=3, le=15)


class NewsBriefingResult(StrictSchema):
    """Structured news briefing returned to the ~1h broadcast planner."""

    status: Literal["success", "fallback_success"] = "success"
    category: Literal["world_news", "ai_news"]
    grounded_with_search: bool
    story_count: int = Field(..., ge=1)
    briefing_summary: str
    sources: list[str] = Field(default_factory=list)
    message: str


class LoopableBroadcastInput(StrictSchema):
    """Validated arguments for synthesizing multi-chapter ~1h sleep broadcasts with all-night loop."""

    title: str = Field(..., min_length=2, max_length=72)
    track: Literal["world_news_1h", "ai_news_1h", "custom_topic_1h"]
    chapter_scripts: list[str] = Field(
        ...,
        min_length=1,
        max_length=12,
        description="Ordered spoken chapter scripts to synthesize and stitch.",
    )
    chapter_titles: list[str] = Field(default_factory=list, max_length=12)
    target_duration_minutes: int = Field(default=60, ge=5, le=90)
    chapters_to_synthesize: int = Field(
        default=2,
        ge=1,
        le=12,
        description=(
            "How many chapters to synthesize into WAV right now (default 2 for fast interactive "
            "demo playback; increase up to 12 for full-hour synthesis)."
        ),
    )
    loop_all_night: bool = True
    loop_repeats_in_wav: int = Field(
        default=1,
        ge=1,
        le=4,
        description="Optional physical repeats baked into the WAV; HTML player loops infinitely.",
    )
    voice_name: Literal["Aoede", "Kore", "Leda", "Zephyr", "Enceladus"] = "Aoede"
    style: str = Field(
        default="soft, slow, warm, unhurried late-night radio narration for sleep",
        min_length=3,
        max_length=200,
    )


class BroadcastAudioResult(StrictSchema):
    """Structured output returned after producing a loopable ~1h sleep broadcast."""

    status: Literal["success", "fallback_success"] = "success"
    track: Literal["world_news_1h", "ai_news_1h", "custom_topic_1h"]
    audio_filename: str
    audio_version: int = Field(..., ge=0)
    loop_player_filename: str | None = None
    loop_player_version: int | None = None
    script_filename: str
    script_version: int = Field(..., ge=0)
    mime_type: str
    bytes_size: int = Field(..., gt=0)
    audio_duration_seconds: float = Field(..., ge=0.0)
    target_duration_minutes: int
    chapters_planned: int = Field(..., ge=1)
    chapters_synthesized: int = Field(..., ge=1)
    loop_all_night: bool
    voice_name: str
    model_used: str
    message: str


class NarrationInput(StrictSchema):
    """Validated arguments for synthesizing a single spoken sleep script via Gemini TTS."""

    script: str = Field(..., min_length=10, max_length=3500)
    title: str = Field(default="sleep_narration", min_length=1, max_length=64)
    voice_name: Literal["Aoede", "Kore", "Leda", "Zephyr", "Enceladus"] = "Aoede"
    style: str = Field(
        default="soft, slow, warm, reassuring bedtime narration with unhurried pacing",
        min_length=3,
        max_length=200,
    )
    loop_all_night: bool = True


class AudioArtifactResult(StrictSchema):
    """Structured output returned when an audio artifact is saved to ADK."""

    status: Literal["success", "fallback_success"] = "success"
    filename: str
    version: int = Field(..., ge=0)
    loop_player_filename: str | None = None
    mime_type: str
    bytes_size: int = Field(..., gt=0)
    duration_seconds: float | None = Field(default=None, ge=0.0)
    loop_all_night: bool = False
    voice_name: str | None = None
    model_used: str | None = None
    pattern_or_preset: str | None = None
    message: str


class BreathingCueInput(StrictSchema):
    """Validated arguments for deterministic breathing audio cue synthesis."""

    pattern: Literal["4-7-8", "box", "4-6"] = "4-7-8"
    cycles: int = Field(default=3, ge=1, le=8)
    loop_all_night: bool = True


class SoundscapeInput(StrictSchema):
    """Validated arguments for ambient sleep soundscape generation."""

    preset: Literal["brown_noise", "ocean_waves", "warm_hum"] = "ocean_waves"
    duration_seconds: int = Field(default=25, ge=5, le=90)
    mode: Literal["synth", "lyria"] = "synth"
    music_prompt: str = Field(default="", max_length=400)
    loop_all_night: bool = True


class SleepCheckinInput(StrictSchema):
    """Validated sleep check-in record persisted to the SQLite sleep journal."""

    wake_reason: Literal[
        "racing_thoughts",
        "stress",
        "3am_wakeup",
        "environmental_noise",
        "wind_down",
        "other",
    ] = "wind_down"
    restlessness_score: int = Field(
        default=3,
        ge=1,
        le=5,
        description="Self-reported restlessness from 1 (calm) to 5 (very restless).",
    )
    notes: str = Field(
        default="",
        max_length=500,
        description="Optional short reflection (automatically PII-redacted before storage).",
    )
    preferred_voice: Literal["Aoede", "Kore", "Leda", "Zephyr", "Enceladus", ""] = ""
    preferred_pace: Literal["very_slow", "slow", "gentle", ""] = ""
    preferred_track: Literal["world_news_1h", "ai_news_1h", "custom_topic_1h", ""] = ""
    loop_all_night: bool = True


class SleepCheckinResult(StrictSchema):
    """Structured result returned after saving a redacted sleep check-in."""

    status: Literal["recorded"] = "recorded"
    entry_id: int
    wake_reason: str
    restlessness_score: int
    preferred_voice: str
    preferred_pace: str
    preferred_track: str
    loop_all_night: bool
    pii_redacted: bool
    message: str


class BedtimeScheduleInput(StrictSchema):
    """Validated arguments for the HITL-protected bedtime alarm & DND tool."""

    wake_up_time_24h: str = Field(
        ...,
        pattern=r"^([01]\d|2[0-3]):[0-5]\d$",
        description="Desired wake-up time in HH:MM 24-hour format (e.g., '07:00').",
    )
    enable_do_not_disturb: bool = True
    wind_down_minutes_before_bed: int = Field(default=30, ge=5, le=120)


class HitlActionResult(StrictSchema):
    """Structured result for Human-in-the-Loop guarded actions."""

    status: Literal["awaiting_confirmation", "executed", "cancelled"]
    action: str
    summary: str
    details: dict[str, str | int | bool] = Field(default_factory=dict)
