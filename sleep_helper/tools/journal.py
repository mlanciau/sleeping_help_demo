"""ADK tools for persistent sleep journal storage and long-term preference recall."""

from __future__ import annotations

from google.adk.tools import ToolContext
from pydantic import ValidationError

from ..config import DEFAULT_VOICE, SOOTHING_VOICES
from ..memory import SleepMemoryStore, schedule_background_consolidation
from ..schemas import SleepCheckinInput, SleepCheckinResult, ToolErrorResponse


def _resolve_user_and_session_ids(tool_context: ToolContext) -> tuple[str, str]:
    """Extract stable user_id and session_id from ADK ToolContext with safe defaults."""
    inv_ctx = getattr(tool_context, "_invocation_context", None)
    session = getattr(inv_ctx, "session", None) if inv_ctx else None
    user_id = getattr(session, "user_id", None) or str(
        tool_context.state.get("user_id", "local_user")
    )
    session_id = getattr(session, "id", None) or str(
        tool_context.state.get("session_id", "local_session")
    )
    return str(user_id), str(session_id)


async def record_sleep_checkin_entry(
    tool_context: ToolContext,
    wake_reason: str = "wind_down",
    restlessness_score: int = 3,
    notes: str = "",
    preferred_voice: str = "",
    preferred_pace: str = "",
    preferred_track: str = "",
    loop_all_night: bool = True,
) -> dict:
    """Persist a PII-redacted sleep check-in into SQLite and trigger async memory consolidation.

    Call this tool when the user shares why they are awake, rates their restlessness,
    or updates their preferred narration voice, pace, sleep audio track, or all-night loop mode.
    Any emails, phone numbers, or identifiers inside ``notes`` are scrubbed before storage.

    Args:
        tool_context: ADK runtime tool context injected automatically.
        wake_reason: Primary trigger keeping the user awake. Allowed values:
            ``"racing_thoughts"``, ``"stress"``, ``"3am_wakeup"``,
            ``"environmental_noise"``, ``"wind_down"``, ``"other"``.
        restlessness_score: Self-reported restlessness from 1 (very calm) to 5 (very restless).
        notes: Optional brief free-text reflection (max 500 chars; PII-redacted before saving).
        preferred_voice: Optional preferred Gemini TTS voice
            (``"Aoede"``, ``"Kore"``, ``"Leda"``, ``"Zephyr"``, ``"Enceladus"``).
        preferred_pace: Optional pacing preference (``"very_slow"``, ``"slow"``, ``"gentle"``).
        preferred_track: Optional favorite 1-hour vocal track:
            ``"world_news_1h"``, ``"ai_news_1h"``, or ``"custom_topic_1h"``.
        loop_all_night: Whether the user prefers overnight continuous audio looping.

    Returns:
        Strict JSON dict matching ``SleepCheckinResult`` on success, or
        ``ToolErrorResponse`` with recovery instructions if inputs are invalid.
    """
    try:
        validated = SleepCheckinInput(
            wake_reason=wake_reason.strip().lower(),  # type: ignore[arg-type]
            restlessness_score=restlessness_score,
            notes=notes.strip(),
            preferred_voice=preferred_voice.strip(),  # type: ignore[arg-type]
            preferred_pace=preferred_pace.strip().lower(),  # type: ignore[arg-type]
            preferred_track=preferred_track.strip().lower(),  # type: ignore[arg-type]
            loop_all_night=loop_all_night,
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_CHECKIN_INPUT",
            message=f"Sleep check-in parameters failed validation: {exc.errors()[0]['msg']}",
            recovery_steps=[
                "Set wake_reason to one of: racing_thoughts, stress, 3am_wakeup, environmental_noise, wind_down, other.",
                "Set restlessness_score between 1 and 5, then retry record_sleep_checkin_entry.",
            ],
        ).model_dump()

    effective_voice = (
        validated.preferred_voice
        or str(tool_context.state.get("preferred_voice", "")).strip()
        or DEFAULT_VOICE
    )
    effective_pace = (
        validated.preferred_pace
        or str(tool_context.state.get("preferred_pace", "")).strip()
        or "slow"
    )

    effective_track = (
        validated.preferred_track
        or str(tool_context.state.get("preferred_track", "")).strip()
        or "custom_topic_1h"
    )

    tool_context.state["wake_reason"] = validated.wake_reason
    tool_context.state["preferred_voice"] = effective_voice
    tool_context.state["preferred_pace"] = effective_pace
    tool_context.state["preferred_track"] = effective_track
    tool_context.state["loop_all_night"] = validated.loop_all_night

    user_id, session_id = _resolve_user_and_session_ids(tool_context)
    try:
        store = SleepMemoryStore()
        entry_id, was_redacted = await store.add_checkin(
            user_id=user_id,
            session_id=session_id,
            wake_reason=validated.wake_reason,
            restlessness_score=validated.restlessness_score,
            notes=validated.notes,
            preferred_voice=effective_voice,
            preferred_pace=effective_pace,
        )
    except Exception as exc:  # noqa: BLE001
        return ToolErrorResponse(
            error_code="JOURNAL_PERSISTENCE_ERROR",
            message=f"Could not write sleep check-in to SQLite store: {exc}",
            recovery_steps=[
                "Keep preferences in session state for the current conversation.",
                "Continue assisting the user with audio relaxation while noting storage was unavailable.",
            ],
        ).model_dump()

    # Non-blocking background consolidation of long-term sleep patterns.
    schedule_background_consolidation(
        user_id=user_id,
        session_state=dict(tool_context.state),
    )

    return SleepCheckinResult(
        entry_id=entry_id,
        wake_reason=validated.wake_reason,
        restlessness_score=validated.restlessness_score,
        preferred_voice=effective_voice,
        preferred_pace=effective_pace,
        preferred_track=effective_track,
        loop_all_night=validated.loop_all_night,
        pii_redacted=was_redacted,
        message=(
            f"Recorded check-in #{entry_id} ({validated.wake_reason}, restlessness "
            f"{validated.restlessness_score}/5, preferred track '{effective_track}', "
            f"loop_all_night={validated.loop_all_night}). Background memory consolidation scheduled."
        ),
    ).model_dump()


