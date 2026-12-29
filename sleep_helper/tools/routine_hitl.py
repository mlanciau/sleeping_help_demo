"""Human-in-the-Loop (HITL) guarded tools for high-stakes bedtime & data actions."""

from __future__ import annotations

from google.adk.tools import ToolContext
from pydantic import ValidationError

from ..memory import SleepMemoryStore
from ..schemas import BedtimeScheduleInput, HitlActionResult, ToolErrorResponse
from .journal import _resolve_user_and_session_ids


async def schedule_bedtime_alarm_and_dnd(
    wake_up_time_24h: str,
    tool_context: ToolContext,
    enable_do_not_disturb: bool = True,
    wind_down_minutes_before_bed: int = 30,
) -> dict:
    """Schedule a personal wake-up alarm and Do-Not-Disturb routine with Human-in-the-Loop approval.

    Because modifying wake-up alarms and Do-Not-Disturb notifications is a high-stakes
    personal action, this tool pauses via ADK ``tool_context.request_confirmation(...)``
    (and is additionally registered with ``FunctionTool(..., require_confirmation=True)``)
    so a human explicitly approves or rejects the exact schedule before it is saved.

    Args:
        wake_up_time_24h: Desired wake-up time in strict 24-hour ``HH:MM`` format (e.g. ``"06:45"``).
        tool_context: ADK runtime tool context injected automatically.
        enable_do_not_disturb: Whether to silence notifications during the sleep window.
        wind_down_minutes_before_bed: Lead time before bed to trigger a gentle wind-down cue (5-120 min).

    Returns:
        Strict JSON dict matching ``HitlActionResult`` (``awaiting_confirmation``, ``executed``,
        or ``cancelled``), or ``ToolErrorResponse`` on invalid time format.
    """
    try:
        validated = BedtimeScheduleInput(
            wake_up_time_24h=wake_up_time_24h.strip(),
            enable_do_not_disturb=enable_do_not_disturb,
            wind_down_minutes_before_bed=wind_down_minutes_before_bed,
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_SCHEDULE_PARAMETERS",
            message=f"Bedtime schedule validation failed: {exc.errors()[0]['msg']}",
            recovery_steps=[
                "Convert the requested wake-up time into strict 24-hour HH:MM format (e.g., '07:00').",
                "Ensure wind_down_minutes_before_bed is between 5 and 120, then retry.",
            ],
        ).model_dump()

    confirmation = getattr(tool_context, "tool_confirmation", None)
    if confirmation is None:
        hint = (
            f"Confirm scheduling wake-up alarm at {validated.wake_up_time_24h} "
            f"(Do-Not-Disturb={'ON' if validated.enable_do_not_disturb else 'OFF'}, "
            f"wind-down lead={validated.wind_down_minutes_before_bed}m)?"
        )
        tool_context.request_confirmation(
            hint=hint,
            payload=validated.model_dump(),
        )
        return HitlActionResult(
            status="awaiting_confirmation",
            action="schedule_bedtime_alarm_and_dnd",
            summary=hint,
            details=validated.model_dump(),
        ).model_dump()

    if not confirmation.confirmed:
        return HitlActionResult(
            status="cancelled",
            action="schedule_bedtime_alarm_and_dnd",
            summary="No changes were made; the bedtime alarm and Do-Not-Disturb update was cancelled.",
            details=validated.model_dump(),
        ).model_dump()

    user_id, _ = _resolve_user_and_session_ids(tool_context)
    store = SleepMemoryStore()
    await store.save_bedtime_schedule(
        user_id=user_id,
        wake_up_time_24h=validated.wake_up_time_24h,
        enable_do_not_disturb=validated.enable_do_not_disturb,
        wind_down_minutes_before_bed=validated.wind_down_minutes_before_bed,
    )
    tool_context.state["active_bedtime_schedule"] = validated.model_dump()

    return HitlActionResult(
        status="executed",
        action="schedule_bedtime_alarm_and_dnd",
        summary=(
            f"Confirmed and saved bedtime routine: wake-up at {validated.wake_up_time_24h}, "
            f"Do-Not-Disturb {'enabled' if validated.enable_do_not_disturb else 'disabled'}, "
            f"wind-down {validated.wind_down_minutes_before_bed} minutes before bed."
        ),
        details=validated.model_dump(),
    ).model_dump()


async def purge_sleep_journal_records(
    tool_context: ToolContext,
    reason: str = "user_requested_reset",
) -> dict:
    """Permanently delete all stored sleep journal entries for the user after HITL confirmation.

    Irreversible data deletion requires explicit human confirmation via ADK
    ``tool_context.request_confirmation(...)`` and ``require_confirmation=True``.

    Args:
        tool_context: ADK runtime tool context injected automatically.
        reason: Brief non-sensitive reason for clearing the sleep journal history.

    Returns:
        Strict JSON dict matching ``HitlActionResult`` showing whether deletion is
        ``awaiting_confirmation``, ``executed``, or ``cancelled``.
    """
    confirmation = getattr(tool_context, "tool_confirmation", None)
    if confirmation is None:
        hint = (
            "Permanently delete all saved sleep check-ins, consolidated memory, "
            "and bedtime schedule records for this user? This action cannot be undone."
        )
        tool_context.request_confirmation(
            hint=hint,
            payload={"action": "purge_sleep_journal_records", "reason": reason},
        )
        return HitlActionResult(
            status="awaiting_confirmation",
            action="purge_sleep_journal_records",
            summary=hint,
            details={"reason": reason},
        ).model_dump()

    if not confirmation.confirmed:
        return HitlActionResult(
            status="cancelled",
            action="purge_sleep_journal_records",
            summary="Deletion cancelled. Your sleep journal records remain intact.",
            details={"reason": reason},
        ).model_dump()

    user_id, _ = _resolve_user_and_session_ids(tool_context)
    store = SleepMemoryStore()
    deleted_count = await store.purge_user_records(user_id=user_id)
    tool_context.state["generated_audio"] = []
    tool_context.state.pop("active_bedtime_schedule", None)

    return HitlActionResult(
        status="executed",
        action="purge_sleep_journal_records",
        summary=f"Confirmed and permanently deleted {deleted_count} sleep journal record(s).",
        details={"deleted_count": deleted_count, "reason": reason},
    ).model_dump()
