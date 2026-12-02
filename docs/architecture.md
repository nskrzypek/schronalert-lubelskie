# SchronAlert – architecture notes

## Request lifecycle

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant API as FastAPI / CLI
    participant R as ADK Runner
    participant I as EmergencyInterceptorPlugin
    participant C as Coordinator (Flash)
    participant S as Specialist AgentTool
    participant T as Tool (Pydantic)
    participant G as ResponseGuardrailPlugin
    participant M as AsyncMemoryManager

    U->>API: message
    API->>R: run_async (root span schronalert.chat_turn)
    R->>I: on_user_message (scrub PESEL/ID) + before_agent (triage)
    alt CRITICAL (life-threatening, real)
        I-->>U: fixed 112 advisory (no LLM)
    else
        R->>C: LLM call (constitution + context window + preloaded memory)
        C->>S: AgentTool(request)
        S->>T: function_call (validated args)
        T-->>S: JSON result or guided ToolError
        S-->>C: specialist answer
        C->>G: final text → terminology / 112 / data-notice self-eval
        G-->>U: reply
    end
    R-)M: after_run → background ingestion (redacted, embedded, persisted)
```

## Patterns

| Pattern | Where |
|---|---|
| Coordinator / dispatcher | `schronalert_coordinator` delegates to specialists via `AgentTool`, keeping control of the dialogue and the final synthesis. |
| Sequential pipeline + generator/critic | `go_bag_planning_pipeline` = calculator (`output_key=go_bag_draft`) → safety reviewer (reads `{go_bag_draft?}`). |
| Deterministic safety stage | `EmergencyInterceptorPlugin.before_agent_callback` returns content → ADK skips the agent. |
| Human-in-the-loop | `require_confirmation=True` → ADK emits `adk_request_confirmation`; `SchronAlertService.confirm()` returns a `ToolConfirmation`. |
| Tiered model routing | FAST for lookups, BALANCED for orchestration/planning, DEEP for complex households (`DynamicModelRouter`). |

## State model

| Key | Scope | Purpose |
|---|---|---|
| `user:household_profile` | user (persists across sessions) | locality (town level), household members, pets, needs |
| `user:last_locality` | user | last resolved town/district |
| `last_triage_severity` | session | last triage outcome |
| `temp:triage_severity`, `temp:tool_triage_severity` | invocation | read by the self-evaluation guardrail |
| `go_bag_draft`, `go_bag_final`, `last_shelter_answer` | session | specialist outputs |
| `safety_escalations_count` | session | number of 112 bypasses |

## Observability events

`request.received` → `agent.start` → `llm.intent` → `llm.outcome` (tokens, planned tool calls, latency) →
`tool.intent` (redacted args) → `tool.outcome` (status, counts, latency) → `guardrail.self_eval` →
`request.completed` (latency, token totals) → `memory.ingested` / `memory.job_completed`.
Safety-specific: `safety.escalation_112`, `pii.input_scrubbed`, `guardrail.terminology_rewrite`,
`hitl.decision`, `hitl.action_executed`, `routing.decision`, `context.trimmed`.
