"""OpenTelemetry distributed tracing setup.

ADK natively emits OpenTelemetry spans (`invocation`, `invoke_agent`,
`call_llm`, `execute_tool`). We register a TracerProvider so those spans – and
our own `schronalert.*` spans from the runtime and telemetry plugin – share one
trace per user request, exported to:
  * Google Cloud Trace (`ENABLE_CLOUD_TRACE=true`, via OTLP exporter for GCP), or
  * any OTLP collector (`OTEL_EXPORTER_OTLP_ENDPOINT`), and/or
  * the console (`OTEL_CONSOLE_EXPORT=true`, handy for local demos).
"""

from __future__ import annotations

import logging

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
    SpanExporter,
)

from ..config import Settings

logger = logging.getLogger("schronalert.tracing")
TRACER_NAME = "schronalert"
_PROVIDER: TracerProvider | None = None


def configure_tracing(settings: Settings, extra_exporter: SpanExporter | None = None) -> TracerProvider:
    """Installs (once) a global TracerProvider with the configured exporters."""
    global _PROVIDER
    if _PROVIDER is not None:
        if extra_exporter is not None:
            _PROVIDER.add_span_processor(SimpleSpanProcessor(extra_exporter))
        return _PROVIDER

    resource = Resource.create(
        {
            "service.name": settings.app_name,
            "service.version": "1.0.0",
            "deployment.environment": settings.environment,
        }
    )
    provider = TracerProvider(resource=resource)
    if settings.otel_exporter_otlp_endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    if settings.enable_cloud_trace:  # pragma: no cover - requires GCP
        try:
            from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

            provider.add_span_processor(
                BatchSpanProcessor(CloudTraceSpanExporter(project_id=settings.google_cloud_project))
            )
        except ImportError:
            logger.warning("tracing.cloud_trace_exporter_missing",
                           extra={"hint": "pip install opentelemetry-exporter-gcp-trace"})
    if settings.otel_console_export:
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    if extra_exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(extra_exporter))
    try:
        trace.set_tracer_provider(provider)
    except Exception:  # pragma: no cover - provider already set by host
        logger.warning("tracing.provider_already_set")
    _PROVIDER = provider
    return provider


def get_tracer() -> trace.Tracer:
    return trace.get_tracer(TRACER_NAME)
