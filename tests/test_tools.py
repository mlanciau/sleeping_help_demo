"""Tests for 3-track 1h broadcast, news briefing, audio, persistent journal, async memory & HITL tools."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from google.genai import types

from sleep_helper.memory import SleepMemoryStore, flush_background_memory_tasks
from sleep_helper.tools import (
    create_ambient_sleep_soundscape,
    create_guided_breathing_audio_cues,
    fetch_calm_news_briefing,
    produce_loopable_sleep_broadcast_audio,
    purge_sleep_journal_records,
    record_sleep_checkin_entry,
    retrieve_sleep_history_and_preferences,
    schedule_bedtime_alarm_and_dnd,
    synthesize_sleep_narration_audio,
)
from sleep_helper.tools import broadcast as broadcast_mod
from sleep_helper.tools import narration as narration_mod
from sleep_helper.tools import news_research as news_mod


class FakeToolContext:
    """Async ToolContext test double supporting state, artifacts, and HITL confirmation."""

    def __init__(self, *, user_id: str = "test_user", confirmed: bool | None = None) -> None:
        self.state: dict = {"user_id": user_id, "session_id": "sess_1"}
        self.saved_artifacts: list[tuple[str, types.Part, int]] = []
        self._versions: dict[str, int] = {}
        self.confirmation_requests: list[dict] = []
        self.tool_confirmation = (
            None if confirmed is None else SimpleNamespace(confirmed=confirmed)
        )

    async def save_artifact(
        self, filename: str, artifact: types.Part, custom_metadata=None
    ) -> int:
        version = self._versions.get(filename, 0)
        self._versions[filename] = version + 1
        self.saved_artifacts.append((filename, artifact, version))
        return version

    def request_confirmation(self, *, hint: str | None = None, payload=None) -> None:
        self.confirmation_requests.append({"hint": hint, "payload": payload})


def test_fetch_calm_news_briefing_grounded_and_fallback(monkeypatch):
    class FakeModels:
        def generate_content(self, *, model, contents, config):
            self.last_config = config
            chunk = SimpleNamespace(
                web=SimpleNamespace(title="Calm Science Daily", uri="https://example.org/science")
            )
            cand = SimpleNamespace(grounding_metadata=SimpleNamespace(grounding_chunks=[chunk]))
            return SimpleNamespace(
                text="1) Exoplanet ocean cloud findings. 2) Quiet offshore wind records.",
                candidates=[cand],
            )

    fake_models = FakeModels()
    monkeypatch.setattr(news_mod, "_create_genai_client", lambda: SimpleNamespace(models=fake_models))

    ctx = FakeToolContext()
    res = asyncio.run(fetch_calm_news_briefing(category="world_news", tool_context=ctx, max_stories=6))
    assert res["status"] == "success"
    assert res["grounded_with_search"] is True
    assert "Calm Science Daily" in res["sources"][0]
    assert fake_models.last_config.tools[0].google_search is not None

    # Fallback works cleanly when live search is unavailable
    monkeypatch.setattr(
        news_mod,
        "_create_genai_client",
        lambda: (_ for _ in ()).throw(RuntimeError("offline environment")),
    )
    fb = asyncio.run(fetch_calm_news_briefing(category="ai_news", tool_context=ctx))
    assert fb["status"] == "fallback_success"
    assert fb["grounded_with_search"] is False
    assert "AI" in fb["briefing_summary"]


def test_produce_loopable_sleep_broadcast_chinese_vocal_class_and_all_night_loop(monkeypatch):
    raw_pcm = b"\x12\x00" * 2400  # 0.1s at 24kHz mono 16-bit

    class FakeModels:
        def __init__(self):
            self.calls = []

        def generate_content(self, *, model, contents, config):
            self.calls.append({"model": model, "contents": contents, "config": config})
            part = SimpleNamespace(
                inline_data=SimpleNamespace(
                    data=raw_pcm, mime_type="audio/L16;codec=pcm;rate=24000"
                )
            )
            return SimpleNamespace(
                candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))]
            )

    fake_models = FakeModels()
    monkeypatch.setattr(
        broadcast_mod, "_create_genai_client", lambda: SimpleNamespace(models=fake_models)
    )

    ctx = FakeToolContext()
    res = asyncio.run(
        produce_loopable_sleep_broadcast_audio(
            title="Mandarin Chinese Bedtime Class",
            track="custom_topic_1h",
            chapter_titles=["Evening Greetings", "Peaceful Numbers", "Sweet Dreams"],
            chapter_scripts=[
                "Let your shoulders rest. In Mandarin, hello is 你好, ni hao. <short pause> 你好.",
                "Now softly count with me. One is 一, yi. <short pause> Two is 二, er.",
                "Good night in Mandarin is 晚安, wan an. <sigh> 晚安.",
            ],
            tool_context=ctx,
            target_duration_minutes=60,
            chapters_to_synthesize=2,
            loop_all_night=True,
            voice_name="Leda",
        )
    )
    assert res["status"] == "success"
    assert res["track"] == "custom_topic_1h"
    assert res["target_duration_minutes"] == 60
    assert res["chapters_planned"] == 3
    assert res["chapters_synthesized"] == 2
    assert res["loop_all_night"] is True
    assert res["audio_filename"] == "mandarin_chinese_bedtime_class.wav"
    assert res["loop_player_filename"] == "mandarin_chinese_bedtime_class_night_loop_player.html"
    assert res["script_filename"] == "mandarin_chinese_bedtime_class_1h_script.md"
    assert len(fake_models.calls) == 2

    saved_by_name = {name: part for name, part, _ in ctx.saved_artifacts}
    assert saved_by_name["mandarin_chinese_bedtime_class.wav"].inline_data.data[:4] == b"RIFF"
    player_html = saved_by_name[
        "mandarin_chinese_bedtime_class_night_loop_player.html"
    ].inline_data.data.decode("utf-8")
    assert "controls loop" in player_html
    assert "Evening Greetings" in player_html
    script_md = saved_by_name["mandarin_chinese_bedtime_class_1h_script.md"].inline_data.data.decode(
        "utf-8"
    )
    assert "Chapter 3: Sweet Dreams" in script_md


def test_breathing_cue_tool_saves_wav_loop_player_and_handles_invalid_pattern():
    ctx = FakeToolContext()
    result = asyncio.run(
        create_guided_breathing_audio_cues(ctx, pattern="4-6", cycles=1, loop_all_night=True)
    )
    assert result["status"] == "success"
    assert result["filename"] == "breathing_4_6_1x.wav"
    assert result["loop_player_filename"] == "breathing_4_6_1x_night_loop_player.html"
    assert result["loop_all_night"] is True
    assert len(ctx.saved_artifacts) == 2

    err = asyncio.run(create_guided_breathing_audio_cues(ctx, pattern="99-99", cycles=1))
    assert err["status"] == "error"
    assert err["error_code"] == "INVALID_BREATHING_PARAMETERS"
    assert len(err["recovery_steps"]) >= 1


def test_soundscape_synth_and_lyria_fallback(monkeypatch):
    ctx = FakeToolContext()
    result = asyncio.run(
        create_ambient_sleep_soundscape(
            ctx, preset="ocean_waves", duration_seconds=5, mode="synth", loop_all_night=True
        )
    )
    assert result["status"] == "success"
    assert result["filename"] == "soundscape_ocean_waves_5s.wav"
    assert result["loop_player_filename"] == "soundscape_ocean_waves_5s_night_loop_player.html"

    from sleep_helper.tools import soundscape as soundscape_mod

    monkeypatch.setattr(
        soundscape_mod,
        "_generate_lyria_clip",
        lambda prompt, model: (_ for _ in ()).throw(RuntimeError("lyria quota unavailable")),
    )
    fallback = asyncio.run(
        create_ambient_sleep_soundscape(
            ctx, preset="brown_noise", duration_seconds=5, mode="lyria"
        )
    )
    assert fallback["status"] == "fallback_success"
    assert fallback["filename"] == "soundscape_brown_noise_5s.wav"


def test_narrate_sleep_script_wraps_pcm_and_guides_recovery_on_failure(monkeypatch):
    raw_pcm = b"\x10\x00" * 1200

    class FakeModels:
        def generate_content(self, *, model, contents, config):
            self.last_call = {"model": model, "contents": contents, "config": config}
            part = SimpleNamespace(
                inline_data=SimpleNamespace(
                    data=raw_pcm, mime_type="audio/L16;codec=pcm;rate=24000"
                )
            )
            return SimpleNamespace(
                candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))]
            )

    fake_models = FakeModels()
    monkeypatch.setattr(
        narration_mod, "_create_genai_client", lambda: SimpleNamespace(models=fake_models)
    )

    ctx = FakeToolContext()
    result = asyncio.run(
        synthesize_sleep_narration_audio(
            script="Take a slow, soft breath in. <short pause> Let your shoulders drop.",
            tool_context=ctx,
            title="Midnight Wind Down",
            voice_name="Aoede",
        )
    )
    assert result["status"] == "success"
    assert result["filename"] == "midnight_wind_down.wav"
    assert ctx.saved_artifacts[0][1].inline_data.data[:4] == b"RIFF"

    monkeypatch.setattr(
        narration_mod,
        "_create_genai_client",
        lambda: (_ for _ in ()).throw(RuntimeError("missing credentials")),
    )
    err = asyncio.run(
        synthesize_sleep_narration_audio(
            script="Breathe in softly and let your shoulders relax completely.",
            tool_context=ctx,
        )
    )
    assert err["status"] == "error"
    assert err["error_code"] == "TTS_SYNTHESIS_FAILED"
    assert err["fallback_tool"] == "create_guided_breathing_audio_cues"


def test_persistent_journal_pii_redaction_and_async_consolidation(tmp_path, monkeypatch):
    db_file = tmp_path / "sleep_journal.db"
    monkeypatch.setenv("SLEEP_JOURNAL_DB_PATH", str(db_file))

    async def _run():
        ctx = FakeToolContext(user_id="sleep_tester")
        recorded = await record_sleep_checkin_entry(
            tool_context=ctx,
            wake_reason="racing_thoughts",
            restlessness_score=4,
            notes="Woke up worried about emailing alex@example.com or calling 555-123-4567.",
            preferred_voice="Leda",
            preferred_pace="very_slow",
            preferred_track="ai_news_1h",
            loop_all_night=True,
        )
        assert recorded["status"] == "recorded"
        assert recorded["pii_redacted"] is True
        assert recorded["preferred_track"] == "ai_news_1h"
        assert recorded["loop_all_night"] is True

        flushed = await flush_background_memory_tasks()
        assert flushed >= 1

        history = await retrieve_sleep_history_and_preferences(tool_context=ctx, limit=5)
        assert history["status"] == "success"
        stored_notes = history["recent_checkins"][0]["notes"]
        assert "alex@example.com" not in stored_notes
        assert "555-123-4567" not in stored_notes
        assert "[REDACTED_EMAIL]" in stored_notes
        assert "[REDACTED_PHONE]" in stored_notes
        assert history["consolidated_memory"]["preferred_voice"] == "Leda"

    asyncio.run(_run())


def test_hitl_bedtime_schedule_and_purge_confirmation_flow(tmp_path, monkeypatch):
    db_file = tmp_path / "hitl_journal.db"
    monkeypatch.setenv("SLEEP_JOURNAL_DB_PATH", str(db_file))

    async def _run():
        unconfirmed_ctx = FakeToolContext(user_id="hitl_user", confirmed=None)
        paused = await schedule_bedtime_alarm_and_dnd(
            wake_up_time_24h="06:45",
            tool_context=unconfirmed_ctx,
            enable_do_not_disturb=True,
            wind_down_minutes_before_bed=30,
        )
        assert paused["status"] == "awaiting_confirmation"
        assert len(unconfirmed_ctx.confirmation_requests) == 1

        rejected_ctx = FakeToolContext(user_id="hitl_user", confirmed=False)
        cancelled = await schedule_bedtime_alarm_and_dnd(
            wake_up_time_24h="06:45",
            tool_context=rejected_ctx,
        )
        assert cancelled["status"] == "cancelled"
        assert await SleepMemoryStore().get_bedtime_schedule(user_id="hitl_user") is None

        approved_ctx = FakeToolContext(user_id="hitl_user", confirmed=True)
        executed = await schedule_bedtime_alarm_and_dnd(
            wake_up_time_24h="06:45",
            tool_context=approved_ctx,
            enable_do_not_disturb=True,
            wind_down_minutes_before_bed=45,
        )
        assert executed["status"] == "executed"
        saved = await SleepMemoryStore().get_bedtime_schedule(user_id="hitl_user")
        assert saved is not None and saved["wake_up_time_24h"] == "06:45"

        purge_pause = await purge_sleep_journal_records(
            tool_context=FakeToolContext(user_id="hitl_user", confirmed=None)
        )
        assert purge_pause["status"] == "awaiting_confirmation"

        purge_ok = await purge_sleep_journal_records(
            tool_context=FakeToolContext(user_id="hitl_user", confirmed=True)
        )
        assert purge_ok["status"] == "executed"
        assert await SleepMemoryStore().get_bedtime_schedule(user_id="hitl_user") is None

    asyncio.run(_run())
