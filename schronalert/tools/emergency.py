"""Emergency evaluation tool – routes life-threatening situations to 112."""

from __future__ import annotations

from typing import Optional

from google.adk.tools.tool_context import ToolContext
from pydantic import ValidationError

from ..guardrails.triage import triage_situation
from ..schemas import EmergencyAssessmentInput
from ._common import STATE_LAST_TRIAGE, validation_error


def assess_emergency_and_route_to_112(
    situation_description: str,
    people_injured: Optional[int] = None,
    tool_context: Optional[ToolContext] = None,
) -> dict:
    """Evaluates whether a described situation requires emergency services (112) right now.

    Call this FIRST whenever the user describes an incident that is happening
    (injury, fire, smoke, gas smell, collapse, explosion, someone unconscious,
    flooding, violence). If `call_112_now` is true, your reply MUST start with
    the 112 advisory and must not lead with general preparedness advice.

    Args:
        situation_description: The user's own words describing what is happening.
        people_injured: Number of injured people, if the user mentioned it.

    Returns:
        JSON with severity (CRITICAL / URGENT / NON_EMERGENCY), `call_112_now`,
        whether it was a hypothetical preparedness question, matched indicators,
        immediate first actions, a dispatcher script and the advisory text.
    """
    try:
        inp = EmergencyAssessmentInput(
            situation_description=situation_description, people_injured=people_injured
        )
    except ValidationError as exc:
        return validation_error(
            exc,
            "Ask the user to briefly describe what is happening and whether anyone is hurt. "
            "If in doubt, tell them to call 112 immediately.",
        )
    assessment = triage_situation(inp.situation_description, inp.people_injured)
    if tool_context is not None:
        tool_context.state[STATE_LAST_TRIAGE] = assessment.severity
        # Invocation-scoped copy read by the ResponseGuardrailPlugin self-eval.
        tool_context.state["temp:tool_triage_severity"] = assessment.severity
    return assessment.model_dump(mode="json")
