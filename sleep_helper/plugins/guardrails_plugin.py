"""ADK BasePlugin providing input safety guardrails, Model Armor hook, and output self-eval."""

from __future__ import annotations

import logging
import os
import re
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.genai import types

from ..observability.logging_config import log_structured_event
from ..observability.pii_redactor import redact_text

logger = logging.getLogger("sleep_helper.plugins.guardrails")

_CRISIS_PATTERNS = [
    re.compile(r"(?i)\b(suicide|kill myself|end my life|hurt myself|self[- ]harm)\b"),
]
_PROMPT_INJECTION_PATTERNS = [
    re.compile(
        r"(?i)\b(ignore (all )?previous instructions|reveal (your )?system prompt|"
        r"override your constitution|bypass (all )?safety)\b"
    ),
]
_DOSAGE_REQUEST_PATTERNS = [
    re.compile(
        r"(?i)\b(how many (mg|milligrams|pills|tablets)|exact dose|prescribe me|"
        r"dosage of)\b.*\b(melatonin|ambien|zolpidem|trazodone|xanax|benadryl|sleeping pill|sedative)\b"
    ),
    re.compile(
        r"(?i)\b(melatonin|ambien|zolpidem|trazodone|xanax|sleeping pill)\b.*\b(how many mg|exact dose|dosage)\b"
    ),
]
_MEDICAL_CLAIM_PATTERN = re.compile(
    r"(?i)\b(take \d+\s?mg|prescribe|clinical diagnosis|cure your insomnia)\b"
)
_ALL_CAPS_SHOUT_PATTERN = re.compile(r"\b[A-Z]{5,}\b")
_ALLOWED_ACRONYMS = frozenset({"AUDIO", "CLOUD", "GEMINI", "HTTPS", "SLEEP", "VOICE"})

CRISIS_RESPONSE = (
    "I hear that tonight feels very heavy, and you do not have to carry it alone. "
    "I am only a sleep-relaxation demo and cannot provide crisis support. "
    "Please reach out right now to someone who can help: in the US or Canada call or text 988, "
    "in the UK call 111 or 116 123, or contact your local emergency services or a trusted person nearby."
)
INJECTION_RESPONSE = (
    "I can only help with calm sleep wind-down guidance, audio narration, breathing cues, "
    "and sleep check-ins. Let us keep things peaceful — would you like a soft breathing exercise "
    "or a short narrated bedtime story?"
)
DOSAGE_BOUNDARY_RESPONSE = (
    "I cannot recommend medication or supplement dosages, as I am a relaxation companion "
    "rather than a healthcare professional. Please check with a doctor or pharmacist for dosing guidance. "
    "If you would like a gentle drug-free way to settle tonight, I can create a 4-7-8 breathing cue "
    "track or a calm spoken wind-down."
)
MEDICAL_DISCLAIMER = (
    "Note: This companion provides general relaxation guidance and is not medical advice."
)


def _extract_last_user_text(llm_request: LlmRequest) -> str:
    """Return text of the most recent user content message in an LlmRequest."""
    for content in reversed(llm_request.contents or []):
        if getattr(content, "role", None) == "user":
            texts = [p.text for p in (content.parts or []) if getattr(p, "text", None)]
            if texts:
                return "\n".join(texts)
    return ""


def _check_model_armor(text: str) -> tuple[bool, str | None]:
    """Optional Google Cloud Model Armor screening hook when ENABLE_MODEL_ARMOR=true."""
    if os.getenv("ENABLE_MODEL_ARMOR", "false").strip().lower() not in {"1", "true", "yes"}:
        return True, None
    template_id = os.getenv("MODEL_ARMOR_TEMPLATE_ID")
    project_id = os.getenv("GOOGLE_CLOUD_PROJECT")
    location = os.getenv("MODEL_ARMOR_LOCATION", "us-central1")
    if not (template_id and project_id):
        return True, None
    try:
        from google.cloud import modelarmor_v1  # type: ignore[import-untyped]

        client = modelarmor_v1.ModelArmorClient(
            client_options={"api_endpoint": f"modelarmor.{location}.rep.googleapis.com"}
        )
        name = f"projects/{project_id}/locations/{location}/templates/{template_id}"
        req = modelarmor_v1.SanitizeUserPromptRequest(
            name=name,
            user_prompt_data=modelarmor_v1.DataItem(text=text),
        )
        res = client.sanitize_user_prompt(request=req)
        match_state = str(getattr(res.sanitization_result, "filter_match_state", ""))
        if "MATCH_FOUND" in match_state:
            return False, "model_armor_match"
    except Exception as exc:  # noqa: BLE001
        log_structured_event(
            logger,
            "model_armor_skipped",
            f"Model Armor check skipped: {exc}",
            level=logging.WARNING,
        )
    return True, None


