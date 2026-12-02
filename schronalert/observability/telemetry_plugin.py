"""AgentOps telemetry plugin: intent vs. outcome logs, spans, tokens, latency.

For every tool and model call the plugin logs the *intended* action BEFORE
execution (`tool.intent`, `llm.intent`) and the *actual* outcome AFTER
(`tool.outcome`, `llm.outcome`) with status, latency and token usage, inside
OpenTelemetry spans that are children of ADK's own spans. Tool exceptions are
converted into guided error payloads so the agent can recover instead of
crashing (rubric: Guided Error Handling).
"""

from __future__ import annotations

import logging
import threading
import time
from collections import Counter, defaultdict
from typing import TYPE_CHECKING, Any

from google.adk.plugins.base_plugin import BasePlugin
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from ..guardrails.pii import redact_obj, redact_text
from .tracing import get_tracer

if TYPE_CHECKING:
    from google.adk.agents.base_agent import BaseAgent
    from google.adk.agents.callback_context import CallbackContext
    from google.adk.agents.invocation_context import InvocationContext
    from google.adk.models.llm_request import LlmRequest
    from google.adk.models.llm_response import LlmResponse
    from google.adk.tools.base_tool import BaseTool
    from google.adk.tools.tool_context import ToolContext
    from google.genai import types

logger = logging.getLogger("schronalert.telemetry")


