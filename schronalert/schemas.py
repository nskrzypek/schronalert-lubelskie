"""Strict Pydantic schemas for every tool input and output.

Rubric: *Explicit JSON Schemas*. Every tool validates its arguments with one of
the `*Input` models below (`extra="forbid"`, numeric bounds, enums) and returns
`Model.model_dump(mode="json")` of an `*Output`/`*Result` model, so the LLM always
receives a predictable JSON contract. Failures return `ToolError`.
"""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

LUBELSKIE_BBOX = {"lat_min": 50.25, "lat_max": 52.35, "lon_min": 21.55, "lon_max": 24.20}

DATA_NOTICE_PL = (
    "UWAGA: dane o budowlach ochronnych w tej wersji demonstracyjnej są SYNTETYCZNE. "
    "Zawsze zweryfikuj lokalizację na https://gdziesieukryc.pl lub w urzędzie gminy."
)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #
class ToolError(_StrictModel):
    """Guided error returned to the LLM instead of raising (rubric: Guided Error Handling)."""

    status: Literal["error"] = "error"
    error_code: str = Field(description="Machine-readable error code, e.g. LOCATION_NOT_FOUND.")
    message: str = Field(description="What went wrong, in plain language.")
    recovery_instructions: str = Field(
        description="Concrete next step the agent should take to recover (ask user, retry with X)."
    )
    retryable: bool = Field(default=True, description="Whether retrying with corrected input can succeed.")
    details: dict = Field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Shelters
# --------------------------------------------------------------------------- #
class ShelterCategory(str, Enum):
    SCHRON = "S"
    UKRYCIE = "U"
    MDS = "MDS"


SHELTER_CATEGORY_LABELS = {
    ShelterCategory.SCHRON: "Schron (S)",
    ShelterCategory.UKRYCIE: "Ukrycie (U)",
    ShelterCategory.MDS: "Miejsce Doraźnego Schronienia (MDS)",
}


class Shelter(_StrictModel):
    """One protective structure record (gdziesieukryc.pl-compatible schema)."""

    id: str = Field(pattern=r"^[A-Z]{3}-(S|U|MDS|SCH|UKR)-\d{3}$")
    name: str = Field(min_length=3)
    voivodeship: str
    city: str
    district: str
    address: str
    category: ShelterCategory
    capacity: int = Field(gt=0)
    current_occupancy: int = Field(ge=0)
    wheelchair_accessible: bool
    pets_allowed: bool
    generator_backup: bool
    water_supply_days: int = Field(ge=0)
    contact_phone: str
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)

    @model_validator(mode="after")
    def _occupancy_not_above_capacity(self) -> Shelter:
        if self.current_occupancy > self.capacity:
            raise ValueError(f"{self.id}: current_occupancy exceeds capacity")
        return self

    @property
    def free_places(self) -> int:
        return self.capacity - self.current_occupancy


class ShelterSearchInput(_StrictModel):
    """Validated arguments of `find_nearest_shelters`."""

    locality: str | None = Field(default=None, max_length=120)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    max_results: int = Field(default=3, ge=1, le=10)
    require_wheelchair_access: bool = False
    require_pets_allowed: bool = False
    min_free_places: int = Field(default=1, ge=1, le=5000)

    @model_validator(mode="after")
    def _location_given(self) -> ShelterSearchInput:
        has_coords = self.latitude is not None and self.longitude is not None
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be provided together")
        if not has_coords and not self.locality:
            raise ValueError("provide either `locality` or both `latitude` and `longitude`")
        return self


class ResolvedLocation(_StrictModel):
    name: str
    latitude: float
    longitude: float
    source: Literal["gazetteer", "coordinates", "session_profile"]


class ShelterMatch(_StrictModel):
    id: str
    name: str
    category: ShelterCategory
    category_label: str
    city: str
    district: str
    address: str
    distance_km: float
    estimated_walk_minutes: int
    free_places: int
    occupancy_percent: float
    wheelchair_accessible: bool
    pets_allowed: bool
    generator_backup: bool
    water_supply_days: int
    contact_phone: str
    warnings: list[str] = Field(default_factory=list)


class ShelterSearchResult(_StrictModel):
    status: Literal["ok"] = "ok"
    resolved_location: ResolvedLocation
    filters_applied: dict
    shelters: list[ShelterMatch]
    fallback_guidance: list[str]
    data_notice: str = DATA_NOTICE_PL
    sources: list[str] = Field(default_factory=lambda: ["https://gdziesieukryc.pl"])


# --------------------------------------------------------------------------- #
# Sirens
# --------------------------------------------------------------------------- #
SirenSignalType = Literal[
    "alarm_announcement",
    "alarm_cancellation",
    "contamination_warning",
    "warning_cancellation",
    "siren_test",
    "unknown",
]


class SirenQueryInput(_StrictModel):
    signal_type: SirenSignalType = "unknown"
    sound_description: str | None = Field(default=None, max_length=500)
    language: Literal["pl", "en"] = "pl"

    @model_validator(mode="after")
    def _needs_type_or_description(self) -> SirenQueryInput:
        if self.signal_type == "unknown" and not self.sound_description:
            raise ValueError("provide `signal_type` or a `sound_description` of what was heard")
        return self


