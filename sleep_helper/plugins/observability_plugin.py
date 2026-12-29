"""ADK BasePlugin for structured JSON logs, Intent-vs-Outcome capture, OTel tracing & async memory."""

from __future__ import annotations

import logging
import time
from typing import Any

from google.adk.agents.base_agent import BaseAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.invocation_context import InvocationContext
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types
from opentelemetry.trace import Status, StatusCode

from ..memory import schedule_background_consolidation
from ..observability.logging_config import configure_structured_logging, log_structured_event
from ..observability.pii_redactor import redact_payload, redact_text
from ..observability.tracing import get_tracer

logger = logging.getLogger("sleep_helper.plugins.observability")


class ObservabilityAndMemoryPlugin(BasePlugin):
    """Captures OpenTelemetry spans, PII-redacted intent-vs-outcome logs, and async memory updates."""

    def __init__(self) -> None:
        super().__init__(name="sleep_observability_and_memory")
        configure_structured_logging()
        self._tracer = get_tracer()
        self._run_spans: dict[str, Any] = {}
        self._agent_spans: dict[str, Any] = {}
        self._tool_spans: dict[str, tuple[Any, float, dict[str, Any]]] = {}

    async def on_user_message_callback(
        self,
        *,
        invocation_context: InvocationContext,
        user_message: types.Content,
    ) -> types.Content | None:
        raw_texts = [p.text for p in (user_message.parts or []) if getattr(p, "text", None)]
        preview, had_pii = redact_text(" ".join(raw_texts)[:200])
        log_structured_event(
            logger,
            "user_message_received",
            "Received user message.",
            invocation_id=invocation_context.invocation_id,
            session_id=getattr(invocation_context.session, "id", None),
            message_preview=preview,
            pii_scrubbed=had_pii,
        )
        return None

    async def before_run_callback(
        self, *, invocation_context: InvocationContext
    ) -> types.Content | None:
        inv_id = invocation_context.invocation_id
        span = self._tracer.start_span(
            "agent.run",
            attributes={
                "sleep_helper.invocation_id": inv_id,
                "sleep_helper.session_id": str(getattr(invocation_context.session, "id", "")),
                "sleep_helper.user_id": str(getattr(invocation_context.session, "user_id", "")),
            },
        )
        self._run_spans[inv_id] = span
        return None

    async def after_run_callback(
        self, *, invocation_context: InvocationContext
    ) -> None:
        inv_id = invocation_context.invocation_id
        session = getattr(invocation_context, "session", None)
        if session is not None:
            user_id = str(getattr(session, "user_id", "local_user"))
            state_snapshot = dict(getattr(session, "state", {}) or {})
            if state_snapshot:
                schedule_background_consolidation(
                    user_id=user_id,
                    session_state=state_snapshot,
                )

        span = self._run_spans.pop(inv_id, None)
        if span is not None:
            span.set_status(Status(StatusCode.OK))
            span.end()

    async def before_agent_callback(
        self, *, agent: BaseAgent, callback_context: CallbackContext
    ) -> types.Content | None:
        inv_id = getattr(callback_context, "invocation_id", "default")
        key = f"{inv_id}:{agent.name}"
        span = self._tracer.start_span(
            f"agent.step.{agent.name}",
            attributes={
                "sleep_helper.agent_name": agent.name,
                "sleep_helper.invocation_id": str(inv_id),
            },
        )
        self._agent_spans[key] = span
        log_structured_event(
            logger,
            "agent_started",
            f"Entering agent '{agent.name}'.",
            agent_name=agent.name,
            invocation_id=str(inv_id),
        )
        return None

    async def after_agent_callback(
        self, *, agent: BaseAgent, callback_context: CallbackContext
    ) -> types.Content | None:
        inv_id = getattr(callback_context, "invocation_id", "default")
        key = f"{inv_id}:{agent.name}"
        span = self._agent_spans.pop(key, None)
        if span is not None:
            span.set_status(Status(StatusCode.OK))
            span.end()
        log_structured_event(
            logger,
            "agent_completed",
            f"Completed agent '{agent.name}'.",
            agent_name=agent.name,
            invocation_id=str(inv_id),
        )
        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        """Record the agent's INTENDED tool action before execution."""
        call_key = f"{id(tool_context)}:{tool.name}"
        redacted_args = redact_payload(tool_args)
        agent_name = getattr(tool_context, "agent_name", "unknown")

        span = self._tracer.start_span(
            f"tool.exec.{tool.name}",
            attributes={
                "sleep_helper.tool_name": tool.name,
                "sleep_helper.agent_name": str(agent_name),
            },
        )
        self._tool_spans[call_key] = (span, time.perf_counter(), redacted_args)

        log_structured_event(
            logger,
            "tool_intent",
            f"Agent intends to execute tool '{tool.name}'.",
            agent_name=str(agent_name),
            tool_name=tool.name,
            intended_args=redacted_args,
        )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Record the ACTUAL outcome after tool execution alongside original intent."""
        call_key = f"{id(tool_context)}:{tool.name}"
        entry = self._tool_spans.pop(call_key, None)
        latency_ms = 0.0
        intended_args = redact_payload(tool_args)
        if entry is not None:
            span, started_at, intended_args = entry
            latency_ms = round((time.perf_counter() - started_at) * 1000.0, 2)
            outcome_status = str(result.get("status", "unknown")) if isinstance(result, dict) else "ok"
            span.set_attribute("sleep_helper.outcome_status", outcome_status)
            span.set_attribute("sleep_helper.latency_ms", latency_ms)
            if outcome_status == "error":
                span.set_status(Status(StatusCode.ERROR, str(result.get("error_code", "tool_error"))))
            else:
                span.set_status(Status(StatusCode.OK))
            span.end()
        else:
            outcome_status = str(result.get("status", "unknown")) if isinstance(result, dict) else "ok"

        agent_name = getattr(tool_context, "agent_name", "unknown")
        log_structured_event(
            logger,
            "tool_outcome",
            f"Tool '{tool.name}' completed with status '{outcome_status}'.",
            agent_name=str(agent_name),
            tool_name=tool.name,
            intended_args=intended_args,
            outcome_status=outcome_status,
            intent_fulfilled=outcome_status in {"success", "fallback_success", "recorded", "executed", "updated"},
            latency_ms=latency_ms,
            artifact_filename=result.get("filename") if isinstance(result, dict) else None,
            error_code=result.get("error_code") if isinstance(result, dict) else None,
        )
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        error: Exception,
    ) -> dict[str, Any] | None:
        """Capture unexpected tool exceptions cleanly as structured outcome events."""
        call_key = f"{id(tool_context)}:{tool.name}"
        entry = self._tool_spans.pop(call_key, None)
        latency_ms = 0.0
        if entry is not None:
            span, started_at, _ = entry
            latency_ms = round((time.perf_counter() - started_at) * 1000.0, 2)
            span.record_exception(error)
            span.set_status(Status(StatusCode.ERROR, str(error)))
            span.end()

        log_structured_event(
            logger,
            "tool_outcome",
            f"Tool '{tool.name}' raised an unhandled exception: {error}",
            level=logging.ERROR,
            tool_name=tool.name,
            intended_args=redact_payload(tool_args),
            outcome_status="exception",
            intent_fulfilled=False,
            latency_ms=latency_ms,
        )
        return None
