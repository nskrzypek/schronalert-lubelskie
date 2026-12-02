"""Household profile tools – persistent, multi-turn user context."""

from __future__ import annotations

from typing import Literal, Optional

from google.adk.tools.tool_context import ToolContext
from pydantic import ValidationError

from ..schemas import HouseholdProfile
from ._common import STATE_HOUSEHOLD_PROFILE, load_household_profile, tool_error, validation_error
from .shelters import resolve_locality


def save_household_profile(
    locality: Optional[str] = None,
    adults: Optional[int] = None,
    children: Optional[int] = None,
    infants: Optional[int] = None,
    seniors: Optional[int] = None,
    dogs: Optional[int] = None,
    cats: Optional[int] = None,
    mobility_impaired_members: Optional[int] = None,
    chronic_medication: Optional[bool] = None,
    preferred_language: Optional[Literal["pl", "en"]] = None,
    tool_context: Optional[ToolContext] = None,
) -> dict:
    """Saves or updates the user's household profile so later answers are personalised.

    Call when the user shares where they live (town / Lublin district) or who
    is in their household (adults, children, infants, seniors, pets, people
    with reduced mobility, chronic medication). Only provided fields are
    updated; others keep their saved values. The profile is stored in
    user-scoped session state (`user:` prefix) and persists across sessions.
    Do NOT store names, PESEL, phone numbers or exact street addresses.

    Args:
        locality: Town or Lublin district in Lubelskie (city level only).
        adults: Number of adults aged 13-64.
        children: Number of children aged 3-12.
        infants: Number of infants aged 0-2.
        seniors: Number of seniors aged 65+.
        dogs: Number of dogs.
        cats: Number of cats.
        mobility_impaired_members: People with reduced mobility / wheelchair users.
        chronic_medication: Whether anyone needs regular prescription medicines.
        preferred_language: "pl" or "en".

    Returns:
        JSON with `status="ok"` and the full saved profile, or a guided error.
    """
    if tool_context is None:
        return tool_error(
            "NO_SESSION", "Session state is unavailable.", "Continue without saving the profile.",
            retryable=False,
        )
    current = load_household_profile(tool_context) or HouseholdProfile()
    updates = {
        k: v for k, v in {
            "adults": adults, "children": children, "infants": infants, "seniors": seniors,
            "dogs": dogs, "cats": cats, "mobility_impaired_members": mobility_impaired_members,
            "chronic_medication": chronic_medication, "preferred_language": preferred_language,
        }.items() if v is not None
    }
    if locality:
        loc = resolve_locality(locality)
        if loc is None:
            return tool_error(
                "LOCATION_NOT_FOUND",
                f"'{locality}' is not a known town or Lublin district in Lubelskie.",
                "Ask the user to confirm their town (city level is enough) and retry.",
            )
        updates["locality"] = loc.name
    try:
        profile = HouseholdProfile.model_validate({**current.model_dump(), **updates})
    except ValidationError as exc:
        return validation_error(exc, "Ask the user to correct the household numbers and retry.")
    tool_context.state[STATE_HOUSEHOLD_PROFILE] = profile.model_dump(mode="json")
    return {"status": "ok", "profile": profile.model_dump(mode="json"), "updated_fields": sorted(updates)}


def get_household_profile(tool_context: Optional[ToolContext] = None) -> dict:
    """Returns the saved household profile (location, household members, pets, needs).

    Use to recall what the user told you earlier, e.g. before planning a go-bag
    or searching shelters, instead of asking the same questions again.

    Returns:
        JSON with `status="ok"` and `profile`, or `status="empty"` with guidance.
    """
    profile = load_household_profile(tool_context)
    if profile is None:
        return {
            "status": "empty",
            "profile": None,
            "recovery_instructions": "Ask the user for their town and household composition if needed.",
        }
    return {"status": "ok", "profile": profile.model_dump(mode="json")}
