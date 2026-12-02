"""Structured JSON logging with trace correlation and PII scrubbing.

Every log record is emitted as one JSON object (python-json-logger) enriched
with OpenTelemetry `trace_id` / `span_id` (also in Cloud Logging's
`logging.googleapis.com/trace` format) and scrubbed by `PiiRedactionFilter`
before it leaves the process.
"""

from __future__ import annotations

import logging
import os
import sys

from opentelemetry import trace
from pythonjsonlogger.json import JsonFormatter

from ..guardrails.pii import redact_obj, redact_text

_RESERVED = set(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message", "asctime"}
_CONFIGURED = False


class TraceContextFilter(logging.Filter):
    """Adds the active OpenTelemetry trace/span ids to every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        ctx = trace.get_current_span().get_span_context()
        if ctx and ctx.is_valid:
            record.trace_id = format(ctx.trace_id, "032x")
            record.span_id = format(ctx.span_id, "016x")
            project = os.getenv("GOOGLE_CLOUD_PROJECT")
            if project:
                setattr(record, "logging.googleapis.com/trace", f"projects/{project}/traces/{record.trace_id}")
                setattr(record, "logging.googleapis.com/spanId", record.span_id)
        return True


class PiiRedactionFilter(logging.Filter):
    """Redacts PII from the message and all structured `extra` fields."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_text(record.msg)
        if record.args:
            record.args = tuple(redact_obj(a) for a in record.args) if isinstance(record.args, tuple) else record.args
        for key, value in list(vars(record).items()):
            if key not in _RESERVED and key not in ("trace_id", "span_id") and isinstance(value, (str, dict, list)):
                setattr(record, key, redact_obj(value))
        return True


def configure_logging(level: str = "INFO") -> None:
    """Configures root logging to emit redacted, trace-correlated JSON to stdout."""
    global _CONFIGURED
    if _CONFIGURED:
        logging.getLogger().setLevel(level)
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        JsonFormatter(
            "%(asctime)s %(levelname)s %(name)s %(message)s",
            rename_fields={"levelname": "severity", "asctime": "timestamp", "name": "logger"},
            json_ensure_ascii=False,
        )
    )
    handler.addFilter(TraceContextFilter())
    handler.addFilter(PiiRedactionFilter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    for noisy in ("httpx", "httpcore", "google_genai", "urllib3", "aiosqlite", "sqlalchemy.engine"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _CONFIGURED = True
