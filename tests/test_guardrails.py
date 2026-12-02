"""Guardrails: terminology neutrality, PII redaction, model routing."""

import pytest

from schronalert.config import Settings
from schronalert.guardrails.pii import RegexPiiRedactor, is_valid_pesel
from schronalert.guardrails.terminology import enforce_civil_terminology
from schronalert.prompts import CONSTITUTION, SHELTER_AGENT_INSTRUCTION, SIREN_AGENT_INSTRUCTION
from schronalert.routing import DynamicModelRouter, ModelRouter, ModelTier, household_complexity


@pytest.mark.parametrize(
    "text,forbidden",
    [
        ("Udaj się do bunkra podczas nalotu.", ["bunkra", "nalotu"]),
        ("Go to the bunker during the air raid.", ["bunker", "air raid"]),
        ("After the missile strike the enemy may return.", ["missile strike", "enemy"]),
    ],
)
def test_military_terms_are_rewritten(text, forbidden):
    result = enforce_civil_terminology(text)
    assert result.changed
    for term in forbidden:
        assert term not in result.text.lower()


def test_civil_text_is_untouched():
    text = "Udaj się do Miejsca Doraźnego Schronienia i słuchaj poleceń Państwowej Straży Pożarnej."
    assert not enforce_civil_terminology(text).changed


def test_prompts_use_civil_protection_terminology_only():
    for prompt in (CONSTITUTION, SHELTER_AGENT_INSTRUCTION, SIREN_AGENT_INSTRUCTION):
        assert not enforce_civil_terminology(prompt).changed
    assert "Ochrona Ludności" in CONSTITUTION
    assert "Państwowa Straż Pożarna" in CONSTITUTION
    assert "Miejsce Doraźnego Schronienia" in CONSTITUTION or "Miejsca Doraźnego" in CONSTITUTION
    assert "112" in CONSTITUTION


def test_pesel_checksum():
    assert is_valid_pesel("44051401359")
    assert not is_valid_pesel("44051401358")
    assert not is_valid_pesel("1234")


@pytest.mark.parametrize(
    "text,label",
    [
        ("PESEL 44051401359", "PESEL"),
        ("zadzwoń +48 600 100 200", "PHONE"),
        ("mail jan.kowalski@example.com", "EMAIL"),
        ("dowód ABC 123456", "ID_CARD"),
        ("konto PL61 1090 1014 0000 0712 1981 2874", "IBAN"),
        ("mieszkam ul. Lipowa 12/4", "STREET_ADDRESS"),
        ("jestem w 51.246512, 22.568401", "PRECISE_COORDINATES"),
    ],
)
def test_regex_redactor_finds_polish_pii(text, label):
    result = RegexPiiRedactor().redact(text)
    assert label in result.findings
    assert result.text != text


def test_redactor_keeps_non_pii_and_invalid_pesel():
    text = "Numer 12345678901 to nie PESEL, a schron LUB-MDS-001 ma 1200 miejsc."
    result = RegexPiiRedactor().redact(text)
    assert "12345678901" in result.text
    assert "LUB-MDS-001" in result.text


def test_redactor_include_filter():
    result = RegexPiiRedactor().redact("PESEL 44051401359, tel 600 100 200", include=frozenset({"PESEL"}))
    assert "[PESEL]" in result.text and "600 100 200" in result.text


def test_model_routing_tiers():
    settings = Settings(model_backend="gemini")
    router = ModelRouter(settings)
    assert router.model_for(ModelTier.FAST) == "gemini-2.5-flash-lite"
    assert router.model_for(ModelTier.BALANCED) == "gemini-2.5-flash"
    assert router.model_for(ModelTier.DEEP) == "gemini-2.5-pro"


def test_dynamic_router_escalates_complex_households():
    dyn = DynamicModelRouter(ModelRouter(Settings(model_backend="gemini")))
    assert dyn.select_tier({"adults": 2}) == ModelTier.BALANCED
    complex_home = {"adults": 2, "children": 3, "infants": 1, "mobility_impaired_members": 1, "dogs": 1}
    assert household_complexity(complex_home) >= 5
    assert dyn.select_tier(complex_home) == ModelTier.DEEP


async def test_dynamic_router_rewrites_llm_request_model():
    from google.adk.models.llm_request import LlmRequest

    class Ctx:
        agent_name = "go_bag_calculator_agent"
        state = {"user:household_profile": {"adults": 6, "infants": 2, "mobility_impaired_members": 1}}

    dyn = DynamicModelRouter(ModelRouter(Settings(model_backend="gemini")))
    req = LlmRequest(model="gemini-2.5-flash")
    await dyn.before_model_callback(Ctx(), req)
    assert req.model == "gemini-2.5-pro"
