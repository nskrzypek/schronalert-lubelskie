"""Strategic model routing.

Rubric: *Strategic Model Routing*. Each agent is pinned to the cheapest model
tier that can do its job, and the go-bag calculator escalates dynamically:

| Tier      | Default model            | Used by                                              |
|-----------|--------------------------|------------------------------------------------------|
| FAST      | gemini-2.5-flash-lite    | shelter & siren specialists, compaction summariser   |
| BALANCED  | gemini-2.5-flash         | coordinator, go-bag calculator, safety reviewer      |
| DEEP      | gemini-2.5-pro           | go-bag planning for complex households (dynamic)     |

`DynamicModelRouter.before_model_callback` rewrites `llm_request.model` to the
DEEP tier when the household is large or has several special needs, and logs
every routing decision.
"""

from __future__ import annotations

import logging
from enum import Enum
from typing import TYPE_CHECKING

from google.adk.models.base_llm import BaseLlm

from .config import Settings

if TYPE_CHECKING:
    from google.adk.agents.callback_context import CallbackContext
    from google.adk.models.llm_request import LlmRequest

logger = logging.getLogger("schronalert.routing")


class ModelTier(str, Enum):
    FAST = "fast"
    BALANCED = "balanced"
    DEEP = "deep"


class ModelRouter:
    """Maps tiers to concrete models (or to the offline mock in CI)."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._mock: BaseLlm | None = None

    def model_name(self, tier: ModelTier) -> str:
        return {
            ModelTier.FAST: self.settings.fast_model,
            ModelTier.BALANCED: self.settings.balanced_model,
            ModelTier.DEEP: self.settings.deep_model,
        }[tier]

    def model_for(self, tier: ModelTier) -> str | BaseLlm:
        """Returns a model name for Gemini, or the deterministic mock LLM in mock mode."""
        if self.settings.is_mock:
            from .testing.mock_llm import ScriptedCivilProtectionLlm

            return ScriptedCivilProtectionLlm(model=f"mock-{self.model_name(tier)}")
        return self.model_name(tier)

    def llm_for(self, tier: ModelTier) -> BaseLlm:
        """Returns a BaseLlm instance (needed e.g. by the compaction summariser)."""
        model = self.model_for(tier)
        if isinstance(model, BaseLlm):
            return model
        from google.adk.models.google_llm import Gemini

        return Gemini(model=model)


def household_complexity(profile: dict | None) -> int:
    """Scores how complex a go-bag plan is (0 = trivial)."""
    if not profile:
        return 0
    people = sum(int(profile.get(k, 0) or 0) for k in ("adults", "children", "infants", "seniors"))
    score = max(0, people - 4)
    score += 2 * int(profile.get("infants", 0) or 0)
    score += 2 * int(profile.get("mobility_impaired_members", 0) or 0)
    score += 1 if profile.get("chronic_medication") else 0
    score += 1 if (int(profile.get("dogs", 0) or 0) + int(profile.get("cats", 0) or 0)) > 0 else 0
    return score


class DynamicModelRouter:
    """before_model_callback that escalates complex planning to the DEEP tier."""

    def __init__(self, router: ModelRouter, threshold: int = 5):
        self.router = router
        self.threshold = threshold

    def select_tier(self, profile: dict | None) -> ModelTier:
        return ModelTier.DEEP if household_complexity(profile) >= self.threshold else ModelTier.BALANCED

    async def before_model_callback(self, callback_context: CallbackContext, llm_request: LlmRequest):
        profile = callback_context.state.get("user:household_profile")
        tier = self.select_tier(profile)
        target = self.router.model_name(tier)
        if not self.router.settings.is_mock and llm_request.model != target:
            llm_request.model = target
        logger.info(
            "routing.decision",
            extra={"agent": callback_context.agent_name, "tier": tier.value, "model": target,
                   "complexity": household_complexity(profile)},
        )
        return None
