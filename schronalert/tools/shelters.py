"""Shelter lookup tools (schron / ukrycie / Miejsce Doraźnego Schronienia)."""

from __future__ import annotations

import functools
import json
import math
import re
from dataclasses import dataclass
from typing import Optional

from google.adk.tools.tool_context import ToolContext
from pydantic import ValidationError

from ..config import DATA_DIR
from ..schemas import (
    LUBELSKIE_BBOX,
    SHELTER_CATEGORY_LABELS,
    ResolvedLocation,
    Shelter,
    ShelterMatch,
    ShelterSearchInput,
    ShelterSearchResult,
)
from ..text_utils import normalize
from ._common import (
    STATE_LAST_LOCALITY,
    get_state,
    load_household_profile,
    tool_error,
    validation_error,
)

REGION = "Lubelskie"
WALKING_SPEED_KMH = 4.5
MAX_REASONABLE_DISTANCE_KM = 25.0


@dataclass(frozen=True)
class Locality:
    name: str
    type: str
    parent: str | None
    latitude: float
    longitude: float
    aliases: tuple[str, ...]


@functools.lru_cache(maxsize=1)
def load_shelters() -> tuple[Shelter, ...]:
    """Loads and strictly validates the (synthetic) shelter registry."""
    with open(DATA_DIR / "shelters_lubelskie.json", encoding="utf-8") as fh:
        rows = json.load(fh)
    return tuple(Shelter.model_validate(r) for r in rows)


@functools.lru_cache(maxsize=1)
def load_localities() -> tuple[Locality, ...]:
    with open(DATA_DIR / "localities_lubelskie.json", encoding="utf-8") as fh:
        rows = json.load(fh)
    return tuple(
        Locality(
            name=r["name"], type=r["type"], parent=r["parent"], latitude=r["latitude"],
            longitude=r["longitude"], aliases=tuple(r.get("aliases", [])),
        )
        for r in rows
    )


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", normalize(text))).strip()