async def retrieve_sleep_history_and_preferences(
    tool_context: ToolContext,
    limit: int = 5,
) -> dict:
    """Retrieve persistent sleep check-ins, consolidated long-term memory, and active session audio.

    Call this tool when the user asks about their past sleep patterns, saved voice/pace
    preferences, scheduled bedtime routine, or audio clips created during the session.

    Args:
        tool_context: ADK runtime tool context injected automatically.
        limit: Maximum number of recent persistent check-ins to fetch (1 to 20).

    Returns:
        Dictionary containing active session preferences, consolidated long-term
        memory summary, recent check-ins, active bedtime schedule, and generated audio clips.
    """
    clamped_limit = max(1, min(int(limit), 20))
    user_id, _ = _resolve_user_and_session_ids(tool_context)
    try:
        store = SleepMemoryStore()
        recent = await store.get_recent_checkins(user_id=user_id, limit=clamped_limit)
        consolidated = await store.get_consolidated_memory(user_id=user_id)
        schedule = await store.get_bedtime_schedule(user_id=user_id)
    except Exception as exc:  # noqa: BLE001
        return ToolErrorResponse(
            error_code="JOURNAL_READ_ERROR",
            message=f"Could not read persistent sleep history: {exc}",
            recovery_steps=[
                "Fall back to current in-session state and ask the user for their preferred voice or sleep goal.",
            ],
        ).model_dump()

    return {
        "status": "success",
        "session_profile": {
            "wake_reason": tool_context.state.get("wake_reason", "unspecified"),
            "preferred_voice": tool_context.state.get("preferred_voice", DEFAULT_VOICE),
            "preferred_pace": tool_context.state.get("preferred_pace", "slow"),
        },
        "consolidated_memory": consolidated,
        "recent_checkins": recent,
        "bedtime_schedule": schedule,
        "generated_audio_in_session": list(tool_context.state.get("generated_audio", [])),
        "recommended_voices": SOOTHING_VOICES,
    }
