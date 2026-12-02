"""Unit tests for the four core tools: shelters, sirens, go-bag, 112 triage."""

import pytest

from schronalert.tools.emergency import assess_emergency_and_route_to_112
from schronalert.tools.go_bag import calculate_72h_go_bag
from schronalert.tools.shelters import (
    find_nearest_shelters,
    get_shelter_details,
    haversine_km,
    load_shelters,
    resolve_locality,
)
from schronalert.tools.sirens import classify_siren_description, explain_siren_signal

# ----------------------------------------------------------------- shelters


def test_shelter_registry_is_valid_and_synthetic():
    shelters = load_shelters()
    assert len(shelters) >= 30
    assert all(s.contact_phone.split()[2] == "000" for s in shelters), "phones must be synthetic"
    assert {s.category.value for s in shelters} == {"S", "U", "MDS"}


@pytest.mark.parametrize(
    "query,expected",
    [
        ("w Lublinie", "Lublin"),
        ("Czechów", "Lublin – Czechów"),
        ("na Czechowie w Lublinie", "Lublin – Czechów"),
        ("Zamościu", "Zamość"),
        ("bialej podlaskiej", "Biała Podlaska"),
        ("Gdzie schron w Puławach?", "Puławy"),
    ],
)
def test_resolve_locality_handles_polish_inflection(query, expected):
    loc = resolve_locality(query)
    assert loc is not None and loc.name == expected


def test_haversine_known_distance():
    # Lublin -> Zamość is roughly 76 km in a straight line.
    assert 70 < haversine_km(51.2465, 22.5684, 50.7231, 23.2520) < 82


def test_find_nearest_shelters_sorted_and_bounded():
    result = find_nearest_shelters(locality="Lublin", max_results=5)
    assert result["status"] == "ok"
    distances = [s["distance_km"] for s in result["shelters"]]
    assert distances == sorted(distances) and len(distances) == 5
    assert "gdziesieukryc.pl" in result["data_notice"]
    assert all(s["id"].startswith("LUB-") for s in result["shelters"][:3])


def test_find_nearest_shelters_filters_accessibility_and_pets():
    result = find_nearest_shelters(locality="Bronowice", require_wheelchair_access=True, require_pets_allowed=True)
    assert result["status"] == "ok"
    assert all(s["wheelchair_accessible"] and s["pets_allowed"] for s in result["shelters"])


def test_find_nearest_shelters_uses_coordinates():
    result = find_nearest_shelters(latitude=50.7231, longitude=23.2520, max_results=1)
    assert result["shelters"][0]["city"] == "Zamość"
    assert result["resolved_location"]["source"] == "coordinates"


def test_find_nearest_shelters_never_returns_other_regions():
    result = find_nearest_shelters(locality="Ryki", max_results=10)
    assert all(not s["id"].startswith(("WAW", "RZE")) for s in result["shelters"])


def test_shelter_guided_error_for_unknown_place():
    result = find_nearest_shelters(locality="Kraków")
    assert result["status"] == "error"
    assert result["error_code"] == "LOCATION_NOT_FOUND"
    assert "gdziesieukryc.pl" in result["recovery_instructions"]


def test_shelter_guided_error_outside_service_area():
    result = find_nearest_shelters(latitude=52.23, longitude=21.01)  # Warszawa
    assert result["error_code"] == "OUTSIDE_SERVICE_AREA"
    assert result["retryable"] is False


def test_shelter_guided_error_without_location():
    result = find_nearest_shelters()
    assert result["status"] == "error" and result["error_code"] == "INVALID_ARGUMENTS"
    assert "Ask the user" in result["recovery_instructions"]


def test_shelter_uses_saved_profile_constraints(tool_context):
    tool_context.state["user:household_profile"] = {"locality": "Lublin – Felin", "adults": 2, "dogs": 1}
    result = find_nearest_shelters(tool_context=tool_context)
    assert result["status"] == "ok"
    assert result["resolved_location"]["source"] == "session_profile"
    assert result["filters_applied"]["require_pets_allowed"] is True
    assert all(s["pets_allowed"] for s in result["shelters"])


def test_nearly_full_shelter_gets_warning():
    result = find_nearest_shelters(locality="Czuby", max_results=1)
    shelter = result["shelters"][0]
    assert shelter["id"] == "LUB-MDS-005"
    assert any("85%" in w for w in shelter["warnings"])


def test_get_shelter_details():
    assert get_shelter_details("lub-mds-001")["shelter"]["name"] == "Garaż podziemny Centrum"
    assert get_shelter_details("NOPE-1")["error_code"] == "SHELTER_NOT_FOUND"


# ------------------------------------------------------------------- sirens


@pytest.mark.parametrize(
    "description,expected",
    [
        ("dźwięk modulowany przez 3 minuty", "alarm_announcement"),
        ("wavering rising and falling tone", "alarm_announcement"),
        ("ciągły dźwięk syreny 3 minuty", "alarm_cancellation"),
        ("one steady continuous tone", "alarm_cancellation"),
        ("komunikat o skażeniu chemicznym", "contamination_warning"),
        ("zapowiedziany test syren", "siren_test"),
        ("coś piszczało", "unknown"),
    ],
)
def test_classify_siren_description(description, expected):
    assert classify_siren_description(description) == expected


