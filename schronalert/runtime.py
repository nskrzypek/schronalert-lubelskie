"""Application runtime: wires the ADK Runner with persistence, memory and tracing.

`SchronAlertService` is used by the FastAPI server, the CLI and the eval
harness. It wraps every chat turn in an OpenTelemetry span so ADK's spans
(invocation → agent → llm → tool) and our plugin spans form a single trace
from user query to final answer, and it implements the human-in-the-loop
confirmation round-trip for high-stakes tools.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from google.adk.agents import RunConfig
from google.adk.runners import Runner
from google.adk.tools.tool_confirmation import ToolConfirmation
from google.genai import types
from opentelemetry import trace

from .agent import build_app
from .config import Settings, get_settings
from .memory.memory_manager import AsyncMemoryManager, MemoryPersistencePlugin
from .memory.memory_service import build_memory_service
from .memory.session import build_session_service
from .observability.logging_config import configure_logging
from .observability.telemetry_plugin import METRICS
from .observability.tracing import configure_tracing, get_tracer

logger = logging.getLogger("schronalert.runtime")

CONFIRMATION_CALL_NAME = "adk_request_confirmation"
MAX_LLM_CALLS_PER_TURN = 25


@dataclass
class PendingConfirmation:
    confirmation_id: str
    tool_name: str
    tool_args: dict
    hint: str


@dataclass
class ChatTurnResult:
    session_id: str
    reply: str
    authors: list[str] = field(default_factory=list)
    tool_calls: list[str] = field(default_factory=list)
    pending_confirmations: list[PendingConfirmation] = field(default_factory=list)
    trace_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "reply": self.reply,
            "authors": self.authors,
            "tool_calls": self.tool_calls,
            "pending_confirmations": [vars(p) for p in self.pending_confirmations],
            "trace_id": self.trace_id,
        }


class SchronAlertService:
    """High-level facade over the ADK Runner."""

    def __init__(self, settings: Settings | None = None, span_exporter=None):
        self.settings = settings or get_settings()
        configure_logging(self.settings.log_level)
        configure_tracing(self.settings, extra_exporter=span_exporter)
        self.session_service = build_session_service(self.settings)
        self.memory_service = build_memory_service(self.settings)
        self.memory_manager: AsyncMemoryManager | None = None
        self.app = build_app(self.settings, extra_plugins=[MemoryPersistencePlugin(lambda: self.memory_manager)])
        self.runner = Runner(
            app=self.app, session_service=self.session_service, memory_service=self.memory_service
        )
        self._tracer = get_tracer()
        # Guardrail against runaway tool loops / cost explosions.
        self.run_config = RunConfig(max_llm_calls=MAX_LLM_CALLS_PER_TURN)

    def _ensure_memory_manager(self) -> AsyncMemoryManager:
        # Created lazily inside the running event loop.
        if self.memory_manager is None:
            self.memory_manager = AsyncMemoryManager(self.memory_service)
        return self.memory_manager

    async def ensure_session(self, user_id: str, session_id: str | None = None) -> str:
        if session_id:
            existing = await self.session_service.get_session(
                app_name=self.app.name, user_id=user_id, session_id=session_id
            )
            if existing:
                return existing.id
        session = await self.session_service.create_session(
            app_name=self.app.name, user_id=user_id, session_id=session_id or uuid.uuid4().hex
        )
        return session.id

    async def chat(self, user_id: str, message: str, session_id: str | None = None) -> ChatTurnResult:
        """Runs one user turn through the agent graph."""
        session_id = await self.ensure_session(user_id, session_id)
        content = types.Content(role="user", parts=[types.Part(text=message)])
        return await self._run(user_id, session_id, content, span_name="schronalert.chat_turn")

    async def confirm(self, user_id: str, session_id: str, confirmation_id: str, approved: bool) -> ChatTurnResult:
        """Human-in-the-loop: approves or rejects a pending high-stakes tool call."""
        response = types.FunctionResponse(
            id=confirmation_id,
            name=CONFIRMATION_CALL_NAME,
            response=ToolConfirmation(confirmed=approved).model_dump(by_alias=True),
        )
        content = types.Content(role="user", parts=[types.Part(function_response=response)])
        logger.info("hitl.decision", extra={"confirmation_id": confirmation_id, "approved": approved})
        METRICS.inc("hitl_approved_total" if approved else "hitl_rejected_total")
        return await self._run(user_id, session_id, content, span_name="schronalert.hitl_confirmation")

    async def _run(self, user_id: str, session_id: str, content: types.Content, span_name: str) -> ChatTurnResult:
        manager = self._ensure_memory_manager()
        result = ChatTurnResult(session_id=session_id, reply="")
        texts: list[str] = []
        with self._tracer.start_as_current_span(span_name) as span:
            span.set_attribute("schronalert.session_id", session_id)
            span.set_attribute("schronalert.user_id_hash", str(abs(hash(user_id)) % 10**8))
            ctx = span.get_span_context()
            result.trace_id = format(ctx.trace_id, "032x") if ctx.is_valid else None
            async for event in self.runner.run_async(
                user_id=user_id, session_id=session_id, new_message=content, run_config=self.run_config
            ):
                if event.author and event.author not in result.authors:
                    result.authors.append(event.author)
                for call in event.get_function_calls() or []:
                    if call.name == CONFIRMATION_CALL_NAME:
                        original = (call.args or {}).get("originalFunctionCall") or (call.args or {}).get(
                            "original_function_call", {}
                        )
                        conf = (call.args or {}).get("toolConfirmation") or (call.args or {}).get(
                            "tool_confirmation", {}
                        )
                        result.pending_confirmations.append(
                            PendingConfirmation(
                                confirmation_id=call.id,
                                tool_name=original.get("name", "unknown"),
                                tool_args=original.get("args", {}),
                                hint=conf.get("hint", ""),
                            )
                        )
                    else:
                        result.tool_calls.append(call.name)
                if event.is_final_response() and event.content and event.content.parts:
                    texts.extend(p.text for p in event.content.parts if p.text and not p.thought)
            span.set_attribute("schronalert.tool_calls", ",".join(result.tool_calls))
            span.set_attribute("schronalert.pending_confirmations", len(result.pending_confirmations))
        result.reply = "\n".join(t for t in texts if t).strip()
        if result.pending_confirmations and not result.reply:
            p = result.pending_confirmations[0]
            result.reply = (
                f"⏸️ Wymagana Twoja zgoda: {p.tool_name}({p.tool_args}). "
                "Zatwierdź lub odrzuć, aby kontynuować."
            )
        _ = manager  # background memory jobs are scheduled by MemoryPersistencePlugin
        return result

    async def shutdown(self) -> None:
        if self.memory_manager:
            await self.memory_manager.drain()
        await self.runner.close()


def current_trace_id() -> str | None:
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else None
