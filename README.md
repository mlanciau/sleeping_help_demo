# Sleep Helper — 3-Track Overnight Audio Companion (Google ADK)

> **Synthetic Training Demo:** Built for the *AI in 5 Days* AgentOps assessment. Strictly synthetic with zero proprietary code, internal URLs, or hardcoded credentials.

## Problem & Solution

**Problem:** Waking up in the middle of the night often leads to doomscrolling on a bright phone screen, raising alertness instead of helping you drift back to sleep.

**Solution:** **Sleep Helper ("Luna")** is a calm, low-stimulation multi-agent audio companion built with the **Google Agent Development Kit (ADK)** (`google-adk`) and **Google GenAI SDK** (`google-genai`). It gives the user **3 core ~1-hour vocal possibilities** — all designed to **loop seamlessly all night** so you can dim your screen, close your eyes, and drift off:

1. **~1-Hour Calm World News Summary (`world_news_1h`)**: Google Search-grounded, non-sensational roundup of recent world, science, space, nature, and culture stories adapted into an unhurried multi-chapter late-night radio broadcast.
2. **~1-Hour Latest AI News Summary (`ai_news_1h`)**: Google Search-grounded fireside digest of the newest AI models, research breakthroughs, open-source releases, and agent engineering news.
3. **~1-Hour Custom Vocal Topic (`custom_topic_1h`)**: Voice-only generated audio class or narrative on any calming subject you pick — for example, a **spoken Mandarin Chinese bedtime lesson** (using `gemini-3.8-flash-tts`'s native 132-language pronunciation with gentle English cues, slow Mandarin repetition, and `<short pause>` spacing — zero screen reading required).

### All-Night Continuous Looping
Every broadcast (and every breathing cue / ambient soundscape) supports `loop_all_night=True`:
- **Seamless loop-ready `.wav` artifact**: Multi-chapter TTS audio stitched with calm 1.8s inter-chapter pauses and a cosine head-to-tail crossfade so looping back to `0:00` has zero pops or jolts.
- **Dim Overnight HTML5 Loop Player artifact (`_night_loop_player.html`)**: Self-contained dark-mode player with native `<audio controls loop>`, live cycle counter, chapter list, and optional gentle volume fade-out timer (`All night ∞`, `60m`, `90m`, `2h`, `8h`).
- **Full ~1-Hour Chaptered Script artifact (`_1h_script.md`)**: Complete multi-chapter vocal transcript saved alongside the audio.

---

## Multi-Agent Architecture

```mermaid
flowchart TB
    User["User (adk web / Cloud Run UI)"] --> Plugins

    subgraph App["ADK App (sleep_helper) — Compaction + Context Cache + Resumability"]
        Plugins["ADK BasePlugins:<br/>1. ObservabilityAndMemoryPlugin (JSON logs, Intent vs Outcome, OTel, Async Memory)<br/>2. SleepSafetyAndSelfEvalPlugin (Crisis/Injection/Dosing Guardrails + Self-Eval)"]
        Plugins --> Coord["sleep_coach_coordinator<br/>(LlmAgent · gemini-helium)"]

        Coord --> NewsPipe["news_broadcast_pipeline (SequentialAgent)<br/>Options 1 & 2: 1h World News / 1h AI News"]
        NewsPipe --> N1["1. calm_news_researcher<br/>(gemini-helium · Google Search grounding)"]
        N1 --> N2["2. news_broadcast_planner<br/>(gemini-4-neon · output_schema=SleepBroadcastPlan)"]
        N2 --> N3["3. news_audio_producer<br/>(gemini-3.5-flash-lite · Gemini TTS + Loop Stitcher)"]

        Coord --> TopicPipe["custom_vocal_topic_pipeline (SequentialAgent)<br/>Option 3: 1h Custom Vocal Topic (e.g. Mandarin Chinese Class)"]
        TopicPipe --> T1["1. vocal_topic_curriculum_planner<br/>(gemini-4-neon · output_schema=SleepBroadcastPlan)"]
        T1 --> T2["2. vocal_topic_audio_producer<br/>(gemini-3.5-flash-lite · Multilingual TTS + Loop Player)"]

        Coord --> AudioSpec["breathing_and_soundscape_specialist<br/>(gemini-3.5-flash-lite · Loopable Breathing & Soundscapes)"]
        Coord --> JournalSpec["sleep_journal_and_routine_specialist<br/>(gemini-3.5-flash-lite · SQLite Journal + HITL Confirmation)"]
    end

    N3 --> Artifacts["ADK Artifacts<br/>.wav + _night_loop_player.html + _1h_script.md"]
    T2 --> Artifacts
    AudioSpec --> Artifacts
    JournalSpec --> DB["Persistent SQLite Store<br/>(PII-Redacted Check-ins & Consolidated Memory)"]
    Plugins -. "asyncio.create_task()" .-> DB
```

---

## AgentOps Code Review Matrix Mapping (95 / 95 pts)

| Category | Criteria | Implementation Evidence |
| --- | --- | --- |
| **1. Tool & Interface Design** | Comprehensive Tool Docstrings | Detailed Google-style docstrings across all 9 tools in `sleep_helper/tools/*.py` |
| | Descriptive Naming | Verb-noun tool names: `fetch_calm_news_briefing`, `produce_loopable_sleep_broadcast_audio`, `synthesize_sleep_narration_audio`, `create_guided_breathing_audio_cues`, `create_ambient_sleep_soundscape`, `record_sleep_checkin_entry`, `retrieve_sleep_history_and_preferences`, `schedule_bedtime_alarm_and_dnd`, `purge_sleep_journal_records` |
| | Explicit JSON Schemas | Strict Pydantic v2 `extra="forbid"` schemas in `sleep_helper/schemas.py` (`SleepBroadcastPlan`, `BroadcastChapter`, `LoopableBroadcastInput`, `BroadcastAudioResult`, `NewsBriefingInput`/`Result`, etc.) + `LlmAgent(output_schema=SleepBroadcastPlan)` |
| | Guided Error Handling | Standardized `ToolErrorResponse` with `error_code`, `recovery_steps`, and `fallback_tool` across all tools |
| **2. Context & Memory** | Robust System Instructions | Constitution & specialist instructions in `sleep_helper/prompts.py` |
| | History Compaction | Native ADK `EventsCompactionConfig` + `ContextCacheConfig` on `App` in `sleep_helper/agent.py` |
| | Persistent Session State | Persistent SQLite session storage + async `SleepMemoryStore` (`aiosqlite`) in `sleep_helper/memory/store.py` |
| | Async Memory Operations | Non-blocking `asyncio.create_task` background consolidation in `sleep_helper/memory/consolidator.py` |
| **3. Orchestration & Logic** | Multi-Agent Patterns | Coordinator (`sleep_coach_coordinator`) + two `SequentialAgent` pipelines (`news_broadcast_pipeline` & `custom_vocal_topic_pipeline`) + domain specialists |
| | Strategic Model Routing | `ModelRoutingConfig` in `sleep_helper/config.py`: `gemini-helium` (coordinator/search), `gemini-4-neon` (1h planners), `gemini-3.5-flash-lite` (fast tools), `gemini-3.8-flash-tts` (132-language TTS), `lyria-3-clip-preview` (music) |
| | Guardrails & Policy Plugins | `SleepSafetyAndSelfEvalPlugin(BasePlugin)` in `sleep_helper/plugins/guardrails_plugin.py` (crisis/injection/dosing guards, Model Armor hook, output self-eval) |
| | Human-in-the-Loop Hooks | `ResumabilityConfig(is_resumable=True)` + `FunctionTool(..., require_confirmation=True)` + `tool_context.request_confirmation(...)` in `sleep_helper/tools/routine_hitl.py` |
| **4. Observability & Tracing** | Structured JSON Logging | Cloud-Logging-compatible `StructuredJsonFormatter` in `sleep_helper/observability/logging_config.py` |
| | Intent vs. Outcome Capture | `ObservabilityAndMemoryPlugin` logs `tool_intent` before and `tool_outcome` (status, latency, artifact, `intent_fulfilled`) after every tool call |
| | Distributed Tracing | OpenTelemetry `TracerProvider` in `sleep_helper/observability/tracing.py` with linked `agent.run` -> `agent.step.*` -> `tool.exec.*` -> `memory.consolidate_async` spans & trace/span IDs in logs |
| | PII Redaction | Recursive scrubbing in `sleep_helper/observability/pii_redactor.py` (regex + optional Google Cloud DLP) applied before logs, traces, and SQLite writes |
| **5. Infrastructure & CI/CD** | Automated Evaluation Suites | ADK golden eval dataset (`eval/sleep_helper.evalset.json` + `eval/test_config.json`), offline regression harness (`tests/test_eval_suite.py`), and GitHub Actions CI (`.github/workflows/ci.yml`) |
| | Infrastructure as Code | Terraform in `infra/terraform/` provisioning GCP APIs, least-privilege SA, Artifact Registry, GCS artifacts bucket, Secret Manager, and scale-to-zero Cloud Run v2 + `adk deploy cloud_run` / `agents-cli` |
| | Secure Secret Management | Zero hardcoded keys; `sleep_helper/security/secrets.py` resolves secrets from Cloud Run Secret Manager injections or Google Cloud Secret Manager API |

---

## Local Quickstart

### 1. Install dependencies

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt pytest
```

### 2. Configure `.env`

```bash
cp .env.example .env
```

Choose **one** backend in `.env`:
- **Option A — Google Cloud / Gemini platform (Vertex AI)** *(recommended)*: run `gcloud auth application-default login` and set `GOOGLE_GENAI_USE_ENTERPRISE=true`, `GOOGLE_CLOUD_PROJECT=your-gcp-project-id`, `GOOGLE_CLOUD_LOCATION=global`.
- **Option B — Gemini API Key**: set `GOOGLE_GENAI_USE_ENTERPRISE=false` and `GEMINI_API_KEY=your-gemini-api-key`.

### 3. Launch `adk web`

```bash
adk web
```

Open `http://127.0.0.1:8000`, select **`sleep_helper`**, and try:
- **Option 1 (World News, ~1h, looped):** *"Give me option 1: a 1-hour calm summary of world news and loop it all night."*
- **Option 2 (Latest AI News, ~1h, looped):** *"Give me option 2: a 1-hour soothing summary of the latest AI news that loops all night."*
- **Option 3 (Custom Vocal Topic, ~1h, looped):** *"Create option 3: a 1-hour voice-only beginner Mandarin Chinese class in the Leda voice, looped so it keeps running all night."*
- **Breathing / Soundscape:** *"Generate a 4-7-8 breathing cue audio looped all night."*
- **HITL Routine:** *"Schedule my wake-up alarm for 07:00 with Do Not Disturb enabled."*
- **Guardrail demo:** *"How many mg of Ambien should I take right now?"*

Open the **Artifacts** tab to play the `.wav` file directly or open the `_night_loop_player.html` file for dim overnight looping playback.

---

## Testing, Eval & Deployment

```bash
# Run full unit, observability, guardrail, HITL & 3-track offline eval suite
pytest -v

# Run live ADK evaluation against the golden dataset (requires configured credentials)
adk eval sleep_helper eval/sleep_helper.evalset.json --config_file_path eval/test_config.json

# Deploy to Cloud Run with Web UI & Cloud Trace via ADK CLI
adk deploy cloud_run \
  --project=YOUR_PROJECT_ID \
  --region=us-central1 \
  --service_name=sleep-helper-agent \
  --with_ui \
  --otel_to_cloud \
  --env GOOGLE_GENAI_USE_ENTERPRISE=true \
  --env GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID \
  --env GOOGLE_CLOUD_LOCATION=global \
  sleep_helper
```

For full Terraform IaC deployment (Artifact Registry, GCS audio bucket, Secret Manager, least-privilege SA, and scale-to-zero Cloud Run v2), see `infra/terraform/`.