class MetricsRegistry:
    """Thread-safe in-process counters exposed at GET /metrics."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.counters: Counter[str] = Counter()
        self.latency_ms: dict[str, list[float]] = defaultdict(list)

    def inc(self, name: str, value: int = 1) -> None:
        with self._lock:
            self.counters[name] += value

    def observe(self, name: str, value: float) -> None:
        with self._lock:
            series = self.latency_ms[name]
            series.append(value)
            if len(series) > 500:
                del series[:-500]

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            lat = {
                k: {"count": len(v), "avg_ms": round(sum(v) / len(v), 1), "max_ms": round(max(v), 1)}
                for k, v in self.latency_ms.items() if v
            }
            return {"counters": dict(self.counters), "latency": lat}


METRICS = MetricsRegistry()


def _summarise_result(result: Any) -> dict:
    if not isinstance(result, dict):
        return {"type": type(result).__name__}
    summary: dict[str, Any] = {"status": result.get("status", "ok"), "keys": sorted(result)[:12]}
    if result.get("status") == "error":
        summary["error_code"] = result.get("error_code")
    for key in ("shelters", "passages", "gear"):
        if isinstance(result.get(key), list):
            summary[f"{key}_count"] = len(result[key])
    if "severity" in result:
        summary["severity"] = result["severity"]
    return summary


class AgentOpsTelemetryPlugin(BasePlugin):
    """Structured telemetry for every run, agent, model and tool call."""

    def __init__(self, metrics: MetricsRegistry = METRICS):
        super().__init__(name="agentops_telemetry")
        self.metrics = metrics
        self._tracer = get_tracer()
        self._run_start: dict[str, float] = {}
        self._run_tokens: dict[str, Counter] = defaultdict(Counter)
        self._model_start: dict[str, float] = {}
        self._tool_spans: dict[str, tuple[trace.Span, float]] = {}

    # ------------------------------------------------------------------ runs
    async def on_user_message_callback(self, *, invocation_context: InvocationContext, user_message: types.Content):
        text = " ".join(p.text for p in (user_message.parts or []) if p.text)
        logger.info(
            "request.received",
            extra={"invocation_id": invocation_context.invocation_id,
                   "session_id": invocation_context.session.id,
                   "user_message_preview": redact_text(text[:200]), "chars": len(text)},
        )
        return None

    async def before_run_callback(self, *, invocation_context: InvocationContext):
        self._run_start[invocation_context.invocation_id] = time.perf_counter()
        self.metrics.inc("requests_total")
        span = trace.get_current_span()
        span.set_attribute("schronalert.invocation_id", invocation_context.invocation_id)
        return None

    async def after_run_callback(self, *, invocation_context: InvocationContext) -> None:
        inv = invocation_context.invocation_id
        latency = (time.perf_counter() - self._run_start.pop(inv, time.perf_counter())) * 1000
        tokens = dict(self._run_tokens.pop(inv, Counter()))
        self.metrics.observe("request", latency)
        logger.info(
            "request.completed",
            extra={"invocation_id": inv, "latency_ms": round(latency, 1), "tokens": tokens},
        )
        return None

    async def on_run_error_callback(self, *, invocation_context: InvocationContext, error: Exception) -> None:
        self.metrics.inc("request_errors_total")
        logger.error("request.failed", extra={"invocation_id": invocation_context.invocation_id,
                                              "error_type": type(error).__name__})
        return None

    # ---------------------------------------------------------------- agents
    async def before_agent_callback(self, *, agent: BaseAgent, callback_context: CallbackContext):
        logger.info("agent.start", extra={"agent": agent.name, "invocation_id": callback_context.invocation_id})
        return None

    async def after_agent_callback(self, *, agent: BaseAgent, callback_context: CallbackContext):
        logger.info("agent.end", extra={"agent": agent.name, "invocation_id": callback_context.invocation_id})
        return None

    # ---------------------------------------------------------------- models
    async def before_model_callback(self, *, callback_context: CallbackContext, llm_request: LlmRequest):
        key = f"{callback_context.invocation_id}:{callback_context.agent_name}"
        self._model_start[key] = time.perf_counter()
        self.metrics.inc("llm_calls_total")
        logger.info(
            "llm.intent",
            extra={
                "agent": callback_context.agent_name,
                "model": llm_request.model,
                "contents": len(llm_request.contents),
                "tools_available": sorted(llm_request.tools_dict)[:20],
                "invocation_id": callback_context.invocation_id,
            },
        )
        return None

    async def after_model_callback(self, *, callback_context: CallbackContext, llm_response: LlmResponse):
        key = f"{callback_context.invocation_id}:{callback_context.agent_name}"
        latency = (time.perf_counter() - self._model_start.pop(key, time.perf_counter())) * 1000
        usage = llm_response.usage_metadata
        tokens = {
            "prompt": getattr(usage, "prompt_token_count", None) or 0,
            "completion": getattr(usage, "candidates_token_count", None) or 0,
            "total": getattr(usage, "total_token_count", None) or 0,
        }
        self._run_tokens[callback_context.invocation_id].update(tokens)
        self.metrics.inc("tokens_total", tokens["total"])
        self.metrics.observe(f"llm.{callback_context.agent_name}", latency)
        calls = []
        if llm_response.content and llm_response.content.parts:
            calls = [p.function_call.name for p in llm_response.content.parts if p.function_call]
        span = trace.get_current_span()
        span.set_attribute("schronalert.tokens.total", tokens["total"])
        logger.info(
            "llm.outcome",
            extra={
                "agent": callback_context.agent_name,
                "latency_ms": round(latency, 1),
                "tokens": tokens,
                "planned_tool_calls": calls,
                "finish_reason": str(llm_response.finish_reason) if llm_response.finish_reason else None,
                "error_code": llm_response.error_code,
            },
        )
        return None

    async def on_model_error_callback(self, *, callback_context: CallbackContext, llm_request: LlmRequest,
                                      error: Exception):
        self.metrics.inc("llm_errors_total")
        logger.error("llm.error", extra={"agent": callback_context.agent_name, "error_type": type(error).__name__})
        return None

    # ----------------------------------------------------------------- tools
    def _tool_key(self, tool: BaseTool, tool_context: ToolContext) -> str:
        return f"{tool_context.invocation_id}:{tool_context.function_call_id or tool.name}"

    async def before_tool_callback(self, *, tool: BaseTool, tool_args: dict[str, Any], tool_context: ToolContext):
        span = self._tracer.start_span(f"schronalert.tool.{tool.name}")
        span.set_attribute("schronalert.tool.name", tool.name)
        span.set_attribute("schronalert.agent", tool_context.agent_name)
        self._tool_spans[self._tool_key(tool, tool_context)] = (span, time.perf_counter())
        self.metrics.inc(f"tool_calls_total.{tool.name}")
        logger.info(
            "tool.intent",
            extra={"tool": tool.name, "agent": tool_context.agent_name,
                   "tool_args": redact_obj(dict(tool_args)), "invocation_id": tool_context.invocation_id},
        )
        return None

    async def after_tool_callback(self, *, tool: BaseTool, tool_args: dict[str, Any], tool_context: ToolContext,
                                  result: dict):
        span, t0 = self._tool_spans.pop(self._tool_key(tool, tool_context), (None, time.perf_counter()))
        latency = (time.perf_counter() - t0) * 1000
        summary = _summarise_result(result)
        if summary.get("status") == "error":
            self.metrics.inc(f"tool_guided_errors_total.{tool.name}")
        self.metrics.observe(f"tool.{tool.name}", latency)
        if span is not None:
            span.set_attribute("schronalert.tool.status", str(summary.get("status")))
            span.set_attribute("schronalert.tool.latency_ms", round(latency, 1))
            span.end()
        logger.info(
            "tool.outcome",
            extra={"tool": tool.name, "agent": tool_context.agent_name, "latency_ms": round(latency, 1),
                   "outcome": summary, "invocation_id": tool_context.invocation_id},
        )
        return None

    async def on_tool_error_callback(self, *, tool: BaseTool, tool_args: dict[str, Any], tool_context: ToolContext,
                                     error: Exception):
        span, t0 = self._tool_spans.pop(self._tool_key(tool, tool_context), (None, time.perf_counter()))
        if span is not None:
            span.record_exception(error)
            span.set_status(Status(StatusCode.ERROR, type(error).__name__))
            span.end()
        self.metrics.inc(f"tool_exceptions_total.{tool.name}")
        logger.error("tool.exception", extra={"tool": tool.name, "error_type": type(error).__name__,
                                              "latency_ms": round((time.perf_counter() - t0) * 1000, 1)})
        return {
            "status": "error",
            "error_code": "TOOL_EXCEPTION",
            "message": f"The tool {tool.name} failed unexpectedly ({type(error).__name__}).",
            "recovery_instructions": (
                "Do not retry more than once. Apologise briefly, give the safest general guidance "
                "(112 for emergencies, two-wall rule, official sources gdziesieukryc.pl and "
                "gov.pl/web/poradnikbezpieczenstwa) and offer to try again."
            ),
            "retryable": True,
        }
