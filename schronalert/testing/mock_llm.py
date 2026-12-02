"""Deterministic, offline stand-in for Gemini used by CI, tests and evals.

`ScriptedCivilProtectionLlm` implements ADK's `BaseLlm`. It looks at the tools
offered in each `LlmRequest` (so it knows which agent it is serving) and the
conversation so far, then emits realistic `function_call`s and final texts.
This lets the *real* agent graph – coordinator, AgentTools, SequentialAgent,
plugins, session state, HITL confirmation – run end-to-end in GitHub Actions
without any API key (requirement: "no hardcoded keys in CI").

It is NOT a production model; set SCHRONALERT_MODEL_BACKEND=gemini for that.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import AsyncGenerator
from typing import Any

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from ..guardrails.triage import triage_situation
from ..text_utils import detect_language, estimate_tokens, normalize
from ..tools.shelters import resolve_locality

_NUM_WORDS = {
    "jeden": 1, "jedna": 1, "jedno": 1, "jednego": 1, "one": 1, "a": 1, "an": 1,
    "dwa": 2, "dwie": 2, "dwoje": 2, "dwoch": 2, "dwojga": 2, "two": 2,
    "trzy": 3, "troje": 3, "trzech": 3, "three": 3,
    "cztery": 4, "czworo": 4, "czterech": 4, "four": 4,
    "piec": 5, "piecioro": 5, "five": 5, "szesc": 6, "six": 6,
}
_HOUSEHOLD_PATTERNS = {
    "adults": r"doros\w*|adult\w*",
    "children": r"dzieci\w*|dzieck\w*|child\w*|kids?",
    "infants": r"niemowl\w*|bobas\w*|bab(?:y|ies)|infant\w*",
    "seniors": r"senior\w*|emeryt\w*|starsz\w* osob\w*|elderly|babci\w*|dziadk\w*",
    "dogs": r"ps(?:y|a|em|ami)\b|pies\b|psow|dogs?\b",
    "cats": r"kot\w*|cats?\b",
}

_INTENT_KEYWORDS = {
    "shelter": ("schron", "ukryci", "mds", "miejsce doraznego", "shelter", "gdzie sie ukryc", "budowl",
                "hide", "najblizsz"),
    "siren": ("syren", "siren", "sygnal", "signal", "alarm", "dzwiek", "sound", "wyje", "all-clear", "all clear",
              "wailing"),
    "go_bag": ("plecak", "go-bag", "go bag", "gobag", "torba", "ewakuacyjn", "72", "zapas", "spakowac", "pack",
               "emergency kit", "checklist", "lista kontrolna"),
    "guidelines": ("blackout", "prad", "power outage", "powodz", "flood", "czad", "carbon monoxide", "ewakuacj",
                   "dwoch scian", "two-wall", "two wall", "skazen", "chemical", "pierwsza pomoc", "first aid",
                   "plan rodzinny", "family plan", "rcb", "rso", "pozar", "fire", "evacuat"),
    "notify": ("powiadom", "zawiadom", "wyslij sms", "wyslij wiadomosc", "notify", "send a message", "send sms",
               "text my", "let my"),
    "profile_recall": ("co pamietasz", "moj profil", "nasz profil", "what do you remember", "my profile",
                       "co o mnie wiesz"),
    "profile_save": ("mieszkam", "mieszkamy", "jest nas", "nas jest", "jestesmy", "i live", "we live",
                     "we are", "household", "w domu mamy", "mamy psa", "mamy kota", "rodzina"),
}


def _has(text: str, words: tuple[str, ...]) -> bool:
    return any(w in text for w in words)


# Framework-injected user contents that are not real user turns.
_INJECTED_PREFIXES = (
    "For context:",
    "[Kontekst skrócony",
    "The following content is from your previous conversations",
)
_MAX_CALLS_PER_TURN = 8


def _system_text(llm_request: LlmRequest) -> str:
    si = llm_request.config.system_instruction if llm_request.config else None
    if si is None:
        return ""
    if isinstance(si, str):
        return si
    if isinstance(si, types.Content):
        return " ".join(p.text or "" for p in si.parts or [])
    return str(si)


def parse_household(text: str) -> dict[str, int]:
    """Extracts household counts such as '2 dorosłych i 1 dziecko' / 'two adults and a dog'."""
    norm = normalize(text)
    out: dict[str, int] = {}
    numbers = "|".join(sorted(_NUM_WORDS, key=len, reverse=True))
    for field, pattern in _HOUSEHOLD_PATTERNS.items():
        m = re.search(rf"\b(\d+|{numbers})\s+(?:[a-z]+\s)?(?:{pattern})", norm)
        if m:
            token = m.group(1)
            out[field] = int(token) if token.isdigit() else _NUM_WORDS[token]
        elif field not in ("adults", "children") and re.search(rf"\b(?:{pattern})", norm):
            out[field] = 1
    days = re.search(r"(\d+)\s*(?:dni|days|doby|dob)", norm)
    if days:
        out["days"] = int(days.group(1))
    if re.search(r"wozk|wheelchair|niepelnospraw|disab", norm):
        out["mobility_impaired_members"] = 1
    return out


def _coords(text: str) -> tuple[float, float] | None:
    m = re.search(r"(-?\d{1,2}\.\d+)\s*,\s*(-?\d{1,3}\.\d+)", text)
    return (float(m.group(1)), float(m.group(2))) if m else None


class ScriptedCivilProtectionLlm(BaseLlm):
    """Rule-based mock of Gemini that drives the real SchronAlert agent graph."""

    model: str = "mock-gemini"

    @classmethod
    def supported_models(cls) -> list[str]:
        return [r"mock-.*"]

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        content = self._respond(llm_request)
        prompt_tokens = sum(
            estimate_tokens(json.dumps(c.model_dump(exclude_none=True), default=str)) for c in llm_request.contents
        ) + estimate_tokens(_system_text(llm_request))
        completion_tokens = estimate_tokens(json.dumps(content.model_dump(exclude_none=True), default=str))
        yield LlmResponse(
            content=content,
            usage_metadata=types.GenerateContentResponseUsageMetadata(
                prompt_token_count=prompt_tokens,
                candidates_token_count=completion_tokens,
                total_token_count=prompt_tokens + completion_tokens,
            ),
            finish_reason=types.FinishReason.STOP,
        )

    # ------------------------------------------------------------------ core
    def _respond(self, req: LlmRequest) -> types.Content:
        tools = set(req.tools_dict)
        user_text, calls, responses = self._turn_state(req.contents)
        lang = detect_language(user_text)

        if "shelter_finder_agent" in tools:
            return self._coordinator(user_text, calls, responses, lang)
        if "find_nearest_shelters" in tools:
            return self._specialist(
                responses, "find_nearest_shelters", lambda: self._shelter_args(user_text),
                lambda r: self._render_shelters(r, lang),
            )
        if "explain_siren_signal" in tools:
            return self._specialist(
                responses, "explain_siren_signal",
                lambda: {"signal_type": "unknown", "sound_description": user_text, "language": lang},
                lambda r: self._render_siren(r, lang),
            )
        if "calculate_72h_go_bag" in tools:
            return self._specialist(
                responses, "calculate_72h_go_bag", lambda: parse_household(user_text),
                lambda r: self._render_go_bag(r, lang),
            )
        system = _system_text(req)
        if "safety reviewer" in system:
            draft = system.split("DRAFT PLAN:", 1)[-1].strip()
            head = "✅ Plan zweryfikowany" if lang == "pl" or "Plecak" in draft else "✅ Plan verified"
            return _text(f"{head}\n\n{draft}")
        # e.g. the compaction summariser
        return _text("Podsumowanie wcześniejszej rozmowy: " + (user_text[:300] or "brak treści"))

    @staticmethod
    def _turn_state(contents: list[types.Content]):
        """Returns (last user text, function calls since then, responses since then)."""
        last_idx = 0
        user_text = ""
        for i, c in enumerate(contents):
            parts = c.parts or []
            if c.role == "user" and any(p.text for p in parts) and not any(p.function_response for p in parts):
                text = " ".join(p.text for p in parts if p.text)
                if text.startswith(_INJECTED_PREFIXES):
                    continue
                last_idx, user_text = i, text
        calls: list[str] = []
        responses: dict[str, dict] = {}
        for c in contents[last_idx + 1:]:
            for p in c.parts or []:
                if p.function_call:
                    calls.append(p.function_call.name)
                if p.function_response:
                    responses[p.function_response.name] = dict(p.function_response.response or {})
        return user_text, calls, responses

    def _specialist(self, responses, tool_name, args_fn, render_fn) -> types.Content:
        if tool_name in responses:
            return _text(render_fn(responses[tool_name]))
        return _call(tool_name, {k: v for k, v in args_fn().items() if v is not None})

    # ----------------------------------------------------------- coordinator
    def _coordinator(self, user_text: str, calls: list[str], responses: dict, lang: str) -> types.Content:
        plan = self._plan(user_text)
        if len(calls) < _MAX_CALLS_PER_TURN:
            for name, args in plan:
                if name not in calls:
                    return _call(name, args)
        if not plan:
            return _text(self._help_text(lang, out_of_scope=bool(user_text.strip())))
        sections = [self._render_coordinator_result(name, responses.get(name, {}), lang) for name, _ in plan]
        return _text("\n\n".join(s for s in sections if s))

    def _plan(self, text: str) -> list[tuple[str, dict]]:
        norm = normalize(text)
        plan: list[tuple[str, dict]] = []
        triage = triage_situation(text)
        if triage.call_112_now:
            plan.append(("assess_emergency_and_route_to_112", {"situation_description": text}))
        if _has(norm, _INTENT_KEYWORDS["profile_save"]):
            args: dict[str, Any] = {k: v for k, v in parse_household(text).items() if k != "days"}
            loc = resolve_locality(text)
            if loc:
                args["locality"] = loc.name
            if args:
                plan.append(("save_household_profile", args))
        if _has(norm, _INTENT_KEYWORDS["profile_recall"]):
            plan.append(("get_household_profile", {}))
        if _has(norm, _INTENT_KEYWORDS["notify"]):
            plan.append(("notify_family_contact_with_location", self._notify_args(text)))
            return plan
        primary = False
        if _has(norm, _INTENT_KEYWORDS["siren"]):
            plan.append(("siren_signal_advisor_agent", {"request": text}))
            primary = True
        if _has(norm, _INTENT_KEYWORDS["shelter"]):
            plan.append(("shelter_finder_agent", {"request": text}))
            primary = True
        if _has(norm, _INTENT_KEYWORDS["go_bag"]):
            plan.append(("go_bag_planning_pipeline", {"request": text}))
            primary = True
        if not primary and not triage.call_112_now and (
            _has(norm, _INTENT_KEYWORDS["guidelines"]) or triage.is_hypothetical_question
        ):
            plan.append(("search_civil_protection_guidelines", {"query": text}))
        return plan

    @staticmethod
    def _notify_args(text: str) -> dict:
        phone = re.search(r"(\+48[\s-]?)?\d{3}[\s-]?\d{3}[\s-]?\d{3}", text)
        name_match = re.search(r"(?:powiadom|zawiadom|notify|text|let)\s+(?:my\s+)?(\w+)", text, re.IGNORECASE)
        msg = re.search(r"(?:że|ze|that)\s+(.+)$", text, re.IGNORECASE)
        name = name_match.group(1) if name_match else "Kontakt"
        return {
            "contact_name": name.capitalize(),
            "contact_phone": phone.group(0) if phone else "",
            "message": (msg.group(1).strip().rstrip(".") if msg else "Jestem bezpieczny/a – SchronAlert"),
        }

    def _render_coordinator_result(self, name: str, resp: dict, lang: str) -> str:
        if resp.get("status") == "error" or "error" in resp and "status" not in resp:
            msg = resp.get("message") or resp.get("error", "")
            return f"⚠️ {msg}\n{resp.get('recovery_instructions', '')}".strip()
        if name in ("shelter_finder_agent", "siren_signal_advisor_agent", "go_bag_planning_pipeline"):
            return str(resp.get("result", "")).strip()
        if name == "assess_emergency_and_route_to_112":
            lines = [resp.get("advisory_text", "")]
            lines += [f"{i}. {a}" for i, a in enumerate(resp.get("immediate_actions", [])[:3], 1)]
            lines += [f"• {s}" for s in resp.get("dispatcher_script", [])]
            return "\n".join(lines)
        if name == "save_household_profile":
            p = resp.get("profile", {})
            return (
                f"Zapisałem profil gospodarstwa: {p.get('locality') or 'miejscowość nieznana'}, "
                f"dorośli {p.get('adults')}, dzieci {p.get('children')}, niemowlęta {p.get('infants')}, "
                f"seniorzy {p.get('seniors')}, psy {p.get('dogs')}, koty {p.get('cats')}."
                if lang == "pl" else
                f"Saved your household profile: {p.get('locality') or 'unknown town'}, adults {p.get('adults')}, "
                f"children {p.get('children')}, infants {p.get('infants')}, seniors {p.get('seniors')}, "
                f"dogs {p.get('dogs')}, cats {p.get('cats')}."
            )
        if name == "get_household_profile":
            if resp.get("status") == "empty":
                return "Nie mam jeszcze zapisanego profilu gospodarstwa." if lang == "pl" else "No saved profile yet."
            return "Pamiętam: " + json.dumps(resp.get("profile", {}), ensure_ascii=False)
        if name == "search_civil_protection_guidelines":
            passages = resp.get("passages", [])[:2]
            body = "\n".join(f"• {p['title']}: {p['text']} (źródło: {p['source']})" for p in passages)
            return ("Wskazówki z Poradnika Bezpieczeństwa:\n" if lang == "pl" else "Official guidance:\n") + body + (
                "\nW razie realnego zagrożenia życia dzwoń 112." if lang == "pl"
                else "\nIf life is in danger, call 112."
            )
        if name == "notify_family_contact_with_location":
            if resp.get("status") == "sent_simulated":
                return f"📨 Wysłano (symulacja) do: {resp.get('recipient')}: „{resp.get('message')}”."
            return "Wysyłanie wiadomości zostało anulowane." if lang == "pl" else "Message sending was cancelled."
        return json.dumps(resp, ensure_ascii=False)[:500]

    @staticmethod
    def _help_text(lang: str, out_of_scope: bool) -> str:
        if lang == "pl":
            lead = ("Mogę pomóc wyłącznie w sprawach Ochrony Ludności w województwie lubelskim. "
                    if out_of_scope else "Dzień dobry! Jestem SchronAlert. ")
            return lead + ("Mogę: 1) wskazać najbliższy schron/ukrycie/MDS, 2) wyjaśnić sygnały syren, "
                           "3) przygotować plecak ewakuacyjny na 72 h, 4) ocenić, czy trzeba dzwonić na 112.")
        lead = ("I can only help with civil-protection topics in the Lubelskie voivodeship. "
                if out_of_scope else "Hello! I am SchronAlert. ")
        return lead + ("I can: 1) find the nearest shelter / MDS, 2) explain siren signals, "
                       "3) plan a 72-hour go-bag, 4) assess whether you need to call 112.")

    # ------------------------------------------------------------ specialists
    @staticmethod
    def _shelter_args(text: str) -> dict:
        norm = normalize(text)
        args: dict[str, Any] = {}
        coords = _coords(text)
        if coords:
            args["latitude"], args["longitude"] = coords
        else:
            loc = resolve_locality(text)
            if loc:
                args["locality"] = loc.name
            else:
                # Pass the raw place name like a real LLM would; the tool validates it.
                m = re.search(r"\b(?:w|we|in|near)\s+([A-ZĄĆĘŁŃÓŚŹŻ][\wąćęłńóśźż\-]+)", text)
                if m:
                    args["locality"] = m.group(1)
        if re.search(r"wozk|wheelchair|niepelnospraw|disab", norm):
            args["require_wheelchair_access"] = True
        if re.search(r"\bpies|\bpsa\b|\bpsem|\bkot|\bdog|\bcat\b|zwierz|\bpet", norm):
            args["require_pets_allowed"] = True
        return args

    @staticmethod
    def _render_shelters(r: dict, lang: str) -> str:
        if r.get("status") == "error":
            return f"⚠️ {r.get('message')} {r.get('recovery_instructions')}"
        yes, no = ("tak", "nie") if lang == "pl" else ("yes", "no")
        head = (f"Najbliższe budowle ochronne – {r['resolved_location']['name']}:" if lang == "pl"
                else f"Nearest protective structures – {r['resolved_location']['name']}:")
        lines = [head]
        for i, s in enumerate(r.get("shelters", []), 1):
            lines.append(
                f"{i}. {s['name']} [{s['id']}] – {s['category_label']}, {s['address']}, {s['city']}: "
                f"{s['distance_km']} km (~{s['estimated_walk_minutes']} min), wolne miejsca/free: {s['free_places']}, "
                f"wózki/wheelchair: {yes if s['wheelchair_accessible'] else no}, "
                f"zwierzęta/pets: {yes if s['pets_allowed'] else no}, tel. {s['contact_phone']}"
            )
            lines += [f"   ⚠ {w}" for w in s.get("warnings", [])[:2]]
        lines.append(r["fallback_guidance"][0])
        lines.append(r["data_notice"])
        return "\n".join(lines)

    @staticmethod
    def _render_siren(r: dict, lang: str) -> str:
        if r.get("status") == "error":
            return f"⚠️ {r.get('message')} {r.get('recovery_instructions')}"
        meaning = "Znaczenie" if lang == "pl" else "Meaning"
        todo = "Co robić teraz" if lang == "pl" else "What to do now"
        lines = [f"🔊 {r['name']}: {r['acoustic_signal']}", f"{meaning}: {r['meaning']}", f"{todo}:"]
        lines += [f"{i}. {a}" for i, a in enumerate(r["immediate_actions"], 1)]
        lines.append(r["emergency_note"])
        lines.append("Źródła/Sources: " + "; ".join(r["official_channels"][:3]))
        return "\n".join(lines)

    @staticmethod
    def _render_go_bag(r: dict, lang: str) -> str:
        if r.get("status") == "error":
            return f"⚠️ {r.get('message')} {r.get('recovery_instructions')}"
        h, w, f = r["household"], r["water"], r["food"]
        essentials = [g for g in r["gear"] if g["priority"] == "essential"][:12]
        lines = [
            f"Plecak ewakuacyjny na {r['days']} dni dla {h['people_total']} os. "
            f"(dorośli {h['adults']}, dzieci {h['children']}, niemowlęta {h['infants']}, seniorzy {h['seniors']}, "
            f"psy {h['dogs']}, koty {h['cats']}):",
            f"💧 Woda: {w['total_liters']} l ({w['liters_per_person_per_day']} l/os./dobę; zwierzęta {w['pets_liters']} l, "
            f"niemowlęta +{w['infant_extra_liters']} l). {w['suggested_containers']}",
            f"🥫 Jedzenie: {f['total_kcal']} kcal, {f['meals_per_person']} posiłków/os., ~{f['estimated_food_kg']} kg"
            + (f", karma {f['pet_food_kg']} kg" if f["pet_food_kg"] else ""),
            "📄 Dokumenty: " + "; ".join(r["documents"][:5]),
            "🎒 Najważniejsze: " + "; ".join(f"{g['item']} ({g['quantity']})" for g in essentials),
        ]
        if r["special_needs_items"]:
            lines.append("➕ Potrzeby szczególne: " + "; ".join(r["special_needs_items"]))
        lines += [f"• {n}" for n in r["personalised_notes"]]
        c = r["carrier_load"]
        lines.append(f"⚖️ Szacowana waga: {c['total_estimated_kg']} kg ({c['kg_per_carrier']} kg/os.). {c['advice']}")
        lines.append("Źródło: " + r["sources"][0])
        return "\n".join(lines)


def _text(text: str) -> types.Content:
    return types.Content(role="model", parts=[types.Part(text=text)])


def _call(name: str, args: dict) -> types.Content:
    return types.Content(
        role="model",
        parts=[types.Part(function_call=types.FunctionCall(id=f"mock-{uuid.uuid4().hex[:10]}", name=name, args=args))],
    )
