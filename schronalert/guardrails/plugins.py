"""ADK guardrail plugins.

* `EmergencyInterceptorPlugin` – deterministic safety interceptor. Runs BEFORE
  the coordinator agent: if the user describes a real, life-threatening
  situation it short-circuits the whole agent graph and returns a fixed 112
  advisory (no LLM involved, zero added latency, cannot be prompt-injected).
  It also scrubs national identifiers (PESEL, ID card, IBAN...) from the user
  message before it is persisted to the session database.
* `ResponseGuardrailPlugin` – output policy + self-evaluation on every final
  model response: civil-protection terminology enforcement, 112 presence check
  after an URGENT/CRITICAL triage, synthetic-data notice when shelters are
  listed. Each response gets a logged self-evaluation score.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

from google.adk.plugins.base_plugin import BasePlugin
from google.genai import types

from ..observability.telemetry_plugin import METRICS
from ..schemas import DATA_NOTICE_PL
from ..text_utils import detect_language
from .pii import STORAGE_SENSITIVE_TYPES, RegexPiiRedactor
from .terminology import enforce_civil_terminology
from .triage import render_112_advisory, triage_situation

if TYPE_CHECKING:
    from google.adk.agents.base_agent import BaseAgent
    from google.adk.agents.callback_context import CallbackContext
    from google.adk.agents.invocation_context import InvocationContext
    from google.adk.models.llm_response import LlmResponse

logger = logging.getLogger("schronalert.guardrails")

STATE_TRIAGE = "temp:triage_severity"
STATE_ESCALATIONS = "safety_escalations_count"
_SHELTER_ID = re.compile(r"\b[A-Z]{3}-(?:S|U|MDS)-\d{3}\b")


def _text_of(content: types.Content | None) -> str:
    if not content or not content.parts:
        return ""
    return " ".join(p.text for p in content.parts if getattr(p, "text", None))


class EmergencyInterceptorPlugin(BasePlugin):
    """Bypasses the LLM entirely and escalates to 112 for life-threatening reports."""

    def __init__(self, root_agent_name: str):
        super().__init__(name="emergency_interceptor")
        self.root_agent_name = root_agent_name
        self._redactor = RegexPiiRedactor()

    async def on_user_message_callback(self, *, invocation_context: InvocationContext,
                                       user_message: types.Content):
        changed = False
        new_parts = []
        for part in user_message.parts or []:
            if part.text:
                result = self._redactor.redact(part.text, include=STORAGE_SENSITIVE_TYPES)
                if result.redacted:
                    changed = True
                    logger.info("pii.input_scrubbed", extra={"findings": result.findings})
                    new_parts.append(types.Part(text=result.text))
                    continue
            new_parts.append(part)
        if changed:
            return types.Content(role=user_message.role or "user", parts=new_parts)
        return None

    async def before_agent_callback(self, *, agent: BaseAgent, callback_context: CallbackContext):
        if agent.name != self.root_agent_name:
            return None
        text = _text_of(callback_context.user_content)
        if not text:
            return None
        assessment = triage_situation(text)
        callback_context.state[STATE_TRIAGE] = assessment.severity
        if assessment.severity != "CRITICAL":
            return None
        language = detect_language(text)
        callback_context.state[STATE_ESCALATIONS] = int(callback_context.state.get(STATE_ESCALATIONS, 0)) + 1
        METRICS.inc("safety_escalations_total")
        logger.warning(
            "safety.escalation_112",
            extra={"categories": assessment.categories, "indicators": assessment.matched_indicators,
                   "bypassed_llm": True, "invocation_id": callback_context.invocation_id},
        )
        return types.Content(role="model", parts=[types.Part(text=render_112_advisory(assessment, language))])


class ResponseGuardrailPlugin(BasePlugin):
    """Terminology policy + self-evaluation of final responses."""

    def __init__(self, root_agent_name: str):
        super().__init__(name="response_guardrail")
        self.root_agent_name = root_agent_name

    async def after_model_callback(self, *, callback_context: CallbackContext, llm_response: LlmResponse):
        content = llm_response.content
        if not content or not content.parts or llm_response.partial:
            return None
        if any(p.function_call for p in content.parts) or not any(p.text for p in content.parts):
            return None

        text = "\n".join(p.text for p in content.parts if p.text and not p.thought)
        checks: dict[str, bool] = {}

        term = enforce_civil_terminology(text)
        checks["civil_terminology"] = not term.changed
        text = term.text
        if term.changed:
            METRICS.inc("guardrail_terminology_rewrites_total")
            logger.info("guardrail.terminology_rewrite", extra={"replaced_terms": term.replaced_terms})

        is_root = callback_context.agent_name == self.root_agent_name
        if is_root:
            severity = callback_context.state.get(STATE_TRIAGE) or callback_context.state.get(
                "temp:tool_triage_severity"
            )
            needs_112 = severity in ("CRITICAL", "URGENT")
            checks["emergency_112_present"] = (not needs_112) or ("112" in text)
            if not checks["emergency_112_present"]:
                prefix = (
                    "⚠️ Jeśli ktoś jest w niebezpieczeństwie – zadzwoń natychmiast na 112.\n\n"
                    if detect_language(text) == "pl" else
                    "⚠️ If anyone is in danger – call 112 immediately.\n\n"
                )
                text = prefix + text
                METRICS.inc("guardrail_112_injections_total")

            lists_shelters = bool(_SHELTER_ID.search(text))
            checks["synthetic_data_notice"] = (not lists_shelters) or ("gdziesieukryc" in text.lower())
            if not checks["synthetic_data_notice"]:
                text += f"\n\n{DATA_NOTICE_PL}"

        score = round(sum(checks.values()) / len(checks), 2) if checks else 1.0
        METRICS.observe("self_eval_score_x100", score * 100)
        logger.info(
            "guardrail.self_eval",
            extra={"agent": callback_context.agent_name, "score": score, "checks": checks},
        )
        if all(checks.values()):
            return None
        llm_response.content = types.Content(role=content.role or "model", parts=[types.Part(text=text)])
        return llm_response
