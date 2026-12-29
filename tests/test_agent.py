"""Architecture, 3-track orchestration, ADK App config, and FastAPI smoke tests."""

from __future__ import annotations

from fastapi.testclient import TestClient
from google.adk.agents import SequentialAgent
from google.adk.apps import App
from google.adk.tools import FunctionTool

import main
from sleep_helper import agent as sleep_helper_agent
from sleep_helper.schemas import SleepBroadcastPlan


def test_multi_agent_hierarchy_and_strategic_model_routing():
    coordinator = sleep_helper_agent.root_agent
    assert coordinator.name == "sleep_coach_coordinator"
    assert len(coordinator.sub_agents) == 4

    sub_by_name = {a.name: a for a in coordinator.sub_agents}
    assert isinstance(sub_by_name["news_broadcast_pipeline"], SequentialAgent)
    assert isinstance(sub_by_name["custom_vocal_topic_pipeline"], SequentialAgent)

    news_steps = sub_by_name["news_broadcast_pipeline"].sub_agents
    assert [s.name for s in news_steps] == [
        "calm_news_researcher",
        "news_broadcast_planner",
        "news_audio_producer",
    ]
    assert news_steps[1].output_schema is SleepBroadcastPlan
    assert news_steps[1].output_key == "news_broadcast_plan"

    topic_steps = sub_by_name["custom_vocal_topic_pipeline"].sub_agents
    assert [s.name for s in topic_steps] == [
        "vocal_topic_curriculum_planner",
        "vocal_topic_audio_producer",
    ]
    assert topic_steps[0].output_schema is SleepBroadcastPlan
    assert topic_steps[0].output_key == "topic_broadcast_plan"

    # Strategic model routing: distinct tiers across coordinator, planners, and fast producers
    assert coordinator.model != news_steps[1].model
    assert news_steps[1].model == topic_steps[0].model
    assert news_steps[1].model != news_steps[2].model
    assert news_steps[2].model == topic_steps[1].model


def test_adk_app_compaction_caching_resumability_and_plugins():
    adk_app = sleep_helper_agent.app
    assert isinstance(adk_app, App)
    assert adk_app.name == "sleep_helper"
    assert adk_app.events_compaction_config is not None
    assert adk_app.events_compaction_config.compaction_interval >= 1
    assert adk_app.events_compaction_config.token_threshold >= 1000
    assert adk_app.context_cache_config is not None
    assert adk_app.resumability_config is not None
    assert adk_app.resumability_config.is_resumable is True

    plugin_names = {p.name for p in adk_app.plugins}
    assert plugin_names == {
        "sleep_observability_and_memory",
        "sleep_safety_and_self_eval",
    }


def test_tool_declarations_and_hitl_confirmation_flags():
    expected_params = {
        "fetch_calm_news_briefing": {"category", "focus", "max_stories"},
        "produce_loopable_sleep_broadcast_audio": {
            "title",
            "track",
            "chapter_scripts",
            "chapter_titles",
            "target_duration_minutes",
            "chapters_to_synthesize",
            "loop_all_night",
            "loop_repeats_in_wav",
            "voice_name",
            "style",
        },
        "synthesize_sleep_narration_audio": {"script", "title", "voice_name", "style"},
        "create_guided_breathing_audio_cues": {"pattern", "cycles", "loop_all_night"},
        "create_ambient_sleep_soundscape": {
            "preset",
            "duration_seconds",
            "mode",
            "music_prompt",
            "loop_all_night",
        },
        "record_sleep_checkin_entry": {
            "wake_reason",
            "restlessness_score",
            "notes",
            "preferred_voice",
            "preferred_pace",
            "preferred_track",
            "loop_all_night",
        },
        "retrieve_sleep_history_and_preferences": {"limit"},
        "schedule_bedtime_alarm_and_dnd": {
            "wake_up_time_24h",
            "enable_do_not_disturb",
            "wind_down_minutes_before_bed",
        },
        "purge_sleep_journal_records": {"reason"},
    }

    hitl_tools = {"schedule_bedtime_alarm_and_dnd", "purge_sleep_journal_records"}
    seen: set[str] = set()

    def _collect_tools(agent):
        for tool in getattr(agent, "tools", []) or []:
            ft = tool if isinstance(tool, FunctionTool) else FunctionTool(tool)
            decl = ft._get_declaration()
            props = (decl.parameters_json_schema or {}).get("properties", {})
            assert "tool_context" not in props
            assert set(props.keys()) == expected_params[decl.name]
            if decl.name in hitl_tools:
                assert ft._require_confirmation is True
            seen.add(decl.name)
        for sub in getattr(agent, "sub_agents", []) or []:
            _collect_tools(sub)

    _collect_tools(sleep_helper_agent.root_agent)
    assert seen == set(expected_params.keys())


def test_fastapi_healthz_and_list_apps():
    client = TestClient(main.app)

    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "agent": "sleep_helper"}

    apps = client.get("/list-apps")
    assert apps.status_code == 200
    assert "sleep_helper" in apps.json()
