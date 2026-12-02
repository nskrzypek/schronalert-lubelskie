"""SchronAlert tools. Every tool: specific name, full docstring, Pydantic-validated
input, JSON output, and guided errors (`status="error"` + `recovery_instructions`)."""

from .emergency import assess_emergency_and_route_to_112
from .go_bag import calculate_72h_go_bag
from .guidelines import search_civil_protection_guidelines
from .household import get_household_profile, save_household_profile
from .notifications import notify_family_contact_with_location
from .shelters import find_nearest_shelters, get_shelter_details
from .sirens import explain_siren_signal

__all__ = [
    "assess_emergency_and_route_to_112",
    "calculate_72h_go_bag",
    "explain_siren_signal",
    "find_nearest_shelters",
    "get_household_profile",
    "get_shelter_details",
    "notify_family_contact_with_location",
    "save_household_profile",
    "search_civil_protection_guidelines",
]
