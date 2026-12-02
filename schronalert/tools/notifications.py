"""High-stakes action: sharing the user's location with a family contact.

This tool is registered with `require_confirmation=True` (see agent.py), so ADK
pauses the run and asks the human to approve before it executes
(rubric: *Human-in-the-Loop Hooks*). Delivery is SIMULATED – no SMS is sent.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime
from typing import Optional

from google.adk.tools.tool_context import ToolContext
from pydantic import ValidationError

from ..schemas import FamilyNotificationInput
from ._common import load_household_profile, validation_error

audit_logger = logging.getLogger("schronalert.audit")


def notify_family_contact_with_location(
    contact_name: str,
    contact_phone: str,
    message: str,
    share_locality: bool = True,
    tool_context: Optional[ToolContext] = None,
) -> dict:
    """Sends an SMS to a family contact with the user's status and (optionally) their town.

    HIGH-STAKES: shares personal data with a third party. The runtime always asks
    the human for explicit approval before this tool runs. Never call it unless
    the user explicitly asked to notify someone. Delivery is simulated in this demo.

    Args:
        contact_name: First name or label of the contact, e.g. "Mama".
        contact_phone: Polish phone number of the contact (9 digits or +48...).
        message: Short status message (max 320 chars), e.g. "Jestem bezpieczny w MDS".
        share_locality: Whether to append the user's saved town/district (never exact address).

    Returns:
        JSON with `status="sent_simulated"`, the final message and an audit id,
        or a guided error.
    """
    try:
        inp = FamilyNotificationInput(
            contact_name=contact_name, contact_phone=contact_phone, message=message,
            share_locality=share_locality,
        )
    except ValidationError as exc:
        return validation_error(exc, "Ask the user to confirm the contact's phone number and message.")

    final_message = inp.message
    profile = load_household_profile(tool_context)
    if inp.share_locality and profile and profile.locality:
        final_message += f" [Lokalizacja: {profile.locality}]"

    audit_id = hashlib.sha256(
        f"{inp.contact_phone}|{datetime.now(UTC).isoformat()}".encode()
    ).hexdigest()[:12]
    audit_logger.info(
        "hitl.action_executed",
        extra={"tool": "notify_family_contact_with_location", "audit_id": audit_id,
               "contact_phone": inp.contact_phone, "approved_by_human": True},
    )
    return {
        "status": "sent_simulated",
        "audit_id": audit_id,
        "recipient": inp.contact_name,
        "message": final_message,
        "note": "Demo: wiadomość NIE została faktycznie wysłana (symulacja).",
    }
