"""Multi-agent ADK application definition for Sleep Helper.

Offers 3 vocal ~1-hour sleep tracks (all loopable continuously all night):
1. ~1-Hour Calm World News Summary (Search-grounded SequentialAgent pipeline)
2. ~1-Hour Latest AI News Summary (Search-grounded SequentialAgent pipeline)
3. ~1-Hour Custom Vocal Topic (e.g., voice-only Mandarin Chinese class SequentialAgent pipeline)

Plus breathing audio cues, ambient soundscapes, persistent SQLite + async memory
consolidation, HITL confirmation hooks, ADK App compaction/caching/resumability,
policy guardrails/self-eval, structured JSON logs, Intent-vs-Outcome capture,
PII redaction, and OpenTelemetry tracing.
"""

from __future__ import annotations

from google.adk.agents import LlmAgent, SequentialAgent
from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps import App
from google.adk.apps.app import EventsCompactionConfig, ResumabilityConfig
from google.adk.tools import FunctionTool

from .config import (
    COMPACTION_EVENT_RETENTION,
    COMPACTION_INTERVAL,
    COMPACTION_OVERLAP,
    COMPACTION_TOKEN_THRESHOLD,
    MODELS,
)
from .plugins import ObservabilityAndMemoryPlugin, SleepSafetyAndSelfEvalPlugin
from .prompts import (
    BREATHING_AND_SOUNDSCAPE_INSTRUCTION,
    COORDINATOR_INSTRUCTION,
    JOURNAL_AND_ROUTINE_INSTRUCTION,
    NEWS_AUDIO_PRODUCER_INSTRUCTION,
    NEWS_BROADCAST_PLANNER_INSTRUCTION,
    NEWS_RESEARCHER_INSTRUCTION,
    VOCAL_TOPIC_AUDIO_PRODUCER_INSTRUCTION,
    VOCAL_TOPIC_PLANNER_INSTRUCTION,
)
from .schemas import SleepBroadcastPlan
from .tools import (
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

# ---------------------------------------------------------------------------
# 1. Track 1 & 2 Pipeline: ~1h Calm World News OR Latest AI News (Loopable)
# ---------------------------------------------------------------------------

calm_news_researcher = LlmAgent(
    name="calm_news_researcher",
    model=MODELS.coordinator,  # Strategic routing: balanced model for Search-grounded curation
    description="Fetches low-arousal World News or latest AI News briefings via Google Search grounding.",
    instruction=NEWS_RESEARCHER_INSTRUCTION,
    tools=[fetch_calm_news_briefing],
    output_key="news_briefing",
)

news_broadcast_planner = LlmAgent(
    name="news_broadcast_planner",
    model=MODELS.planner,  # Strategic routing: high-reasoning model for ~1h chaptered planning
    description="Transforms grounded news into a structured ~60-minute SleepBroadcastPlan JSON.",
    instruction=NEWS_BROADCAST_PLANNER_INSTRUCTION,
    output_schema=SleepBroadcastPlan,
    output_key="news_broadcast_plan",
)

news_audio_producer = LlmAgent(
    name="news_audio_producer",
    model=MODELS.fast_tool,  # Strategic routing: fast low-latency model for tool invocation
    description="Synthesizes seamless-loop WAV + overnight HTML loop player artifacts for news tracks.",
    instruction=NEWS_AUDIO_PRODUCER_INSTRUCTION,
    tools=[
        produce_loopable_sleep_broadcast_audio,
        create_ambient_sleep_soundscape,
    ],
)

news_broadcast_pipeline = SequentialAgent(
    name="news_broadcast_pipeline",
    description=(
        "Three-stage sequential pipeline for Option 1 (~1h Calm World News Summary) and "
        "Option 2 (~1h Latest AI News Summary) with seamless all-night looping playback."
    ),
    sub_agents=[calm_news_researcher, news_broadcast_planner, news_audio_producer],
)

# ---------------------------------------------------------------------------
# 2. Track 3 Pipeline: ~1h Custom Vocal Topic (e.g., Spoken Mandarin Chinese Class)
# ---------------------------------------------------------------------------

vocal_topic_curriculum_planner = LlmAgent(
    name="vocal_topic_curriculum_planner",
    model=MODELS.planner,  # Strategic routing: high-reasoning model for voice-only ~1h curriculum
    description=(
        "Designs a voice-only ~60-minute SleepBroadcastPlan on any custom topic "
        "(such as a gentle spoken Mandarin Chinese lesson, history, or astronomy)."
    ),
    instruction=VOCAL_TOPIC_PLANNER_INSTRUCTION,
    output_schema=SleepBroadcastPlan,
    output_key="topic_broadcast_plan",
)

vocal_topic_audio_producer = LlmAgent(
    name="vocal_topic_audio_producer",
    model=MODELS.fast_tool,  # Strategic routing: fast model for multilingual TTS synthesis
    description="Synthesizes seamless-loop WAV + overnight HTML loop player for custom vocal topics.",
    instruction=VOCAL_TOPIC_AUDIO_PRODUCER_INSTRUCTION,
    tools=[
        produce_loopable_sleep_broadcast_audio,
        synthesize_sleep_narration_audio,
    ],
)

custom_vocal_topic_pipeline = SequentialAgent(
    name="custom_vocal_topic_pipeline",
    description=(
        "Two-stage sequential pipeline for Option 3 (~1h Custom Vocal Topic, e.g., spoken "
        "Mandarin Chinese bedtime class) with seamless all-night looping playback."
    ),
    sub_agents=[vocal_topic_curriculum_planner, vocal_topic_audio_producer],
)

# ---------------------------------------------------------------------------
# 3. Fast Breathing Cue & Ambient Soundscape Specialist
# ---------------------------------------------------------------------------

breathing_and_soundscape_specialist = LlmAgent(
    name="breathing_and_soundscape_specialist",
    model=MODELS.fast_tool,
    description=(
        "Creates loopable breathing-pacer audio cues (4-7-8, box, 4-6) and "
        "calming ambient sleep soundscapes (brown noise, ocean waves, warm hum, or Lyria)."
    ),
    instruction=BREATHING_AND_SOUNDSCAPE_INSTRUCTION,
    tools=[
        create_guided_breathing_audio_cues,
        create_ambient_sleep_soundscape,
    ],
)

# ---------------------------------------------------------------------------
# 4. Persistent Sleep Journal & HITL Bedtime Routine Specialist
# ---------------------------------------------------------------------------

sleep_journal_and_routine_specialist = LlmAgent(
    name="sleep_journal_and_routine_specialist",
    model=MODELS.fast_tool,
    description=(
        "Persists PII-redacted sleep check-ins and track preferences, recalls consolidated "
        "sleep memory, and manages HITL-confirmed bedtime schedules and journal deletion."
    ),
    instruction=JOURNAL_AND_ROUTINE_INSTRUCTION,
    tools=[
        record_sleep_checkin_entry,
        retrieve_sleep_history_and_preferences,
        FunctionTool(schedule_bedtime_alarm_and_dnd, require_confirmation=True),
        FunctionTool(purge_sleep_journal_records, require_confirmation=True),
    ],
)

# ---------------------------------------------------------------------------
# 5. Root Coordinator Agent
# ---------------------------------------------------------------------------

root_agent = LlmAgent(
    name="sleep_coach_coordinator",
    model=MODELS.coordinator,
    description=(
        "Luna, a calm overnight audio companion offering 3 ~1-hour loopable vocal tracks "
        "(World News, Latest AI News, or Custom Vocal Topics like a Mandarin Chinese class), "
        "plus breathing cues, ambient soundscapes, persistent journaling, and HITL routines."
    ),
    instruction=COORDINATOR_INSTRUCTION,
    sub_agents=[
        news_broadcast_pipeline,
        custom_vocal_topic_pipeline,
        breathing_and_soundscape_specialist,
        sleep_journal_and_routine_specialist,
    ],
)

# ---------------------------------------------------------------------------
# 6. ADK App Configuration (Compaction, Caching, Resumability & Plugins)
# ---------------------------------------------------------------------------

app = App(
    name="sleep_helper",
    root_agent=root_agent,
    plugins=[
        ObservabilityAndMemoryPlugin(),
        SleepSafetyAndSelfEvalPlugin(),
    ],
    events_compaction_config=EventsCompactionConfig(
        compaction_interval=COMPACTION_INTERVAL,
        overlap_size=COMPACTION_OVERLAP,
        token_threshold=COMPACTION_TOKEN_THRESHOLD,
        event_retention_size=COMPACTION_EVENT_RETENTION,
    ),
    context_cache_config=ContextCacheConfig(
        min_tokens=2048,
        ttl_seconds=1800,
        cache_intervals=10,
    ),
    resumability_config=ResumabilityConfig(is_resumable=True),
)
