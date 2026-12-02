"""Tests for tool interface design: schemas, docstrings, naming, household state."""

import inspect

import pytest
from google.adk.tools.function_tool import FunctionTool

from schronalert import tools
from schronalert.schemas import GoBagInput, Shelter, ShelterSearchInput
from schronalert.tools.guidelines import search_civil_protection_guidelines
from schronalert.tools.household import get_household_profile, save_household_profile
from schronalert.tools.notifications import notify_family_contact_with_location

ALL_TOOLS = [getattr(tools, name) for name in tools.__all__]


@pytest.mark.parametrize("fn", ALL_TOOLS, ids=lambda f: f.__name__)
def test_every_tool_has_complete_docstring(fn):
    doc = inspect.getdoc(fn)
    assert doc and len(doc) > 120
    assert "Returns:" in doc
    params = [p for p in inspect.signature(fn).parameters if p != "tool_context"]
    if params:
        assert "Args:" in doc
        for p in params:
            assert f"{p}:" in doc, f"parameter {p} undocumented in {fn.__name__}"


@pytest.mark.parametrize("fn", ALL_TOOLS, ids=lambda f: f.__name__)
def test_every_tool_has_specific_snake_case_name(fn):
    name = fn.__name__
    assert name == name.lower() and "_" in name
    assert name not in {"search", "run", "process", "update", "get_data"}


def _properties(decl) -> dict:
    """ADK 2.x emits `parameters_json_schema`; older versions emit `parameters`."""
    if decl.parameters_json_schema:
        return decl.parameters_json_schema.get("properties", {})
    if decl.parameters and decl.parameters.properties:
        return {k: v.model_dump(exclude_none=True) for k, v in decl.parameters.properties.items()}
    return {}


@pytest.mark.parametrize("fn", ALL_TOOLS, ids=lambda f: f.__name__)
def test_adk_generates_function_declaration(fn):
    decl = FunctionTool(fn)._get_declaration()
    assert decl.name == fn.__name__
    assert decl.description
    assert "tool_context" not in _properties(decl)


def test_enum_constraint_is_exposed_to_llm():
    from schronalert.tools.sirens import explain_siren_signal

    decl = FunctionTool(explain_siren_signal)._get_declaration()
    enum = _properties(decl)["signal_type"]["enum"]
    assert "alarm_announcement" in enum and "alarm_cancellation" in enum


def test_pydantic_schemas_are_strict():
    with pytest.raises(Exception):
        ShelterSearchInput(locality="Lublin", unexpected="x")
    with pytest.raises(Exception):
        ShelterSearchInput(latitude=51.0)  # longitude missing
    with pytest.raises(Exception):
        GoBagInput(adults=0)
    schema = ShelterSearchInput.model_json_schema()
    assert schema["properties"]["max_results"]["maximum"] == 10
    assert schema["additionalProperties"] is False


def test_shelter_model_rejects_overcapacity():
    with pytest.raises(Exception):
        Shelter(
            id="LUB-MDS-999", name="Test", voivodeship="Lubelskie", city="Lublin", district="X", address="Y",
            category="MDS", capacity=10, current_occupancy=11, wheelchair_accessible=True, pets_allowed=True,
            generator_backup=True, water_supply_days=1, contact_phone="+48 81 000 0000", latitude=51.2,
            longitude=22.5,
        )


def test_save_and_get_household_profile_merges_updates(tool_context):
    r1 = save_household_profile(locality="Świdniku", adults=2, tool_context=tool_context)
    assert r1["status"] == "ok" and r1["profile"]["locality"] == "Świdnik"
    r2 = save_household_profile(dogs=1, tool_context=tool_context)
    assert r2["profile"]["adults"] == 2 and r2["profile"]["dogs"] == 1
    assert get_household_profile(tool_context=tool_context)["profile"]["locality"] == "Świdnik"
    assert "user:household_profile" in tool_context.state  # user-scoped => persists across sessions


def test_household_profile_errors(tool_context):
    assert save_household_profile(locality="Paryż", tool_context=tool_context)["error_code"] == "LOCATION_NOT_FOUND"
    assert save_household_profile(adults=99, tool_context=tool_context)["error_code"] == "INVALID_ARGUMENTS"
    assert get_household_profile(tool_context=tool_context)["status"] == "empty"


def test_notification_validates_phone(tool_context):
    r = notify_family_contact_with_location("Mama", "123", "Jestem bezpieczny", tool_context=tool_context)
    assert r["error_code"] == "INVALID_ARGUMENTS"
    ok = notify_family_contact_with_location("Mama", "+48 600 100 200", "Jestem bezpieczny", tool_context=tool_context)
    assert ok["status"] == "sent_simulated"


def test_guidelines_retrieval_is_relevant():
    r = search_civil_protection_guidelines("co zrobić gdy nie ma prądu blackout")
    assert r["status"] == "ok"
    assert r["passages"][0]["id"] == "KB-005"
    r2 = search_civil_protection_guidelines("zasada dwóch ścian")
    assert r2["passages"][0]["id"] == "KB-002"
