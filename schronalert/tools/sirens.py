"""Siren signal explanation tool (Polish civil protection standards)."""

from __future__ import annotations

import functools
import json
from typing import Literal, Optional

from pydantic import ValidationError

from ..config import DATA_DIR
from ..schemas import SirenExplanation, SirenQueryInput, SirenSignalType
from ..text_utils import normalize
from ._common import tool_error, validation_error

_CANCELLATION_CUES = (
    "ciagl", "jednostajn", "staly dzwiek", "stały", "odwolan", "koniec alarmu", "continuous", "steady",
    "constant", "flat tone", "all clear", "all-clear", "one long tone",
)
_ALARM_CUES = (
    "modulowan", "wznosz", "opadaj", "falujac", "zmienn", "wyje", "przerywan", "wavering", "rising",
    "falling", "up and down", "oscillat", "wailing", "ogloszenie alarmu",
)
_TEST_CUES = ("test", "probn", "proba syren", "sprawdzanie syren")
_CONTAMINATION_CUES = ("skazen", "chemiczn", "contamination", "chemical")


@functools.lru_cache(maxsize=1)
def _load_signals() -> dict:
    with open(DATA_DIR / "siren_signals.json", encoding="utf-8") as fh:
        return json.load(fh)


def classify_siren_description(description: str) -> SirenSignalType:
    """Maps a free-text description of a heard signal to a signal type."""
    text = normalize(description)
    if any(c in text for c in _TEST_CUES):
        return "siren_test"
    if "odwol" in text and any(c in text for c in _CONTAMINATION_CUES):
        return "warning_cancellation"
    if any(c in text for c in _CANCELLATION_CUES):
        return "alarm_cancellation"
    if any(c in text for c in _ALARM_CUES):
        return "alarm_announcement"
    if any(c in text for c in _CONTAMINATION_CUES):
        return "contamination_warning"
    return "unknown"


def explain_siren_signal(
    signal_type: Literal[
        "alarm_announcement",
        "alarm_cancellation",
        "contamination_warning",
        "warning_cancellation",
        "siren_test",
        "unknown",
    ] = "unknown",
    sound_description: Optional[str] = None,
    language: Literal["pl", "en"] = "pl",
) -> dict:
    """Explains a Polish civil-protection siren signal and the immediate actions to take.

    Polish standard (Rozporządzenie RM z 7.01.2013, Dz.U. 2013 poz. 96):
    a 3-minute MODULATED (rising/falling) tone announces an alarm; a 3-minute
    CONTINUOUS (steady) tone cancels the alarm (all-clear). Contamination
    warnings are broadcast via media / Alert RCB / RSO without a siren.

    Args:
        signal_type: Known signal type. Use "unknown" if the user only describes
            what they heard and pass that description in `sound_description`.
        sound_description: Free-text description of the sound, e.g. "wavering
            tone for 3 minutes" or "dźwięk ciągły". Used to classify the signal.
        language: Response language, "pl" (default) or "en".

    Returns:
        JSON with `status="ok"`, signal name, acoustic pattern, official media
        message, meaning, ordered immediate actions, official channels and legal
        basis; or a guided error asking for a clearer description.
    """
    try:
        query = SirenQueryInput(
            signal_type=signal_type, sound_description=sound_description, language=language
        )
    except ValidationError as exc:
        return validation_error(
            exc,
            "Ask the user whether the siren tone was rising-and-falling (modulated) or steady "
            "(continuous), and for how long, then call explain_siren_signal again.",
        )

    resolved: SirenSignalType = query.signal_type
    classified = False
    if resolved == "unknown" and query.sound_description:
        resolved = classify_siren_description(query.sound_description)
        classified = True
    if resolved == "unknown":
        return tool_error(
            "SIGNAL_NOT_RECOGNISED",
            "The description does not match a known Polish siren signal.",
            "Ask: 'Was the tone rising and falling (modulated) or one steady tone (continuous)? "
            "Did it last about 3 minutes?' Until clarified, advise treating an unclear signal as an "
            "alarm and following Alert RCB / RSO / Radio Lublin.",
        )

    data = _load_signals()
    sig = data["signals"][resolved]
    lang = query.language
    result = SirenExplanation(
        signal_type=resolved,
        classified_from_description=classified,
        name=sig[f"name_{lang}"],
        acoustic_signal=sig[f"acoustic_signal_{lang}"],
        duration_minutes=sig["duration_minutes"],
        media_message=sig[f"media_message_{lang}"],
        meaning=sig[f"meaning_{lang}"],
        immediate_actions=sig[f"immediate_actions_{lang}"],
        official_channels=data["official_channels"],
        legal_basis=data["legal_basis"],
        emergency_note=(
            "Jeżeli ktoś jest ranny lub zagrożone jest życie – natychmiast dzwoń 112."
            if lang == "pl"
            else "If anyone is injured or life is at risk – call 112 immediately."
        ),
    )
    return result.model_dump(mode="json")
