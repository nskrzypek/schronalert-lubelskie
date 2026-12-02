"""Observability: structured JSON logs, intent vs. outcome, tracing, PII in logs."""

import io
import json
import logging

import pytest

from schronalert.observability.logging_config import PiiRedactionFilter, TraceContextFilter
from schronalert.observability.telemetry_plugin import METRICS


@pytest.fixture
def json_logs():
    """Captures root log records through the production JSON formatter + filters."""
    from pythonjsonlogger.json import JsonFormatter

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    handler.addFilter(TraceContextFilter())
    handler.addFilter(PiiRedactionFilter())
    root = logging.getLogger()
    root.addHandler(handler)
    yield lambda: [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]
    root.removeHandler(handler)


async def test_intent_and_outcome_logged_for_tools(service, json_logs):
    await service.chat("obs", "Gdzie jest najbliższy schron w Lublinie?")
    records = json_logs()
    messages = [r["message"] for r in records]
    assert "tool.intent" in messages and "tool.outcome" in messages
    assert "llm.intent" in messages and "llm.outcome" in messages
    assert "request.received" in messages and "request.completed" in messages

    intent = next(r for r in records if r["message"] == "tool.intent" and r["tool"] == "find_nearest_shelters")
    outcome = next(r for r in records if r["message"] == "tool.outcome" and r["tool"] == "find_nearest_shelters")
    assert intent["tool_args"]["locality"] == "Lublin"
    assert outcome["outcome"]["status"] == "ok" and outcome["outcome"]["shelters_count"] == 3
    assert outcome["latency_ms"] >= 0

    llm_outcome = next(r for r in records if r["message"] == "llm.outcome")
    assert llm_outcome["tokens"]["total"] > 0
    # Every record carries the trace id of the request.
    assert all(len(r.get("trace_id", "")) == 32 for r in records if r["message"].startswith(("tool.", "llm.")))


async def test_logs_are_pii_redacted(service, json_logs):
    await service.chat("obs-pii", "Mój telefon 600 100 200 i mail jan@example.com, gdzie schron w Lublinie?")
    raw = json.dumps(json_logs(), ensure_ascii=False)
    assert "600 100 200" not in raw
    assert "jan@example.com" not in raw


async def test_distributed_trace_links_request_to_tool_spans(service, span_exporter):
    result = await service.chat("trace", "Gdzie jest najbliższy schron w Zamościu?")
    spans = span_exporter.get_finished_spans()
    names = [s.name for s in spans]
    assert "schronalert.chat_turn" in names
    assert "schronalert.tool.find_nearest_shelters" in names
    root = next(s for s in spans if s.name == "schronalert.chat_turn")
    tool_span = next(s for s in spans if s.name == "schronalert.tool.find_nearest_shelters")
    assert tool_span.context.trace_id == root.context.trace_id  # one trace from query to answer
    assert format(root.context.trace_id, "032x") == result.trace_id
    assert any(n.startswith(("invoke_agent", "call_llm", "execute_tool", "invocation")) for n in names), names


async def test_metrics_counters(service):
    before = METRICS.counters.get("tool_calls_total.find_nearest_shelters", 0)
    await service.chat("metrics", "Schron w Puławach?")
    snap = METRICS.snapshot()
    assert snap["counters"]["tool_calls_total.find_nearest_shelters"] == before + 1
    assert snap["counters"]["tokens_total"] > 0
    assert "request" in snap["latency"]


async def test_tool_exception_becomes_guided_error():
    from schronalert.observability.telemetry_plugin import AgentOpsTelemetryPlugin

    class Tool:
        name = "find_nearest_shelters"

    class Ctx:
        invocation_id = "inv"
        function_call_id = "fc"
        agent_name = "shelter_finder_agent"

    plugin = AgentOpsTelemetryPlugin()
    await plugin.before_tool_callback(tool=Tool(), tool_args={}, tool_context=Ctx())
    result = await plugin.on_tool_error_callback(tool=Tool(), tool_args={}, tool_context=Ctx(), error=RuntimeError("x"))
    assert result["status"] == "error" and result["error_code"] == "TOOL_EXCEPTION"
    assert "recovery_instructions" in result
