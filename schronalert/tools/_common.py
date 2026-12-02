"""Shared helpers for tools: guided errors and session-state access."""

from __future__ import annotations

import logging
from typing import Any

from pydantic import ValidationError

from ..schemas import HouseholdProfile, ToolError

logger = logging.getLogger("schronalert.tools")

STATE_HOUSEHOLD_PROFILE = "user:household_profile"
STATE_LAST_LOCALITY = "user:last_locality"
STATE_LAST_TRIAGE = "last_triage_severity"


def tool_error(
    error_code: str,
    message: str,
    recovery_instructions: str,
    *,
    retryable: bool = True,
    **details: Any,
) -> dict:
    """Builds a guided error payload the LLM can act on (never raises)."""
    err = ToolError(
        error_code=error_code,
        message=message,
        recovery_instructions=recovery_instructions,
        retryable=retryable,
        details=details,
    )
    logger.info("tool.guided_error", extra={"error_code": error_code})
    return err.model_dump(mode="json")


def validation_error(exc: ValidationError, recovery_instructions: str) -> dict:
    """Converts a Pydantic ValidationError into a guided ToolError."""
    problems = [
        {"field": ".".join(str(p) for p in e.get("loc", ())) or "input", "problem": e.get("msg", "")}
        for e in exc.errors()
    ]
    return tool_error(
        "INVALID_ARGUMENTS",
        "Tool arguments failed schema validation: "
        + "; ".join(f"{p['field']}: {p['problem']}" for p in problems),
        recovery_instructions,
        problems=problems,
    )


def get_state(tool_context: Any) -> Any:
    """Returns the session state mapping, or an empty dict outside ADK."""
    if tool_context is None:
        return {}
    return tool_context.state


def load_household_profile(tool_context: Any) -> HouseholdProfile | None:
    """Reads the persisted household profile from session state, if any."""
    raw = get_state(tool_context).get(STATE_HOUSEHOLD_PROFILE)
    if not raw:
        return None
    try:
        return HouseholdProfile.model_validate(raw)
    except ValidationError:
        logger.warning("state.invalid_household_profile")
        return None
