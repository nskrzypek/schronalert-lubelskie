"""72-hour go-bag (plecak ewakuacyjny) calculator."""

from __future__ import annotations

import functools
import json
import math
from typing import Optional

from google.adk.tools.tool_context import ToolContext
from pydantic import ValidationError

from ..config import DATA_DIR
from ..schemas import CarrierLoad, ChecklistItem, FoodPlan, GoBagInput, GoBagPlan, WaterPlan
from ._common import load_household_profile, validation_error

SOURCES = [
    "https://www.gov.pl/web/poradnikbezpieczenstwa",
    "Lista kontrolna 'Plecak ewakuacyjny' (gov.pl)",
]


@functools.lru_cache(maxsize=1)
def _load_checklist() -> dict:
    with open(DATA_DIR / "go_bag_checklist.json", encoding="utf-8") as fh:
        return json.load(fh)


def _round_up(value: float, step: float = 0.5) -> float:
    return math.ceil(value / step) * step


def calculate_72h_go_bag(
    adults: Optional[int] = None,
    children: Optional[int] = None,
    infants: Optional[int] = None,
    seniors: Optional[int] = None,
    dogs: Optional[int] = None,
    cats: Optional[int] = None,
    days: int = 3,
    mobility_impaired_members: Optional[int] = None,
    chronic_medication: Optional[bool] = None,
    tool_context: Optional[ToolContext] = None,
) -> dict:
    """Calculates a personalised 72-hour evacuation go-bag (plecak ewakuacyjny) for a household.

    Implements the official gov.pl guidance: 3 litres of drinking water per
    person per day, long-life food, essential documents and the 23-item
    government checklist, plus extra items for infants, pets, seniors and
    people with reduced mobility. Any argument left empty is taken from the
    saved household profile (see save_household_profile), else defaults.

    Args:
        adults: Number of adults aged 13-64.
        children: Number of children aged 3-12.
        infants: Number of infants aged 0-2.
        seniors: Number of seniors aged 65+.
        dogs: Number of dogs.
        cats: Number of cats.
        days: Autonomy period in days, 1-14 (default 3 = 72 hours).
        mobility_impaired_members: People using a wheelchair or with reduced mobility.
        chronic_medication: True if anyone takes regular prescription medicines.

    Returns:
        JSON with `status="ok"`: water plan (litres), food plan (kcal, kg),
        documents list, gear checklist with quantities, special-needs items,
        per-carrier weight estimate and personalised notes; or a guided error.
    """
    profile = load_household_profile(tool_context)
    used_profile = False

    def pick(value, attr, default):
        nonlocal used_profile
        if value is not None:
            return value
        if profile is not None:
            used_profile = True
            return getattr(profile, attr)
        return default

    try:
        inp = GoBagInput(
            adults=pick(adults, "adults", 1),
            children=pick(children, "children", 0),
            infants=pick(infants, "infants", 0),
            seniors=pick(seniors, "seniors", 0),
            dogs=pick(dogs, "dogs", 0),
            cats=pick(cats, "cats", 0),
            days=days,
            mobility_impaired_members=pick(mobility_impaired_members, "mobility_impaired_members", 0),
            chronic_medication=pick(chronic_medication, "chronic_medication", False),
        )
    except ValidationError as exc:
        return validation_error(
            exc,
            "Ask the user how many adults, children (3-12), infants (0-2), seniors (65+) and pets "
            "are in the household (max 20 people per group, days 1-14), then retry.",
        )

    cfg = _load_checklist()
    d = inp.days
    per_person = cfg["water_liters_per_person_per_day"]

    people_water = inp.people * per_person * d
    infant_extra = inp.infants * cfg["infant_extra_water_liters_per_day"] * d
    pets_water = (inp.dogs * cfg["water_liters_per_dog_per_day"] + inp.cats * cfg["water_liters_per_cat_per_day"]) * d
    total_water = round(people_water + infant_extra + pets_water, 1)
    bottles_15 = math.ceil(total_water / 1.5)

    water = WaterPlan(
        liters_per_person_per_day=per_person,
        drinking_water_people_liters=round(people_water, 1),
        infant_extra_liters=round(infant_extra, 1),
        pets_liters=round(pets_water, 1),
        total_liters=total_water,
        suggested_containers=(
            f"{bottles_15} butelek 1,5 l (lub kanistry 5 l) + butelka filtrująca na osobę; "
            "wodę do mycia i gotowania przechowuj dodatkowo w domu."
        ),
    )

    kcal = cfg["kcal_per_day"]
    total_kcal = d * (inp.adults * kcal["adult"] + inp.seniors * kcal["senior"]
                      + inp.children * kcal["child"] + inp.infants * kcal["infant"])
    food_kg = round(inp.people * cfg["food_kg_per_person_per_day"] * d, 1)
    pet_food_kg = round(d * (inp.dogs * cfg["pet_food_kg_per_day"]["dog"] + inp.cats * cfg["pet_food_kg_per_day"]["cat"]), 1)
    food = FoodPlan(
        total_kcal=total_kcal,
        meals_per_person=3 * d,
        estimated_food_kg=food_kg,
        pet_food_kg=pet_food_kg,
        suggestions=[
            "Konserwy z otwieraniem typu „easy open” lub z otwieraczem",
            "Sucharki, pieczywo chrupkie, batony energetyczne, orzechy, suszone owoce",
            "Gotowe dania niewymagające gotowania (min. 2 dni) – zgodnie z listą gov.pl",
            "Żywność dopasowana do diet i alergii domowników",
        ],
    )

    carriers = max(1, inp.adults + inp.seniors)
    gear: list[ChecklistItem] = []
    for item in cfg["checklist"]:
        qty = inp.people if item["per"] == "person" else 1
        if item["no"] == 8:
            qty_text = f"{3 * d * inp.people} posiłków"
        else:
            qty_text = f"{qty} szt."
        gear.append(ChecklistItem(item=item["item_pl"], quantity=qty_text, category=item["category"], priority=item["priority"]))

    special: list[str] = []
    notes: list[str] = []
    if inp.infants:
        special += [i["item_pl"] for i in cfg["infant_items"]]
        notes.append(f"Niemowlęta: dodatkowo {round(infant_extra, 1)} l wody do mleka modyfikowanego.")
    if inp.dogs or inp.cats:
        special += [i["item_pl"] for i in cfg["pet_items"]]
        notes.append("Zwierzęta: wybieraj MDS przyjmujące zwierzęta (filtr pets_allowed w wyszukiwarce schronów).")
    if inp.mobility_impaired_members:
        special += [i["item_pl"] for i in cfg["mobility_items"]]
        notes.append("Osoby o ograniczonej mobilności: wybieraj obiekty dostępne dla wózków i ustal osobę wspierającą.")
    if inp.chronic_medication or inp.seniors:
        notes.append("Leki przewlekłe: zapas na min. 7 dni + kopie recept i lista dawkowania.")
    if inp.children:
        notes.append("Dzieci: mały plecak z wodą, przekąską, kartką z danymi kontaktowymi i ulubioną zabawką.")

    base_gear_kg = cfg["base_gear_kg_per_carrier"] * carriers
    total_kg = round(total_water + food_kg + pet_food_kg + base_gear_kg, 1)
    capacity_kg = inp.adults * cfg["max_recommended_load_kg"]["adult"] + inp.seniors * cfg["max_recommended_load_kg"]["senior"]
    kg_per_carrier = round(total_kg / carriers, 1)
    over = total_kg > max(capacity_kg, 1)
    advice = (
        "Obciążenie w normie."
        if not over
        else "Za ciężko do niesienia: spakuj wodę na 1 dobę + butelki filtrujące, resztę zapasu "
             "wody trzymaj w domu lub w samochodzie; rozłóż ciężar na wszystkich dorosłych."
    )
    if inp.adults + inp.seniors == 0:
        notes.append("Brak dorosłych w gospodarstwie – ustal opiekuna, który pomoże w ewakuacji.")

    plan = GoBagPlan(
        household={
            "adults": inp.adults, "children": inp.children, "infants": inp.infants, "seniors": inp.seniors,
            "dogs": inp.dogs, "cats": inp.cats, "people_total": inp.people,
            "mobility_impaired_members": inp.mobility_impaired_members,
            "chronic_medication": inp.chronic_medication,
        },
        days=d,
        water=water,
        food=food,
        documents=[doc["item_pl"] for doc in cfg["documents"]],
        gear=gear,
        special_needs_items=special,
        carrier_load=CarrierLoad(
            carriers=carriers, total_estimated_kg=total_kg, kg_per_carrier=kg_per_carrier,
            over_recommended_limit=over, advice=advice,
        ),
        personalised_notes=notes,
        used_saved_profile=used_profile,
        sources=SOURCES,
    )
    return plan.model_dump(mode="json")
