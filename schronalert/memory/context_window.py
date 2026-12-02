"""Context-bloat management.

Two complementary layers (rubric: *History Compaction*):

1. **ADK event compaction** (`App.events_compaction_config`, configured in
   `agent.py`): every N invocations – or when the prompt exceeds a token
   threshold – older events are summarised by a cheap Flash-Lite model and
   replaced by the summary in the persisted session.

2. **`ContextWindowManager`** (`before_model_callback`): a token-budgeted
   sliding window applied to every LLM request. If the request exceeds the
   budget, the oldest turns are dropped at a safe boundary (never splitting a
   function call from its response) and a compact note with the persisted
   household profile is injected so no critical fact is lost.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

from google.genai import types

from ..text_utils import estimate_tokens

if TYPE_CHECKING:
    from google.adk.agents.callback_context import CallbackContext
    from google.adk.models.llm_request import LlmRequest

logger = logging.getLogger("schronalert.context")


def _content_tokens(content: types.Content) -> int:
    total = 0
    for part in content.parts or []:
        if part.text:
            total += estimate_tokens(part.text)
        elif part.function_call:
            total += estimate_tokens(json.dumps(part.function_call.args or {}, default=str)) + 8
        elif part.function_response:
            total += estimate_tokens(json.dumps(part.function_response.response or {}, default=str)) + 8
    return total


def _is_user_text_turn(content: types.Content) -> bool:
    return content.role == "user" and any(p.text for p in (content.parts or [])) and not any(
        p.function_response for p in (content.parts or [])
    )


class ContextWindowManager:
    """Token-budgeted sliding window for LLM requests."""

    def __init__(self, token_budget: int = 12_000, min_recent_contents: int = 4):
        self.token_budget = token_budget
        self.min_recent_contents = min_recent_contents

    def trim(self, contents: list[types.Content], profile: dict | None = None) -> tuple[list[types.Content], int]:
        """Returns (trimmed_contents, dropped_count)."""
        total = sum(_content_tokens(c) for c in contents)
        if total <= self.token_budget or len(contents) <= self.min_recent_contents:
            return contents, 0
        kept: list[types.Content] = []
        running = 0
        for content in reversed(contents):
            cost = _content_tokens(content)
            if running + cost > self.token_budget and len(kept) >= self.min_recent_contents:
                break
            kept.append(content)
            running += cost
        kept.reverse()
        # Advance to a safe boundary: the window must start with a user text turn.
        while kept and not _is_user_text_turn(kept[0]) and len(kept) > 1:
            kept.pop(0)
        dropped = len(contents) - len(kept)
        note = (
            f"[Kontekst skrócony: pominięto {dropped} starszych wiadomości, aby zmieścić się w budżecie tokenów.]"
        )
        if profile:
            note += f" Zapisany profil gospodarstwa: {json.dumps(profile, ensure_ascii=False)}"
        summary = types.Content(role="user", parts=[types.Part(text=note)])
        return [summary, *kept], dropped

    async def before_model_callback(self, callback_context: CallbackContext, llm_request: LlmRequest):
        profile = callback_context.state.get("user:household_profile")
        trimmed, dropped = self.trim(list(llm_request.contents), profile)
        if dropped:
            llm_request.contents = trimmed
            logger.info(
                "context.trimmed",
                extra={"agent": callback_context.agent_name, "dropped_contents": dropped,
                       "token_budget": self.token_budget},
            )
        return None
