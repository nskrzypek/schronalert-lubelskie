"""Terminology neutrality policy.

SchronAlert speaks the language of Polish civil protection (Ochrona Ludności,
Państwowa Straż Pożarna, Miejsca Doraźnego Schronienia) – never military/combat
vocabulary. This module rewrites model output that drifts into combat terms
and reports what was replaced so it can be logged and evaluated.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# (pattern, replacement). Order matters: longer phrases first.
_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    # Polish
    (r"\batak(?:u|iem)? rakietow\w*", "zagrożenie z powietrza"),
    (r"\bnalot(?:u|em|y|ów)?\b", "zagrożenie z powietrza"),
    (r"\bostrza[łl]\w*", "zagrożenie"),
    (r"\bbombardowan\w*", "zagrożenie"),
    (r"\bstref\w* (?:działań wojennych|walk|działań zbrojnych)", "obszar zagrożenia"),
    (r"\bdziała\w* (?:wojenn|bojow|zbrojn)\w*", "sytuacja kryzysowa"),
    (r"\bbunk(?:ier|ra|rze|rów|ry)\b", "schron"),
    (r"\bnieprzyjaci\w*|\bwr[óo]g\w*", "zagrożenie"),
    # English
    (r"\bmissile (?:strike|attack)s?\b", "airborne threat"),
    (r"\bair[- ]raids?\b", "airborne-threat alarm"),
    (r"\bbomb(?:ing|ardment)s?\b", "hazard"),
    (r"\bshelling\b", "hazard"),
    (r"\b(?:combat|war) zones?\b|\bbattlefields?\b", "affected area"),
    (r"\bbunkers?\b", "shelter"),
    (r"\benem(?:y|ies)\b", "threat"),
)

_COMPILED = tuple((re.compile(p, re.IGNORECASE), r) for p, r in _REPLACEMENTS)

PREFERRED_TERMS = {
    "Ochrona Ludności": "civil protection (Polish system)",
    "Państwowa Straż Pożarna (PSP)": "State Fire Service",
    "Miejsce Doraźnego Schronienia (MDS)": "Temporary Shelter Place",
    "budowla ochronna": "protective structure",
    "schron / ukrycie": "shelter / hideout",
}


@dataclass
class TerminologyResult:
    text: str
    replaced_terms: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.replaced_terms)


def enforce_civil_terminology(text: str) -> TerminologyResult:
    """Replaces military/combat vocabulary with civil-protection terminology."""
    replaced: list[str] = []
    out = text or ""
    for regex, replacement in _COMPILED:
        def _sub(match: re.Match[str], _r: str = replacement) -> str:
            replaced.append(match.group(0))
            return _r
        out = regex.sub(_sub, out)
    return TerminologyResult(text=out, replaced_terms=replaced)