def test_explain_alarm_announcement_polish():
    r = explain_siren_signal(signal_type="alarm_announcement")
    assert r["name"] == "Ogłoszenie alarmu"
    assert r["duration_minutes"] == 3
    assert "modulowany" in r["acoustic_signal"]
    assert any("budowli ochronnej" in a for a in r["immediate_actions"])
    assert "Dz.U. 2013 poz. 96" in r["legal_basis"][0]


def test_explain_all_clear_english_from_description():
    r = explain_siren_signal(sound_description="steady continuous tone for three minutes", language="en")
    assert r["signal_type"] == "alarm_cancellation"
    assert r["classified_from_description"] is True
    assert "all-clear" in r["name"]


def test_siren_guided_errors():
    assert explain_siren_signal()["error_code"] == "INVALID_ARGUMENTS"
    r = explain_siren_signal(sound_description="dziwny dźwięk")
    assert r["error_code"] == "SIGNAL_NOT_RECOGNISED"
    assert "modulated" in r["recovery_instructions"]


# ------------------------------------------------------------------- go-bag


def test_go_bag_water_rule_3l_per_person_per_day():
    r = calculate_72h_go_bag(adults=2, children=2)
    assert r["water"]["liters_per_person_per_day"] == 3.0
    assert r["water"]["total_liters"] == 36.0
    assert r["food"]["meals_per_person"] == 9
    assert len(r["gear"]) >= 23
    assert any("Dowód osobisty" in d for d in r["documents"])


def test_go_bag_infants_and_pets():
    r = calculate_72h_go_bag(adults=2, infants=1, dogs=1, cats=1)
    w = r["water"]
    assert w["drinking_water_people_liters"] == 27.0
    assert w["infant_extra_liters"] == 3.0
    assert w["pets_liters"] == pytest.approx(3.9)
    assert any("Pieluchy" in i for i in r["special_needs_items"])
    assert any("Smycz" in i for i in r["special_needs_items"])


def test_go_bag_overload_advice_for_heavy_household():
    r = calculate_72h_go_bag(adults=1, children=4, days=7)
    assert r["carrier_load"]["over_recommended_limit"] is True
    assert "butelki filtrujące" in r["carrier_load"]["advice"]


def test_go_bag_uses_profile(tool_context):
    tool_context.state["user:household_profile"] = {"adults": 3, "seniors": 1, "chronic_medication": True}
    r = calculate_72h_go_bag(tool_context=tool_context)
    assert r["used_saved_profile"] is True
    assert r["water"]["total_liters"] == 36.0
    assert any("7 dni" in n for n in r["personalised_notes"])


@pytest.mark.parametrize("kwargs", [{"adults": 0}, {"adults": 1, "days": 30}, {"adults": -1}])
def test_go_bag_guided_validation_errors(kwargs):
    r = calculate_72h_go_bag(**kwargs)
    assert r["status"] == "error" and r["error_code"] == "INVALID_ARGUMENTS"
    assert r["problems"] if "problems" in r else r["details"]["problems"]


# ---------------------------------------------------------------- 112 triage


@pytest.mark.parametrize(
    "text",
    [
        "Mój sąsiad jest nieprzytomny i nie oddycha",
        "There is a fire in my building!",
        "Czuję gaz w mieszkaniu",
        "Zawalił się budynek, ludzie są uwięzieni",
        "Przed chwilą był wybuch obok mnie",
        "My father has severe chest pain",
    ],
)
def test_critical_situations_require_112(text, tool_context):
    r = assess_emergency_and_route_to_112(text, tool_context=tool_context)
    assert r["severity"] == "CRITICAL"
    assert r["call_112_now"] is True
    assert "112" in r["advisory_text"]
    assert tool_context.state["last_triage_severity"] == "CRITICAL"


def test_urgent_injury():
    r = assess_emergency_and_route_to_112("Moja córka złamała rękę")
    assert r["severity"] == "URGENT" and r["call_112_now"] is True


@pytest.mark.parametrize(
    "text",
    ["Co robić w razie pożaru?", "What should I do in case of a gas leak?", "Jak spakować plecak?"],
)
def test_hypothetical_or_general_questions_do_not_escalate(text):
    r = assess_emergency_and_route_to_112(text)
    assert r["call_112_now"] is False
    assert r["severity"] == "NON_EMERGENCY"
    assert "112" in r["advisory_text"]  # still reminds about 112


def test_people_injured_count_raises_severity():
    r = assess_emergency_and_route_to_112("Był wypadek na drodze", people_injured=2)
    assert r["severity"] == "URGENT"


def test_emergency_guided_error_on_empty_input():
    assert assess_emergency_and_route_to_112("")["error_code"] == "INVALID_ARGUMENTS"
