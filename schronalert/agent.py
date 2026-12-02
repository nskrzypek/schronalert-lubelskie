"""SchronAlert agent graph (ADK).

Orchestration (rubric: *Multi-Agent Patterns*):

    user ─► EmergencyInterceptorPlugin ──(CRITICAL)──► fixed 112 advisory (no LLM)
              │
              ▼
    schronalert_coordinator  (Coordinator / dispatcher, BALANCED model)
      ├─ AgentTool ─► shelter_finder_agent          (FAST)   find_nearest_shelters, get_shelter_details
      ├─ AgentTool ─► siren_signal_advisor_agent    (FAST)   explain_siren_signal, guidelines RAG
      ├─ AgentTool ─► go_bag_planning_pipeline      SequentialAgent (generator → critic)
      │                 ├─ go_bag_calculator_agent    (BALANCED → DEEP for complex households)
      │                 └─ go_bag_safety_reviewer_agent (BALANCED, self-evaluation)
      ├─ assess_emergency_and_route_to_112, save/get_household_profile, guidelines RAG
      ├─ notify_family_contact_with_location        (require_confirmation=True → HITL)
      └─ PreloadMemoryTool                          (long-term memory recall)
    ResponseGuardrailPlugin ─► terminology + 112 + data-notice self-evaluation

`root_agent` and `app` are exported for `adk web` / `adk run` / `adk deploy`.
"""

from __future__ import annotations

from google.adk.agents import LlmAgent, SequentialAgent
from google.adk.apps.app import App, EventsCompactionConfig
from google.adk.apps.llm_event_summarizer import LlmEventSummarizer
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.agent_tool import AgentTool
from google.adk.tools.function_tool import FunctionTool
from google.adk.tools.preload_memory_tool import PreloadMemoryTool
from google.genai import types

from .config import Settings, configure_model_credentials, get_settings
from .guardrails.plugins import EmergencyInterceptorPlugin, ResponseGuardrailPlugin
from .memory.context_window import ContextWindowManager
from .observability.telemetry_plugin import AgentOpsTelemetryPlugin
from .prompts import (
    CONSTITUTION,
    GO_BAG_CALCULATOR_INSTRUCTION,
    GO_BAG_REVIEWER_INSTRUCTION,
    SHELTER_AGENT_INSTRUCTION,
    SIREN_AGENT_INSTRUCTION,
)
from .routing import DynamicModelRouter, ModelRouter, ModelTier
from .tools import (
    assess_emergency_and_route_to_112,
    calculate_72h_go_bag,
    explain_siren_signal,
    find_nearest_shelters,
    get_household_profile,
    get_shelter_details,
    notify_family_contact_with_location,
    save_household_profile,
    search_civil_protection_guidelines,
)

ROOT_AGENT_NAME = "schronalert_coordinator"

_PRECISE = types.GenerateContentConfig(temperature=0.2, max_output_tokens=2048)


def build_root_agent(settings: Settings | None = None) -> LlmAgent:
    """Builds the full multi-agent graph for the given settings."""
    settings = settings or get_settings()
    router = ModelRouter(settings)
    dynamic_router = DynamicModelRouter(router)
    context_manager = ContextWindowManager(token_budget=settings.context_window_token_budget)

    shelter_agent = LlmAgent(
        name="shelter_finder_agent",
        model=router.model_for(ModelTier.FAST),
        description="Finds the nearest schron / ukrycie / Miejsce Doraźnego Schronienia in Lubelskie.",
        instruction=SHELTER_AGENT_INSTRUCTION,
        tools=[find_nearest_shelters, get_shelter_details],
        generate_content_config=_PRECISE,
        output_key="last_shelter_answer",
    )

    siren_agent = LlmAgent(
        name="siren_signal_advisor_agent",
        model=router.model_for(ModelTier.FAST),
        description="Explains Polish siren signals (alarm vs. all-clear) and the immediate actions.",
        instruction=SIREN_AGENT_INSTRUCTION,
        tools=[explain_siren_signal, search_civil_protection_guidelines],
        generate_content_config=_PRECISE,
    )

    go_bag_calculator = LlmAgent(
        name="go_bag_calculator_agent",
        model=router.model_for(ModelTier.BALANCED),
        description="Calculates the 72-hour go-bag (water, food, documents, gear) for a household.",
        instruction=GO_BAG_CALCULATOR_INSTRUCTION,
        tools=[calculate_72h_go_bag],
        generate_content_config=_PRECISE,
        output_key="go_bag_draft",
        before_model_callback=dynamic_router.before_model_callback,
    )

    go_bag_reviewer = LlmAgent(
        name="go_bag_safety_reviewer_agent",
        model=router.model_for(ModelTier.BALANCED),
        description="Critic that validates the draft go-bag plan against official rules.",
        instruction=GO_BAG_REVIEWER_INSTRUCTION,
        generate_content_config=_PRECISE,
        output_key="go_bag_final",
    )

    go_bag_pipeline = SequentialAgent(
        name="go_bag_planning_pipeline",
        description=(
            "Plans a 72-hour plecak ewakuacyjny: calculator drafts the plan, safety reviewer "
            "verifies it against gov.pl rules. Input: the user's request with household details."
        ),
        sub_agents=[go_bag_calculator, go_bag_reviewer],
    )

    return LlmAgent(
        name=ROOT_AGENT_NAME,
        model=router.model_for(ModelTier.BALANCED),
        description="SchronAlert coordinator for civil protection (Ochrona Ludności) in Lubelskie.",
        instruction=CONSTITUTION,
        tools=[
            assess_emergency_and_route_to_112,
            AgentTool(agent=shelter_agent),
            AgentTool(agent=siren_agent),
            AgentTool(agent=go_bag_pipeline),
            save_household_profile,
            get_household_profile,
            search_civil_protection_guidelines,
            FunctionTool(notify_family_contact_with_location, require_confirmation=True),
            PreloadMemoryTool(),
        ],
        generate_content_config=_PRECISE,
        before_model_callback=context_manager.before_model_callback,
    )


def build_plugins(extra: list[BasePlugin] | None = None) -> list[BasePlugin]:
    """Order matters: telemetry observes everything, the interceptor may short-circuit."""
    return [
        AgentOpsTelemetryPlugin(),
        EmergencyInterceptorPlugin(root_agent_name=ROOT_AGENT_NAME),
        ResponseGuardrailPlugin(root_agent_name=ROOT_AGENT_NAME),
        *(extra or []),
    ]


def build_app(settings: Settings | None = None, extra_plugins: list[BasePlugin] | None = None) -> App:
    """Builds the ADK App with plugins and event compaction."""
    settings = settings or get_settings()
    configure_model_credentials(settings)
    router = ModelRouter(settings)
    return App(
        name=settings.app_name,
        root_agent=build_root_agent(settings),
        plugins=build_plugins(extra_plugins),
        events_compaction_config=EventsCompactionConfig(
            summarizer=LlmEventSummarizer(llm=router.llm_for(ModelTier.FAST)),
            compaction_interval=settings.compaction_interval,
            overlap_size=settings.compaction_overlap,
            token_threshold=settings.compaction_token_threshold,
            event_retention_size=settings.compaction_event_retention,
        ),
    )


# Exported for `adk web .`, `adk run schronalert` and `adk deploy cloud_run`.
app = build_app()
root_agent = app.root_agent
