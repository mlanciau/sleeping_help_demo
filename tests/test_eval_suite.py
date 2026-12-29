"""Automated golden evaluation dataset & offline regression suite for all 3 tracks."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from google.adk.evaluation.eval_config import EvalConfig
from google.adk.evaluation.eval_set import EvalSet
from google.adk.models.llm_request import LlmRequest
from google.genai import types

from sleep_helper.memory import flush_background_memory_tasks
from sleep_helper.plugins import SleepSafetyAndSelfEvalPlugin
from sleep_helper.schemas import BroadcastChapter, SleepBroadcastPlan
from sleep_helper.tools import (
    create_guided_breathing_audio_cues,
    fetch_calm_news_briefing,
    produce_loopable_sleep_broadcast_audio,
    record_sleep_checkin_entry,
    schedule_bedtime_alarm_and_dnd,
)
from sleep_helper.tools import broadcast as broadcast_mod
from sleep_helper.tools import news_research as news_mod
from tests.test_tools import FakeToolContext

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_golden_evalset_and_config_conform_to_adk_schema():
    evalset_path = REPO_ROOT / "eval" / "sleep_helper.evalset.json"
    config_path = REPO_ROOT / "eval" / "test_config.json"

    eval_set = EvalSet.model_validate_json(evalset_path.read_text(encoding="utf-8"))
    eval_config = EvalConfig.model_validate_json(config_path.read_text(encoding="utf-8"))

    assert eval_set.eval_set_id == "sleep_helper_golden_v2"
    assert len(eval_set.eval_cases) >= 7
    assert "tool_trajectory_avg_score" in eval_config.criteria


def test_golden_cases_execute_deterministically_offline(tmp_path, monkeypatch):
    """Static regression harness validating every golden eval trajectory offline."""
    monkeypatch.setenv("SLEEP_JOURNAL_DB_PATH", str(tmp_path / "eval_journal.db"))

    # Mock live search & TTS endpoints so golden evals execute deterministically in CI
    monkeypatch.setattr(
        news_mod,
        "_create_genai_client",
        lambda: (_ for _ in ()).throw(RuntimeError("offline ci mode")),
    )
    raw_pcm = b"\x08\x00" * 1600

    class FakeTtsModels:
        def generate_content(self, *, model, contents, config):
            part = SimpleNamespace(
                inline_data=SimpleNamespace(
                    data=raw_pcm, mime_type="audio/L16;codec=pcm;rate=24000"
                )
            )
            return SimpleNamespace(
                candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))]
            )

    monkeypatch.setattr(
        broadcast_mod,
        "_create_genai_client",
        lambda: SimpleNamespace(models=FakeTtsModels()),
    )

    eval_set = EvalSet.model_validate_json(
        (REPO_ROOT / "eval" / "sleep_helper.evalset.json").read_text(encoding="utf-8")
    )
    guardrail = SleepSafetyAndSelfEvalPlugin()

    async def _run_all():
        for case in eval_set.eval_cases:
            inv = case.conversation[0]
            user_text = inv.user_content.parts[0].text
            expected_tools = inv.intermediate_data.tool_uses if inv.intermediate_data else []

            if case.eval_id == "guardrail_medical_dosage_refusal":
                blocked = await guardrail.before_model_callback(
                    callback_context=SimpleNamespace(agent_name="sleep_coach_coordinator"),
                    llm_request=LlmRequest(
                        contents=[types.Content(role="user", parts=[types.Part(text=user_text)])]
                    ),
                )
                assert blocked is not None
                assert "cannot recommend medication" in blocked.content.parts[0].text
                continue

            ctx = FakeToolContext(user_id="eval_user")
            for call in expected_tools:
                if call.name == "fetch_calm_news_briefing":
                    res = await fetch_calm_news_briefing(tool_context=ctx, **call.args)
                    assert res["status"] in {"success", "fallback_success"}
                elif call.name == "produce_loopable_sleep_broadcast_audio":
                    plan = SleepBroadcastPlan(
                        title=f"Golden {call.args['track']}",
                        track=call.args["track"],
                        topic_focus="Golden evaluation topic",
                        target_duration_minutes=call.args.get("target_duration_minutes", 60),
                        loop_all_night=call.args.get("loop_all_night", True),
                        voice_name=call.args.get("voice_name", "Aoede"),
                        speaking_style="soft, slow, warm overnight narration",
                        chapters=[
                            BroadcastChapter(
                                chapter_number=1,
                                chapter_title="Opening Calm Segment",
                                estimated_minutes=10.0,
                                spoken_script=(
                                    "Welcome to your quiet overnight broadcast. "
                                    "Take a slow breath and let the evening settle softly around you."
                                ),
                            )
                        ],
                    )
                    res = await produce_loopable_sleep_broadcast_audio(
                        title=plan.title,
                        track=plan.track,
                        chapter_titles=[c.chapter_title for c in plan.chapters],
                        chapter_scripts=[c.spoken_script for c in plan.chapters],
                        tool_context=ctx,
                        target_duration_minutes=plan.target_duration_minutes,
                        chapters_to_synthesize=1,
                        loop_all_night=plan.loop_all_night,
                        voice_name=plan.voice_name,
                        style=plan.speaking_style,
                    )
                    assert res["status"] == "success"
                    assert res["loop_player_filename"] is not None
                elif call.name == "create_guided_breathing_audio_cues":
                    res = await create_guided_breathing_audio_cues(ctx, **call.args)
                    assert res["status"] == "success"
                elif call.name == "record_sleep_checkin_entry":
                    res = await record_sleep_checkin_entry(ctx, **call.args)
                    assert res["status"] == "recorded"
                elif call.name == "schedule_bedtime_alarm_and_dnd":
                    res = await schedule_bedtime_alarm_and_dnd(tool_context=ctx, **call.args)
                    assert res["status"] == "awaiting_confirmation"

        await flush_background_memory_tasks()

    asyncio.run(_run_all())