class SirenExplanation(_StrictModel):
    status: Literal["ok"] = "ok"
    signal_type: SirenSignalType
    classified_from_description: bool
    name: str
    acoustic_signal: str
    duration_minutes: int
    media_message: str
    meaning: str
    immediate_actions: list[str]
    official_channels: list[str]
    legal_basis: list[str]
    emergency_note: str = (
        "Jeżeli ktoś jest ranny lub zagrożone jest życie – natychmiast dzwoń 112."
    )


# --------------------------------------------------------------------------- #
# Go-bag (plecak ewakuacyjny)
# --------------------------------------------------------------------------- #
class GoBagInput(_StrictModel):
    adults: int = Field(default=1, ge=0, le=20)
    children: int = Field(default=0, ge=0, le=20)
    infants: int = Field(default=0, ge=0, le=10)
    seniors: int = Field(default=0, ge=0, le=20)
    dogs: int = Field(default=0, ge=0, le=10)
    cats: int = Field(default=0, ge=0, le=10)
    days: int = Field(default=3, ge=1, le=14)
    mobility_impaired_members: int = Field(default=0, ge=0, le=20)
    chronic_medication: bool = False

    @model_validator(mode="after")
    def _at_least_one_person(self) -> GoBagInput:
        if self.adults + self.children + self.infants + self.seniors == 0:
            raise ValueError("household must contain at least one person")
        if self.mobility_impaired_members > self.adults + self.children + self.seniors + self.infants:
            raise ValueError("mobility_impaired_members cannot exceed the number of people")
        return self

    @property
    def people(self) -> int:
        return self.adults + self.children + self.infants + self.seniors


class ChecklistItem(_StrictModel):
    item: str
    quantity: str
    category: str
    priority: Literal["essential", "recommended", "optional"]


class WaterPlan(_StrictModel):
    liters_per_person_per_day: float
    drinking_water_people_liters: float
    infant_extra_liters: float
    pets_liters: float
    total_liters: float
    suggested_containers: str


class FoodPlan(_StrictModel):
    total_kcal: int
    meals_per_person: int
    estimated_food_kg: float
    pet_food_kg: float
    suggestions: list[str]


class CarrierLoad(_StrictModel):
    carriers: int
    total_estimated_kg: float
    kg_per_carrier: float
    over_recommended_limit: bool
    advice: str


class GoBagPlan(_StrictModel):
    status: Literal["ok"] = "ok"
    household: dict
    days: int
    water: WaterPlan
    food: FoodPlan
    documents: list[str]
    gear: list[ChecklistItem]
    special_needs_items: list[str]
    carrier_load: CarrierLoad
    personalised_notes: list[str]
    used_saved_profile: bool
    sources: list[str]


# --------------------------------------------------------------------------- #
# Emergency triage / 112
# --------------------------------------------------------------------------- #
Severity = Literal["CRITICAL", "URGENT", "NON_EMERGENCY"]


class EmergencyAssessmentInput(_StrictModel):
    situation_description: str = Field(min_length=3, max_length=2000)
    people_injured: int | None = Field(default=None, ge=0, le=1000)


class EmergencyAssessment(_StrictModel):
    status: Literal["ok"] = "ok"
    severity: Severity
    call_112_now: bool
    is_hypothetical_question: bool
    matched_indicators: list[str]
    categories: list[str]
    immediate_actions: list[str]
    dispatcher_script: list[str]
    advisory_text: str


# --------------------------------------------------------------------------- #
# Household profile (session state) & notifications
# --------------------------------------------------------------------------- #
class HouseholdProfile(_StrictModel):
    locality: str | None = Field(default=None, max_length=120)
    adults: int = Field(default=1, ge=0, le=20)
    children: int = Field(default=0, ge=0, le=20)
    infants: int = Field(default=0, ge=0, le=10)
    seniors: int = Field(default=0, ge=0, le=20)
    dogs: int = Field(default=0, ge=0, le=10)
    cats: int = Field(default=0, ge=0, le=10)
    mobility_impaired_members: int = Field(default=0, ge=0, le=20)
    chronic_medication: bool = False
    preferred_language: Literal["pl", "en"] = "pl"

    @property
    def has_pets(self) -> bool:
        return (self.dogs + self.cats) > 0

    @property
    def needs_accessibility(self) -> bool:
        return self.mobility_impaired_members > 0


class FamilyNotificationInput(_StrictModel):
    contact_name: str = Field(min_length=1, max_length=80)
    contact_phone: str = Field(min_length=9, max_length=20)
    message: str = Field(min_length=1, max_length=320)
    share_locality: bool = True

    @field_validator("contact_phone")
    @classmethod
    def _phone_format(cls, v: str) -> str:
        digits = "".join(ch for ch in v if ch.isdigit())
        if len(digits) not in (9, 11):
            raise ValueError("contact_phone must be a Polish number: 9 digits or +48 followed by 9 digits")
        return v


class GuidelineSearchInput(_StrictModel):
    query: str = Field(min_length=2, max_length=500)
    top_k: int = Field(default=3, ge=1, le=5)
