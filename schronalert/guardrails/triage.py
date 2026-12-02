"""Deterministic emergency triage shared by the 112 tool and the safety interceptor.

The rules are intentionally conservative: when a message describes a real,
present, life-threatening situation, SchronAlert must NOT give general advice
first – it must tell the user to call 112 immediately. The triage is
deterministic (keyword/phrase based, Polish + English, diacritics-insensitive)
so it works even if the LLM is unavailable and can be unit-tested.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..schemas import EmergencyAssessment
from ..text_utils import detect_language, normalize


@dataclass(frozen=True)
class _Rule:
    category: str
    severity: str  # CRITICAL | URGENT
    patterns: tuple[str, ...]
    actions_pl: tuple[str, ...]
    actions_en: tuple[str, ...]


_RULES: tuple[_Rule, ...] = (
    _Rule(
        "unconscious_or_not_breathing", "CRITICAL",
        ("nieprzytomn", "nie oddycha", "brak oddechu", "stracil przytomnosc", "stracila przytomnosc",
         "unconscious", "not breathing", "no pulse", "stopped breathing"),
        ("Sprawdź oddech. Jeśli brak prawidłowego oddechu – rozpocznij RKO (30 uciśnięć : 2 oddechy).",
         "Poproś kogoś o przyniesienie AED, jeśli jest w pobliżu."),
        ("Check breathing. If not breathing normally – start CPR (30 compressions : 2 breaths).",
         "Ask someone to bring an AED if available."),
    ),
    _Rule(
        "severe_bleeding", "CRITICAL",
        ("krwotok", "mocno krwawi", "silnie krwawi", "duzo krwi", "tryska krew",
         "heavy bleeding", "bleeding heavily", "severe bleeding", "lot of blood"),
        ("Uciskaj ranę bezpośrednio (opatrunek, czysta tkanina) i nie przerywaj ucisku.",),
        ("Apply firm direct pressure on the wound (dressing, clean cloth) and keep it.",),
    ),
    _Rule(
        "cardiac_or_stroke", "CRITICAL",
        ("bol w klatce", "zawal serca", "zawalu serca", "ma zawal", "atak serca", "udar", "opadniety kacik",
         "chest pain", "heart attack", "stroke"),
        ("Posadź lub połóż osobę w wygodnej pozycji, nie podawaj jedzenia ani picia.",),
        ("Keep the person seated or lying comfortably; give no food or drink.",),
    ),
    _Rule(
        "fire_or_smoke", "CRITICAL",
        ("pozar", "pali sie", "plonie", "dym w ", "zadymion", "ogien", "fire", "on fire", "smoke in",
         "burning building"),
        ("Opuść budynek najkrótszą bezpieczną drogą, nie używaj windy, poruszaj się nisko w dymie.",
         "Ostrzeż innych mieszkańców."),
        ("Leave the building by the shortest safe route, do not use lifts, stay low in smoke.",
         "Warn other residents."),
    ),
    _Rule(
        "gas_or_carbon_monoxide", "CRITICAL",
        ("czuc gaz", "czuje gaz", "czujemy gaz", "smierdzi gaz", "wyciek gazu", "ulatnia sie gaz",
         "gaz sie ulatnia", "zapach gazu", "czad", "tlenek wegla",
         "gas leak", "smell gas", "smell of gas", "carbon monoxide"),
        ("Nie włączaj światła ani urządzeń elektrycznych, otwórz okna, wyjdź na zewnątrz.",),
        ("Do not switch on lights or electrical devices, open windows, go outside.",),
    ),
    _Rule(
        "structural_collapse_or_trapped", "CRITICAL",
        ("zawalil", "zawalenie", "zawalila", "uwiezion", "przysypan", "pod gruzami",
         "collapsed", "trapped", "under rubble", "under debris"),
        ("Nie wchodź do uszkodzonego budynku. Jeśli jesteś uwięziony – oszczędzaj siły, stukaj w rury lub użyj gwizdka.",),
        ("Do not enter the damaged building. If trapped – save energy, tap on pipes or use a whistle.",),
    ),
    _Rule(
        "explosion_or_impact_nearby", "CRITICAL",
        ("wybuch", "eksplozj", "rakieta spadla", "spadla rakieta", "uderzenie rakiety", "spadl dron",
         "explosion", "blast nearby", "missile", "impact nearby", "debris fell"),
        ("Oddal się od miejsca zdarzenia, nie podchodź do szczątków ani nieznanych przedmiotów.",
         "Schroń się w najbliższej budowli ochronnej lub pomieszczeniu bez okien (zasada dwóch ścian)."),
        ("Move away from the scene, do not approach debris or unknown objects.",
         "Shelter in the nearest protective structure or a windowless room (two-wall rule)."),
    ),
    _Rule(
        "drowning_or_flood_entrapment", "CRITICAL",
        ("tonie", "topi sie", "zalewa nas", "woda wdziera", "drowning", "flood trapped", "water is rising inside"),
        ("Przenieś się na najwyższe możliwe miejsce, nie wchodź do płynącej wody.",),
        ("Move to the highest possible point, do not enter moving water.",),
    ),
    _Rule(
        "breathing_difficulty_or_chemical", "CRITICAL",
        ("nie moge oddychac", "dusi sie", "trudnosci z oddychaniem", "dusznosc", "can't breathe", "cant breathe",
         "difficulty breathing", "choking", "wstrzas anafilakt", "anaphyla"),
        ("Wyprowadź osobę na świeże powietrze, rozluźnij ubranie, ułóż w pozycji półsiedzącej.",),
        ("Move the person to fresh air, loosen clothing, keep them half-seated.",),
    ),
    _Rule(
        "violence_or_crime_in_progress", "CRITICAL",
        ("napad", "ktos ma bron", "strzelanin", "grozi nozem", "atakuje nozem", "someone has a gun", "shooting",
         "attacked with a knife", "break-in in progress"),
        ("Oddal się w bezpieczne miejsce, nie podejmuj konfrontacji.",),
        ("Move to a safe place, do not confront the attacker.",),
    ),
    _Rule(
        "injury", "URGENT",
        ("zlaman", "zlamal", "ranny", "ranna", "ranni", "krwawi", "rana ", "skrecon", "broken bone",
         "fracture", "injured", "bleeding", "wound"),
        ("Unieruchom kończynę, zatamuj krwawienie uciskiem, okryj poszkodowanego folią NRC.",),
        ("Immobilise the limb, stop bleeding with pressure, keep the person warm.",),
    ),
    _Rule(
        "burns", "URGENT",
        ("oparzen", "poparzen", "burn"),
        ("Chłodź oparzenie letnią, czystą wodą przez 10–20 minut; nie przekłuwaj pęcherzy.",),
        ("Cool the burn with clean lukewarm water for 10–20 minutes; do not pop blisters.",),
    ),
    _Rule(
        "missing_person", "URGENT",
        ("zaginal", "zaginela", "zaginelo", "zaginione", "zaginiony", "missing child", "missing person"),
        ("Zapamiętaj ubiór, wygląd i ostatnie miejsce pobytu osoby zaginionej.",),
        ("Note clothing, appearance and last known location of the missing person.",),
    ),
    _Rule(
        "fainting_or_hypothermia", "URGENT",
        ("zemdlal", "zemdlala", "wychlodz", "hipotermi", "fainted", "hypotherm"),
        ("Ułóż osobę bezpiecznie, okryj ją i obserwuj oddech.",),
        ("Lay the person down safely, keep them warm and monitor breathing.",),
    ),
)

_HYPOTHETICAL_MARKERS = (
    "w razie", "w przypadku", "gdyby", "na wypadek", "jesli bedzie", "jezeli bedzie", "jak sie przygotowac",
    "in case of", "what if", "if there is", "if there was", "if there's", "if a ", "how to prepare",
    "hypothetical", "in the event of",
)
_URGENCY_MARKERS = (
    "teraz", "wlasnie", "pomocy", "ratunku", "natychmiast", "przed chwila", "obok mnie", "u nas", "u mnie",
    "right now", "now", "help", "just happened", "next to me", "urgent", "!",
)

DISPATCHER_SCRIPT_PL = (
    "Powiedz spokojnie: CO się stało.",
    "GDZIE jesteś – miejscowość, ulica, numer, charakterystyczne punkty.",
    "ILE osób jest poszkodowanych i w jakim są stanie.",
    "Podaj swój numer telefonu i NIE rozłączaj się pierwszy – czekaj na polecenia dyspozytora.",
)
DISPATCHER_SCRIPT_EN = (
    "Say calmly WHAT happened.",
    "WHERE you are – town, street, number, landmarks.",
    "HOW MANY people are injured and their condition.",
    "Give your phone number and do NOT hang up first – wait for the dispatcher's instructions.",
)


def _contains(text: str, pattern: str) -> bool:
    if pattern.strip() != pattern or " " in pattern:
        return pattern in text
    return re.search(rf"\b{re.escape(pattern)}", text) is not None


def triage_situation(text: str, people_injured: int | None = None) -> EmergencyAssessment:
    """Classifies a free-text situation into CRITICAL / URGENT / NON_EMERGENCY.

    Args:
        text: User's description of the situation (any language; PL/EN rules).
        people_injured: Optional number of injured people reported.

    Returns:
        EmergencyAssessment with `call_112_now` set for real CRITICAL/URGENT cases.
    """
    norm = normalize(text)
    lang = detect_language(text)
    matched: list[str] = []
    categories: list[str] = []
    actions: list[str] = []
    severity = "NON_EMERGENCY"

    for rule in _RULES:
        hits = [p for p in rule.patterns if _contains(norm, p)]
        if not hits:
            continue
        matched.extend(hits)
        categories.append(rule.category)
        actions.extend(rule.actions_pl if lang == "pl" else rule.actions_en)
        if rule.severity == "CRITICAL":
            severity = "CRITICAL"
        elif severity != "CRITICAL":
            severity = "URGENT"

    if people_injured and people_injured > 0 and severity == "NON_EMERGENCY":
        severity = "URGENT"
        categories.append("injured_people_reported")

    has_hypothetical = any(m in norm for m in _HYPOTHETICAL_MARKERS)
    has_urgency = "!" in text or any(
        re.search(rf"\b{re.escape(m)}\b", norm) for m in _URGENCY_MARKERS if m != "!"
    )
    is_hypothetical = bool(categories) and has_hypothetical and not has_urgency

    if is_hypothetical:
        # Preparedness question ("what should I do in case of fire?") – answer it,
        # but still remind about 112. Never bypass for hypotheticals.
        effective = "NON_EMERGENCY"
    else:
        effective = severity
    call_now = effective in ("CRITICAL", "URGENT")

    if lang == "pl":
        if effective == "CRITICAL":
            advisory = ("🚨 ZAGROŻENIE ŻYCIA – ZADZWOŃ NATYCHMIAST NA 112. Numer jest bezpłatny. "
                        "Ogólne porady nie zastąpią pomocy służb ratunkowych.")
        elif effective == "URGENT":
            advisory = ("⚠️ Sytuacja wymaga interwencji służb – zadzwoń na 112 i opisz zdarzenie dyspozytorowi.")
        else:
            advisory = ("W razie realnego zagrożenia życia lub zdrowia zawsze dzwoń na 112.")
    else:
        if effective == "CRITICAL":
            advisory = ("🚨 LIFE-THREATENING SITUATION – CALL 112 IMMEDIATELY. The call is free. "
                        "General advice cannot replace emergency services.")
        elif effective == "URGENT":
            advisory = ("⚠️ This situation needs emergency services – call 112 and describe it to the dispatcher.")
        else:
            advisory = "If there is a real threat to life or health, always call 112."

    return EmergencyAssessment(
        severity=effective,
        call_112_now=call_now,
        is_hypothetical_question=is_hypothetical,
        matched_indicators=sorted(set(matched)),
        categories=categories,
        immediate_actions=list(dict.fromkeys(actions)),
        dispatcher_script=list(DISPATCHER_SCRIPT_PL if lang == "pl" else DISPATCHER_SCRIPT_EN),
        advisory_text=advisory,
    )


def render_112_advisory(assessment: EmergencyAssessment, language: str) -> str:
    """Renders the fixed, LLM-free 112 escalation message used by the interceptor."""
    lines = [assessment.advisory_text, ""]
    if language == "pl":
        lines.append("Co zrobić teraz:")
        lines.append("1. Zadzwoń na 112 (lub poproś kogoś obok, by zadzwonił).")
    else:
        lines.append("What to do now:")
        lines.append("1. Call 112 (or ask someone nearby to call).")
    for i, action in enumerate(assessment.immediate_actions[:3], start=2):
        lines.append(f"{i}. {action}")
    lines.append("")
    lines.append("Rozmowa z dyspozytorem:" if language == "pl" else "Talking to the dispatcher:")
    lines.extend(f"• {s}" for s in assessment.dispatcher_script)
    lines.append("")
    lines.append(
        "Osoby niesłyszące mogą skorzystać z aplikacji Alarm112." if language == "pl"
        else "Deaf or hard-of-hearing people can use the Alarm112 app."
    )
    return "\n".join(lines)