def resolve_locality(query: str) -> Locality | None:
    """Resolves a (possibly inflected, diacritics-free) Polish place name.

    Strategy: exact name/alias match -> name/alias contained in the query
    (districts win over cities, then longest key) -> 5-letter stem match.
    """
    q = _plain(query)
    if not q:
        return None
    localities = load_localities()
    candidates: list[tuple[int, int, Locality]] = []
    for loc in localities:
        keys = {_plain(loc.name), _plain(loc.name.split("–")[-1])} | {_plain(a) for a in loc.aliases}
        for key in keys:
            if not key:
                continue
            if q == key:
                return loc
            if f" {key} " in f" {q} ":
                candidates.append((1 if loc.type == "district" else 0, len(key), loc))
    if candidates:
        candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)
        return candidates[0][2]
    for word in q.split():
        if len(word) < 5:
            continue
        for loc in localities:
            if _plain(loc.name).startswith(word[:5]):
                return loc
    return None


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two WGS84 points in kilometres."""
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _in_lubelskie(lat: float, lon: float) -> bool:
    b = LUBELSKIE_BBOX
    return b["lat_min"] <= lat <= b["lat_max"] and b["lon_min"] <= lon <= b["lon_max"]


def _warnings_for(shelter: Shelter, distance_km: float) -> list[str]:
    warnings: list[str] = []
    occupancy = shelter.current_occupancy / shelter.capacity
    if occupancy >= 0.85:
        warnings.append("Obiekt prawie pełny (>85% zajętości) – rozważ alternatywę.")
    if shelter.water_supply_days < 3:
        warnings.append("Zapas wody w obiekcie < 3 doby – zabierz własną wodę (3 l/os./dobę).")
    if not shelter.generator_backup:
        warnings.append("Brak zasilania awaryjnego – zabierz latarkę i radio na baterie.")
    if distance_km > 5:
        warnings.append("Duża odległość – w razie alarmu skorzystaj z zasady dwóch ścian, jeśli nie zdążysz.")
    return warnings


def find_nearest_shelters(
    locality: Optional[str] = None,
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
    max_results: int = 3,
    require_wheelchair_access: Optional[bool] = None,
    require_pets_allowed: Optional[bool] = None,
    tool_context: Optional[ToolContext] = None,
) -> dict:
    """Finds the nearest protective structures (schron, ukrycie, MDS) in the Lubelskie voivodeship.

    Use this whenever the user asks where to shelter, for the nearest schron /
    ukrycie / Miejsce Doraźnego Schronienia, or where to go after a siren alarm.
    If neither `locality` nor coordinates are given, the locality saved in the
    user's household profile is used. Household constraints (pets, wheelchair
    users) from the saved profile are applied automatically unless overridden.

    Args:
        locality: Town, city or Lublin district in Lubelskie, in any grammatical
            form (e.g. "Lublin", "w Lublinie", "Czechów", "Zamościu").
        latitude: Optional WGS84 latitude of the user (use with `longitude`).
        longitude: Optional WGS84 longitude of the user (use with `latitude`).
        max_results: Number of shelters to return, 1-10 (default 3).
        require_wheelchair_access: Only return wheelchair-accessible structures.
            Leave empty to use the saved household profile.
        require_pets_allowed: Only return structures that accept pets. Leave
            empty to use the saved household profile.

    Returns:
        JSON with `status="ok"`, the resolved location, the nearest shelters
        (distance_km, estimated_walk_minutes, free_places, accessibility, warnings),
        fallback guidance and a synthetic-data notice; or a guided error with
        `status="error"` and `recovery_instructions`.
    """
    state = get_state(tool_context)
    profile = load_household_profile(tool_context)
    source = "gazetteer"
    if not locality and (latitude is None or longitude is None):
        locality = (profile.locality if profile else None) or state.get(STATE_LAST_LOCALITY)
        source = "session_profile"
    if require_pets_allowed is None:
        require_pets_allowed = bool(profile and profile.has_pets)
    if require_wheelchair_access is None:
        require_wheelchair_access = bool(profile and profile.needs_accessibility)

    try:
        query = ShelterSearchInput(
            locality=locality,
            latitude=latitude,
            longitude=longitude,
            max_results=max_results,
            require_wheelchair_access=require_wheelchair_access,
            require_pets_allowed=require_pets_allowed,
        )
    except ValidationError as exc:
        return validation_error(
            exc,
            "Ask the user for their town or Lublin district in the Lubelskie voivodeship "
            "(e.g. 'Lublin – Czechów', 'Zamość'), then call find_nearest_shelters again.",
        )

    if query.latitude is not None and query.longitude is not None:
        if not _in_lubelskie(query.latitude, query.longitude):
            return tool_error(
                "OUTSIDE_SERVICE_AREA",
                "The coordinates are outside the Lubelskie voivodeship.",
                "Tell the user SchronAlert covers only Lubelskie and point them to "
                "https://gdziesieukryc.pl for other regions. Ask if they meant a place in Lubelskie.",
                retryable=False,
            )
        resolved = ResolvedLocation(
            name=f"{query.latitude:.3f}, {query.longitude:.3f}",
            latitude=query.latitude, longitude=query.longitude, source="coordinates",
        )
    else:
        loc = resolve_locality(query.locality or "")
        if loc is None:
            known = sorted({loc.name.split(" – ")[0] for loc in load_localities()})
            return tool_error(
                "LOCATION_NOT_FOUND",
                f"Could not find '{query.locality}' in the Lubelskie gazetteer.",
                "Ask the user to confirm the town or Lublin district name (or share coordinates). "
                "If the place is outside Lubelskie, refer them to https://gdziesieukryc.pl.",
                known_localities=known[:25],
            )
        resolved = ResolvedLocation(
            name=loc.name, latitude=loc.latitude, longitude=loc.longitude, source=source,
        )
        if tool_context is not None:
            tool_context.state[STATE_LAST_LOCALITY] = loc.name

    candidates: list[ShelterMatch] = []
    for shelter in load_shelters():
        if shelter.voivodeship != REGION:
            continue
        if query.require_wheelchair_access and not shelter.wheelchair_accessible:
            continue
        if query.require_pets_allowed and not shelter.pets_allowed:
            continue
        if shelter.free_places < query.min_free_places:
            continue
        distance = haversine_km(resolved.latitude, resolved.longitude, shelter.latitude, shelter.longitude)
        candidates.append(
            ShelterMatch(
                id=shelter.id,
                name=shelter.name,
                category=shelter.category,
                category_label=SHELTER_CATEGORY_LABELS[shelter.category],
                city=shelter.city,
                district=shelter.district,
                address=shelter.address,
                distance_km=round(distance, 2),
                estimated_walk_minutes=max(1, round(distance / WALKING_SPEED_KMH * 60)),
                free_places=shelter.free_places,
                occupancy_percent=round(100 * shelter.current_occupancy / shelter.capacity, 1),
                wheelchair_accessible=shelter.wheelchair_accessible,
                pets_allowed=shelter.pets_allowed,
                generator_backup=shelter.generator_backup,
                water_supply_days=shelter.water_supply_days,
                contact_phone=shelter.contact_phone,
                warnings=_warnings_for(shelter, distance),
            )
        )
    candidates.sort(key=lambda m: m.distance_km)
    nearest = candidates[: query.max_results]

    if not nearest:
        return tool_error(
            "NO_MATCHING_SHELTER",
            "No protective structure matches all filters.",
            "Retry with fewer filters (e.g. require_pets_allowed=false) and tell the user which "
            "constraint was relaxed. Meanwhile advise the two-wall rule.",
            filters={"wheelchair": query.require_wheelchair_access, "pets": query.require_pets_allowed},
        )

    fallback = [
        "Jeśli nie zdążysz dotrzeć do obiektu: schroń się w pomieszczeniu bez okien, "
        "oddzielonym od zewnątrz co najmniej dwiema ścianami (zasada dwóch ścian).",
        "Śledź Alert RCB, aplikację RSO oraz Radio Lublin.",
    ]
    if nearest[0].distance_km > MAX_REASONABLE_DISTANCE_KM:
        fallback.insert(0, "Najbliższy obiekt jest daleko – skontaktuj się z urzędem gminy w sprawie lokalnych MDS.")

    result = ShelterSearchResult(
        resolved_location=resolved,
        filters_applied={
            "region": REGION,
            "require_wheelchair_access": query.require_wheelchair_access,
            "require_pets_allowed": query.require_pets_allowed,
            "min_free_places": query.min_free_places,
            "constraints_from_saved_profile": bool(profile),
        },
        shelters=nearest,
        fallback_guidance=fallback,
    )
    return result.model_dump(mode="json")


def get_shelter_details(shelter_id: str) -> dict:
    """Returns the full registry record of one protective structure by its ID.

    Use after `find_nearest_shelters` when the user asks for more details
    (capacity, generator, water supply, phone) about a specific shelter.

    Args:
        shelter_id: Shelter identifier exactly as returned by find_nearest_shelters,
            e.g. "LUB-MDS-001".

    Returns:
        JSON with `status="ok"` and the shelter record, or a guided error.
    """
    sid = (shelter_id or "").strip().upper()
    for shelter in load_shelters():
        if shelter.id == sid:
            payload = shelter.model_dump(mode="json")
            payload["free_places"] = shelter.free_places
            payload["category_label"] = SHELTER_CATEGORY_LABELS[shelter.category]
            return {"status": "ok", "shelter": payload, "data_notice": ShelterSearchResult.model_fields["data_notice"].default}
    return tool_error(
        "SHELTER_NOT_FOUND",
        f"No shelter with id '{shelter_id}'.",
        "Call find_nearest_shelters first and use one of the returned `id` values.",
    )
