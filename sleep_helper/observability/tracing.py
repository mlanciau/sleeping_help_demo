"""OpenTelemetry distributed tracing setup for Sleep Helper."""

from __future__ import annotations

import os

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
)
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

SERVICE_NAME = "sleep-helper-adk-agent"
_TRACING_CONFIGURED = False
_IN_MEMORY_EXPORTER: InMemorySpanExporter | None = None


def configure_tracing(*, enable_in_memory_exporter: bool = False) -> trace.Tracer:
    """Initialize OpenTelemetry TracerProvider once and return the agent tracer.

    Supports:
    - Google Cloud Trace (`OTEL_EXPORT_TO_CLOUD=true` with `opentelemetry-exporter-gcp-trace`)
    - Console span export (`OTEL_CONSOLE_EXPORT=true`) for local debugging
    - In-memory span collection (`enable_in_memory_exporter=True`) for unit/eval verification
    """
    global _TRACING_CONFIGURED, _IN_MEMORY_EXPORTER

    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        resource = Resource.create({"service.name": SERVICE_NAME})
        provider = TracerProvider(resource=resource)
        trace.set_tracer_provider(provider)

    if not _TRACING_CONFIGURED:
        if os.getenv("OTEL_EXPORT_TO_CLOUD", "false").strip().lower() in {"1", "true", "yes"}:
            try:
                from opentelemetry.exporter.cloud_trace import (  # type: ignore[import-untyped]
                    CloudTraceSpanExporter,
                )

                provider.add_span_processor(BatchSpanProcessor(CloudTraceSpanExporter()))
            except ImportError:
                pass

        if os.getenv("OTEL_CONSOLE_EXPORT", "false").strip().lower() in {"1", "true", "yes"}:
            provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))

        _TRACING_CONFIGURED = True

    if enable_in_memory_exporter and _IN_MEMORY_EXPORTER is None:
        _IN_MEMORY_EXPORTER = InMemorySpanExporter()
        provider.add_span_processor(SimpleSpanProcessor(_IN_MEMORY_EXPORTER))

    return trace.get_tracer(SERVICE_NAME)


def get_tracer() -> trace.Tracer:
    """Return the configured OpenTelemetry tracer."""
    return configure_tracing()


def get_in_memory_exporter() -> InMemorySpanExporter:
    """Enable and return the in-memory span exporter for test/evaluation assertions."""
    configure_tracing(enable_in_memory_exporter=True)
    assert _IN_MEMORY_EXPORTER is not None
    return _IN_MEMORY_EXPORTER


def get_current_trace_context() -> dict[str, str | None]:
    """Return active OpenTelemetry trace_id and span_id formatted as hex strings."""
    span = trace.get_current_span()
    ctx = span.get_span_context() if span else None
    if ctx and ctx.is_valid:
        return {
            "trace_id": format(ctx.trace_id, "032x"),
            "span_id": format(ctx.span_id, "016x"),
        }
    return {"trace_id": None, "span_id": None}
