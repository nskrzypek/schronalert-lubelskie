"""Small, dependency-free text helpers shared by tools and guardrails."""

from __future__ import annotations

import re
import unicodedata

_POLISH_MAP = str.maketrans({"ł": "l", "Ł": "L"})

_PL_HINT_WORDS = {
    "jest", "nie", "gdzie", "jak", "co", "czy", "mam", "jestem", "schron", "syrena",
    "najbliższy", "najblizszy", "plecak", "pomocy", "dzieci", "osoby", "osób", "proszę",
    "prosze", "się", "sie", "w", "na", "dla", "mój", "moj", "moja", "nas", "jesteśmy",
}
_EN_HINT_WORDS = {
    "the", "is", "where", "what", "how", "shelter", "siren", "nearest", "help", "my",
    "we", "are", "please", "bag", "should", "do", "i", "in", "for", "and",
}


def normalize(text: str) -> str:
    """Lower-cases, strips Polish diacritics and collapses whitespace."""
    text = (text or "").translate(_POLISH_MAP)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower()
    text = re.sub(r"[^\w\s\-+/.,!?]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def detect_language(text: str) -> str:
    """Very small heuristic language detector: returns 'pl' or 'en'."""
    if re.search(r"[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]", text or ""):
        return "pl"
    words = set(re.findall(r"[a-ząćęłńóśźż]+", (text or "").lower()))
    pl_score = len(words & _PL_HINT_WORDS)
    en_score = len(words & _EN_HINT_WORDS)
    return "en" if en_score > pl_score else "pl"


def estimate_tokens(text: str) -> int:
    """Cheap token estimate (~4 characters per token) used for budgeting."""
    return max(1, len(text or "") // 4)
