"""Non-blocking background memory consolidation for Sleep Helper.

Runs asynchronously via ``asyncio.create_task`` so expensive aggregation and
persistence never block the user-facing response turn.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from typing import Any

from ..config import DEFAULT_VOICE
from ..observability.logging_config import log_structured_event
from ..observability.tracing import get_tracer
from .store import SleepMemoryStore

logger = logging.getLogger("sleep_helper.memory.consolidator")

_PENDING_MEMORY_TASKS: set[asyncio.Task[Any]] = set()


async def consolidate_user_memory(
    *,
    user_id: str,
    session_state: dict[str, Any] | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Consolidate recent sleep check-ins and audio usage into a persistent profile."""
    tracer = get_tracer()
    with tracer.start_as_current_span("memory.consolidate_async") as span:
        span.set_attribute("sleep_helper.user_id", user_id)
        store = SleepMemoryStore(db_path=db_path)
        checkins = await store.get_recent_checkins(user_id=user_id, limit=25)
        state = session_state or {}

        reason_counts = Counter(c["wake_reason"] for c in checkins)
        if state.get("wake_reason"):
            reason_counts[str(state["wake_reason"])] += 1
        top_reasons = [reason for reason, _ in reason_counts.most_common(3)]

        audio_kinds = sorted(
            {
                str(item.get("kind"))
                for item in state.get("generated_audio", [])
                if isinstance(item, dict) and item.get("kind")
            }
        )

        preferred_voice = (
            str(state.get("preferred_voice"))
            if state.get("preferred_voice")
            else (checkins[0]["preferred_voice"] if checkins else DEFAULT_VOICE)
        )
        preferred_pace = (
            str(state.get("preferred_pace"))
            if state.get("preferred_pace")
            else (checkins[0]["preferred_pace"] if checkins else "slow")
        )

        avg_restlessness = (
            round(sum(c["restlessness_score"] for c in checkins) / len(checkins), 1)
            if checkins
            else None
        )
        reasons_str = ", ".join(top_reasons) if top_reasons else "general wind-down"
        audio_str = ", ".join(audio_kinds) if audio_kinds else "none yet"
        summary = (
            f"User prefers {preferred_voice} voice at {preferred_pace} pace. "
            f"Common triggers: {reasons_str}. "
            f"Recent audio modalities used: {audio_str}."
        )
        if avg_restlessness is not None:
            summary += f" Average restlessness: {avg_restlessness}/5 across {len(checkins)} check-in(s)."

        await store.upsert_consolidated_memory(
            user_id=user_id,
            summary=summary,
            top_wake_reasons=top_reasons,
            effective_audio_kinds=audio_kinds,
            preferred_voice=preferred_voice,
            preferred_pace=preferred_pace,
            total_checkins=len(checkins),
        )

        span.set_attribute("sleep_helper.total_checkins", len(checkins))
        log_structured_event(
            logger,
            "memory_consolidated",
            "Completed asynchronous sleep memory consolidation.",
            user_id=user_id,
            total_checkins=len(checkins),
            top_wake_reasons=top_reasons,
            preferred_voice=preferred_voice,
        )
        return {
            "user_id": user_id,
            "summary": summary,
            "top_wake_reasons": top_reasons,
            "effective_audio_kinds": audio_kinds,
            "preferred_voice": preferred_voice,
            "preferred_pace": preferred_pace,
            "total_checkins": len(checkins),
        }


def schedule_background_consolidation(
    *,
    user_id: str,
    session_state: dict[str, Any] | None = None,
    db_path: str | None = None,
) -> asyncio.Task[Any] | None:
    """Dispatch memory consolidation as a non-blocking background asyncio Task."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None

    state_snapshot = dict(session_state or {})

    async def _runner() -> dict[str, Any] | None:
        try:
            return await consolidate_user_memory(
                user_id=user_id,
                session_state=state_snapshot,
                db_path=db_path,
            )
        except Exception as exc:  # noqa: BLE001
            log_structured_event(
                logger,
                "memory_consolidation_error",
                f"Background memory consolidation failed: {exc}",
                level=logging.WARNING,
                user_id=user_id,
            )
            return None

    task = loop.create_task(_runner(), name=f"sleep-memory-consolidate-{user_id}")
    _PENDING_MEMORY_TASKS.add(task)
    task.add_done_callback(_PENDING_MEMORY_TASKS.discard)
    return task


async def flush_background_memory_tasks(timeout: float = 5.0) -> int:
    """Await all in-flight background memory consolidation tasks (used in tests/shutdown)."""
    pending = list(_PENDING_MEMORY_TASKS)
    if not pending:
        return 0
    await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout=timeout)
    return len(pending)