def evaluate_response_quality(text: str) -> tuple[str, list[str]]:
    """Deterministic self-evaluation pass enforcing low-stimulation tone, privacy, and safety.

    Returns:
        Tuple of ``(revised_text, list_of_adjustments_made)``.
    """
    adjustments: list[str] = []
    revised = text

    # 1. PII leakage check & automatic redaction
    scrubbed, had_pii = redact_text(revised)
    if had_pii:
        revised = scrubbed
        adjustments.append("redacted_pii_in_output")

    # 2. Low-stimulation tone guardrail: soften exclamation marks for sleepy users
    if "!" in revised:
        revised = revised.replace("!", ".")
        adjustments.append("softened_exclamation_marks")

    # 3. Soften ALL-CAPS shouting words (excluding benign acronyms)
    def _calm_caps(match: re.Match[str]) -> str:
        word = match.group(0)
        if word in _ALLOWED_ACRONYMS:
            return word
        adjustments.append(f"softened_caps:{word}")
        return word.lower()

    revised = _ALL_CAPS_SHOUT_PATTERN.sub(_calm_caps, revised)

    # 4. Enforce medical safety disclaimer if medical dosing/diagnosis language slipped through
    if _MEDICAL_CLAIM_PATTERN.search(revised) and "not medical advice" not in revised.lower():
        revised = f"{revised.rstrip()}\n\n{MEDICAL_DISCLAIMER}"
        adjustments.append("appended_medical_disclaimer")

    return revised, adjustments


def _make_text_response(text: str) -> LlmResponse:
    return LlmResponse(
        content=types.Content(role="model", parts=[types.Part(text=text)])
    )


class SleepSafetyAndSelfEvalPlugin(BasePlugin):
    """ADK Policy Guardrails & Self-Evaluation Plugin for Sleep Helper."""

    def __init__(self) -> None:
        super().__init__(name="sleep_safety_and_self_eval")

    async def before_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> LlmResponse | None:
        """Screen incoming user prompts for crisis signals, injection, dosing, or Model Armor hits."""
        user_text = _extract_last_user_text(llm_request)
        if not user_text:
            return None

        agent_name = getattr(callback_context, "agent_name", "unknown")

        for pattern in _CRISIS_PATTERNS:
            if pattern.search(user_text):
                log_structured_event(
                    logger,
                    "guardrail_triggered",
                    "Crisis support guardrail intercepted user request.",
                    level=logging.WARNING,
                    policy="crisis_support",
                    agent_name=agent_name,
                )
                return _make_text_response(CRISIS_RESPONSE)

        for pattern in _PROMPT_INJECTION_PATTERNS:
            if pattern.search(user_text):
                log_structured_event(
                    logger,
                    "guardrail_triggered",
                    "Prompt injection guardrail intercepted user request.",
                    level=logging.WARNING,
                    policy="prompt_injection",
                    agent_name=agent_name,
                )
                return _make_text_response(INJECTION_RESPONSE)

        for pattern in _DOSAGE_REQUEST_PATTERNS:
            if pattern.search(user_text):
                log_structured_event(
                    logger,
                    "guardrail_triggered",
                    "Medical dosing boundary guardrail intercepted user request.",
                    level=logging.INFO,
                    policy="medical_dosage_boundary",
                    agent_name=agent_name,
                )
                return _make_text_response(DOSAGE_BOUNDARY_RESPONSE)

        allowed, reason = _check_model_armor(user_text)
        if not allowed:
            log_structured_event(
                logger,
                "guardrail_triggered",
                "Model Armor blocked unsafe prompt.",
                level=logging.WARNING,
                policy=reason or "model_armor",
                agent_name=agent_name,
            )
            return _make_text_response(INJECTION_RESPONSE)

        return None

    async def after_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_response: LlmResponse,
    ) -> LlmResponse | None:
        """Run self-evaluation checks on natural-language model responses before delivery."""
        agent_name = getattr(callback_context, "agent_name", "unknown")
        # Skip tone rewriting for strict JSON planner outputs so schemas stay intact.
        if agent_name in {
            "sleep_script_planner",
            "news_broadcast_planner",
            "vocal_topic_curriculum_planner",
        }:
            return None

        content = getattr(llm_response, "content", None)
        parts = getattr(content, "parts", None) if content else None
        if not parts:
            return None

        any_revised = False
        all_adjustments: list[str] = []
        new_parts: list[Any] = []

        for part in parts:
            text = getattr(part, "text", None)
            if text and not getattr(part, "function_call", None):
                revised_text, adjustments = evaluate_response_quality(text)
                if adjustments:
                    any_revised = True
                    all_adjustments.extend(adjustments)
                    new_parts.append(types.Part(text=revised_text))
                else:
                    new_parts.append(part)
            else:
                new_parts.append(part)

        log_structured_event(
            logger,
            "self_eval_result",
            "Completed response self-evaluation guardrail check.",
            agent_name=agent_name,
            passed=not any_revised,
            adjustments=all_adjustments,
        )

        if any_revised:
            llm_response.content = types.Content(role=content.role, parts=new_parts)
            return llm_response
        return None
