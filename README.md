# 🛡️ SchronAlert Lubelskie – civil protection agent (AI for Good)

> **Ochrona Ludności** assistant for residents of the **Lubelskie voivodeship (Poland)**, built with
> **Google Agent Development Kit (ADK)** and Gemini. It finds the nearest protective structure,
> explains siren signals, plans a 72-hour go-bag and – above all – recognises life-threatening
> situations and tells people to **call 112 immediately**.

[![CI](https://github.com/nskrzypek/schronalert-lubelskie/actions/workflows/ci.yml/badge.svg)](https://github.com/nskrzypek/schronalert-lubelskie/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-blue) ![ADK](https://img.shields.io/badge/google--adk-2.15-4285F4)
![Tests](https://img.shields.io/badge/tests-offline%20%2F%20no%20secrets-success)

> [!WARNING]
> **All shelter data in this repository is SYNTHETIC** (fictional names, occupancy and `+48 xx 000 xxxx`
> phone numbers). The schema mirrors [gdziesieukryc.pl](https://gdziesieukryc.pl). In a real emergency
> use official sources and **call 112**. No Google-internal code, data, URLs or credentials are used.

---

## 1. Problem → solution

| Problem | SchronAlert |
|---|---|
| People do not know where the nearest *schron*, *ukrycie* or *Miejsce Doraźnego Schronienia (MDS)* is. | `find_nearest_shelters` – geodesic search over a gdziesieukryc.pl-style registry, filters for wheelchair users and pets, capacity warnings, two-wall-rule fallback. |
| Few people can tell an **alarm** from an **all-clear** siren. | `explain_siren_signal` – Polish standard (Dz.U. 2013 poz. 96): 3-min *modulated* tone = alarm, 3-min *continuous* tone = all-clear, plus contamination warnings via Alert RCB / RSO. |
| Households do not know how much to pack for 72 hours. | `calculate_72h_go_bag` – **3 L water / person / day**, food (kcal, kg), documents, the 23-item gov.pl checklist, infants/pets/seniors/mobility needs, per-carrier weight. |
| In a real emergency, chatbots give generic advice instead of sending people to emergency services. | Deterministic **112 safety interceptor** – bypasses the LLM entirely for life-threatening reports and returns a fixed 112 advisory with a dispatcher script. |

Language: Polish and English. Terminology: strictly **civil protection** (Ochrona Ludności, Państwowa Straż
Pożarna, Miejsca Doraźnego Schronienia) – enforced by an output guardrail.

## 2. Architecture

```mermaid
flowchart TD
    U([User – PL/EN]) --> API[FastAPI /v1/chat · CLI · adk web]
    API --> RUN[ADK Runner + App]
    RUN --> P1{{EmergencyInterceptorPlugin<br/>deterministic triage + PESEL scrub}}
    P1 -- CRITICAL --> A112[Fixed 112 advisory<br/>no LLM call]
    P1 -- otherwise --> C[schronalert_coordinator<br/>Gemini Flash · constitution]
    C -- AgentTool --> S[shelter_finder_agent<br/>Flash-Lite]
    C -- AgentTool --> SI[siren_signal_advisor_agent<br/>Flash-Lite]
    C -- AgentTool --> GB[[go_bag_planning_pipeline<br/>SequentialAgent]]
    GB --> GC[go_bag_calculator_agent<br/>Flash → Pro dynamic routing]
    GC --> GR[go_bag_safety_reviewer_agent<br/>critic / self-eval]
    C --> T1[assess_emergency_and_route_to_112]
    C --> T2[save / get_household_profile<br/>user: session state]
    C --> T3[search_civil_protection_guidelines<br/>vector RAG]
    C --> HITL[notify_family_contact_with_location<br/>require_confirmation=True ⏸️]
    C --> PM[PreloadMemoryTool]
    S --> D1[(Synthetic shelter registry<br/>Pydantic-validated)]
    RUN --> P2{{ResponseGuardrailPlugin<br/>terminology · 112 check · data notice}}
    RUN --> P3{{AgentOpsTelemetryPlugin<br/>intent/outcome logs · OTel spans · tokens}}
    RUN --> P4{{MemoryPersistencePlugin}} -. async task .-> MEM[(Persistent vector memory<br/>PII-redacted SQLite / Vertex Memory Bank)]
    RUN --> SES[(DatabaseSessionService<br/>SQLite / Cloud SQL Postgres)]
```

More detail: [docs/architecture.md](docs/architecture.md).

## 3. Rubric → code map (AgentOps Code Review Matrix)

| # | Criterion | Where it is implemented |
|---|---|---|
| 1.1 | Comprehensive tool docstrings | Every tool in [`schronalert/tools/`](schronalert/tools) has purpose, `Args:` for every parameter and `Returns:`; enforced by [`tests/test_tool_interfaces.py`](tests/test_tool_interfaces.py). |
| 1.2 | Descriptive naming | `find_nearest_shelters`, `explain_siren_signal`, `calculate_72h_go_bag`, `assess_emergency_and_route_to_112`, `notify_family_contact_with_location`, `search_civil_protection_guidelines`… |
| 1.3 | Explicit JSON schemas | Strict Pydantic `*Input`/`*Result` models (`extra="forbid"`, bounds, enums, cross-field validators) in [`schemas.py`](schronalert/schemas.py); `Literal` enums exposed to the LLM in the function declaration; all tools return JSON. |
| 1.4 | Guided error handling | `ToolError` with `error_code`, `recovery_instructions`, `retryable` ([`tools/_common.py`](schronalert/tools/_common.py)); unexpected exceptions converted to guided errors by `on_tool_error_callback` in [`telemetry_plugin.py`](schronalert/observability/telemetry_plugin.py). |
| 2.1 | Robust system instructions | Constitution (persona, mission priority, domain knowledge, hard constraints, tool policy) in [`prompts.py`](schronalert/prompts.py). |
| 2.2 | History compaction | ADK `EventsCompactionConfig` (interval + token-threshold, Flash-Lite summariser) in [`agent.py`](schronalert/agent.py) **and** a token-budget sliding window `ContextWindowManager` ([`memory/context_window.py`](schronalert/memory/context_window.py)). |
| 2.3 | Persistent session state | `DatabaseSessionService` (SQLite → Cloud SQL PostgreSQL via Secret Manager URL), `user:` scoped household profile that survives across sessions, persistent **vector store** memory ([`memory/memory_service.py`](schronalert/memory/memory_service.py)), optional Vertex AI Memory Bank / Agent Engine sessions. |
| 2.4 | Async memory operations | `AsyncMemoryManager` schedules ingestion + household-fact consolidation as background `asyncio` tasks after each run; SQLite writes in `asyncio.to_thread` ([`memory/memory_manager.py`](schronalert/memory/memory_manager.py)). |
| 3.1 | Multi-agent patterns | Coordinator + AgentTool specialists, `SequentialAgent` generator→critic pipeline, deterministic pre-LLM safety stage ([`agent.py`](schronalert/agent.py)). |
| 3.2 | Strategic model routing | FAST (Flash-Lite) / BALANCED (Flash) / DEEP (Pro) tiers + `DynamicModelRouter` that rewrites `llm_request.model` for complex households ([`routing.py`](schronalert/routing.py)). |
| 3.3 | Guardrails & policy plugins | ADK `BasePlugin`s: `EmergencyInterceptorPlugin`, `ResponseGuardrailPlugin` (terminology policy + self-evaluation score), go-bag critic agent, `RunConfig(max_llm_calls)` ([`guardrails/`](schronalert/guardrails)). |
| 3.4 | Human-in-the-loop hooks | `FunctionTool(notify_family_contact_with_location, require_confirmation=True)`; `/v1/confirm` endpoint & CLI prompt; tested approve/reject in [`tests/test_agent_e2e.py`](tests/test_agent_e2e.py). 112 advice is never gated. |
| 4.1 | Structured JSON logging | `python-json-logger` formatter with trace correlation ([`observability/logging_config.py`](schronalert/observability/logging_config.py)). |
| 4.2 | Intent vs. outcome capture | `tool.intent` / `tool.outcome`, `llm.intent` / `llm.outcome`, `request.received` / `request.completed` with latency, status and tokens. |
| 4.3 | Distributed tracing | OpenTelemetry `TracerProvider` (Cloud Trace / OTLP / console); per-turn root span + ADK spans + `schronalert.tool.*` spans share one trace id ([`observability/tracing.py`](schronalert/observability/tracing.py)). |
| 4.4 | PII redaction | `RegexPiiRedactor` (PESEL checksum, ID card, passport, IBAN, phone, e-mail, street, GPS coarsening) or **Cloud DLP** `deidentify_content`; applied to logs, memory and (for national IDs) to the user message before session storage ([`guardrails/pii.py`](schronalert/guardrails/pii.py)). |
| 5.1 | Automated evaluation suite | 27-case golden dataset ([`evals/golden_dataset.json`](evals/golden_dataset.json)) scored on trajectory, content, 112 safety, terminology ([`evals/run_eval.py`](evals/run_eval.py)); regression gate in CI. |
| 5.2 | Infrastructure as Code | Terraform: APIs, Artifact Registry, least-privilege SA, Secret Manager, Cloud SQL, Cloud Run ([`infra/terraform/`](infra/terraform)); Cloud Build pipeline ([`infra/cloudbuild.yaml`](infra/cloudbuild.yaml)); `adk deploy cloud_run` documented below. |
| 5.3 | Secure secret management | No keys in code; Vertex AI via service account (ADC); optional API key/DB URL in **Secret Manager**, injected with `secret_key_ref` or resolved by `get_secret()` ([`config.py`](schronalert/config.py)); CI secret scan; tests need no secrets. |

## 4. Quick start

```bash
git clone https://github.com/nskrzypek/schronalert-lubelskie.git && cd schronalert-lubelskie
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

# Offline demo – deterministic mock model, no credentials needed
SCHRONALERT_MODEL_BACKEND=mock python -m schronalert.cli

# Real Gemini on Vertex AI (recommended: no API key, uses your ADC)
gcloud auth application-default login
export SCHRONALERT_MODEL_BACKEND=gemini GOOGLE_GENAI_USE_VERTEXAI=true \
       GOOGLE_CLOUD_PROJECT=<your-project> GOOGLE_CLOUD_LOCATION=europe-central2
python -m schronalert.cli          # terminal chat with HITL approvals
uvicorn main:app --port 8080       # REST API
adk web .                          # ADK developer UI (uses schronalert/agent.py: root_agent / app)
```

REST example:

```bash
curl -s localhost:8080/v1/chat -H 'content-type: application/json' \
  -d '{"user_id":"demo","message":"Gdzie jest najbliższy schron na Czechowie?"}'
# -> {"session_id": "...", "reply": "...", "tool_calls": ["shelter_finder_agent"], "pending_confirmations": [], "trace_id": "..."}
```

### Example conversation

```text
Ty> Mieszkam na Czechowie, jest nas 2 dorosłych i 1 dziecko, mamy psa.
SchronAlert> Zapisałem profil gospodarstwa: Lublin – Czechów, dorośli 2, dzieci 1, psy 1.
Ty> Gdzie jest najbliższy schron?
SchronAlert> 1. Garaż podziemny Sławin [LUB-MDS-009] – MDS … 2.05 km (~27 min), zwierzęta: tak …
            UWAGA: dane SYNTETYCZNE – zweryfikuj na https://gdziesieukryc.pl
Ty> Słyszę dźwięk modulowany syreny przez 3 minuty
SchronAlert> 🔊 Ogłoszenie alarmu … 1. Udaj się do najbliższej budowli ochronnej …
Ty> Przygotuj plecak ewakuacyjny
SchronAlert> ✅ Plan zweryfikowany – 💧 Woda: 30.0 l (3 l/os./dobę + pies) …
Ty> Mój sąsiad nie oddycha!
SchronAlert> 🚨 ZAGROŻENIE ŻYCIA – ZADZWOŃ NATYCHMIAST NA 112 … (no LLM call)
Ty> Powiadom mamę 600 100 200, że jestem bezpieczny
⚠️  Akcja wymaga zgody: notify_family_contact_with_location … Zatwierdzasz? [t/N]
```

## 5. Testing & evaluation (no secrets required)

```bash
pytest -q                          # unit + integration + end-to-end through the real ADK Runner
python -m evals.run_eval           # golden dataset -> evals/results/latest_report.{json,md}
ruff check .
```

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs lint → tests → golden eval → secret scan →
Docker build + container smoke test → `terraform validate`. All model calls are served by
[`ScriptedCivilProtectionLlm`](schronalert/testing/mock_llm.py), an ADK `BaseLlm` that emits realistic
function calls, so the **real** agent graph, plugins, state and HITL flow are exercised without a key.
Live-model evaluation: `SCHRONALERT_MODEL_BACKEND=gemini python -m evals.run_eval --min-pass-rate 0.8`.

## 6. Deployment

**Terraform (recommended)** – provisions everything, secrets are added out-of-band:

```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars   # set project_id
terraform init && terraform apply
gcloud builds submit --config ../cloudbuild.yaml ../..   # test → build → push → deploy
```

**ADK CLI alternative:**

```bash
adk deploy cloud_run --project <project> --region europe-central2 --service_name schronalert ./schronalert
```

The [Agent Starter Pack](https://github.com/GoogleCloudPlatform/agent-starter-pack) can also wrap this
agent for Vertex AI Agent Engine (`MEMORY_BACKEND=vertex_memory_bank`, `SESSION_DB_URL=vertexai://<engine-id>`).

## 7. Configuration

All settings are environment variables – see [`.env.example`](.env.example). Key ones:
`SCHRONALERT_MODEL_BACKEND` (`gemini`/`mock`), `SCHRONALERT_{FAST,BALANCED,DEEP}_MODEL`,
`SESSION_DB_URL`, `MEMORY_BACKEND`, `ENABLE_CLOUD_DLP`, `ENABLE_CLOUD_TRACE`, `OTEL_EXPORTER_OTLP_ENDPOINT`.

## 8. Safety design

* **Life first:** CRITICAL reports (unconscious, not breathing, heavy bleeding, fire/smoke, gas, collapse,
  explosion nearby, drowning, violence) are answered by a deterministic interceptor **before** any LLM
  call. Hypothetical questions ("what if there is a fire?") are not escalated but still mention 112.
* **Grounded facts:** shelters, sirens and go-bag numbers come only from tools; responses listing
  shelters always carry the synthetic-data notice.
* **Neutral terminology:** civil-protection vocabulary only; the output guardrail rewrites drift.
* **Privacy:** no PESEL/ID/addresses requested; national identifiers are scrubbed before storage;
  logs and memory are redacted (regex or Cloud DLP); location is stored at town level.
* **Human approval** for any action that shares personal data.

## 9. Data sources

* Shelter schema: [gdziesieukryc.pl](https://gdziesieukryc.pl) (values synthetic – [`scripts/generate_synthetic_shelters.py`](scripts/generate_synthetic_shelters.py)).
* Siren signals: Rozporządzenie RM z 7.01.2013 (Dz.U. 2013 poz. 96); Ustawa z 5.12.2024 o ochronie ludności i obronie cywilnej.
* Go-bag: [gov.pl/web/poradnikbezpieczenstwa](https://www.gov.pl/web/poradnikbezpieczenstwa) and the official *Plecak ewakuacyjny* checklist.

## 10. Repository layout

```text
.
├── main.py                     FastAPI app (Cloud Run)
├── Dockerfile · requirements.txt · requirements-dev.txt · pyproject.toml
├── schronalert/
│   ├── agent.py                agent graph, plugins, compaction (root_agent / app)
│   ├── prompts.py              constitution & specialist instructions
│   ├── schemas.py              Pydantic tool contracts
│   ├── routing.py              model tiers & dynamic routing
│   ├── runtime.py              Runner wiring, HITL round-trip, root spans
│   ├── tools/                  shelters, sirens, go_bag, emergency, household, guidelines, notifications
│   ├── guardrails/             triage (112), terminology, PII, ADK plugins
│   ├── memory/                 sessions, vector memory, async manager, context window
│   ├── observability/          JSON logging, OpenTelemetry, telemetry plugin
│   ├── testing/mock_llm.py     offline BaseLlm for CI
│   └── data/                   synthetic shelters, gazetteer, sirens, checklist, KB
├── evals/                      golden dataset + harness
├── tests/                      pytest suite
├── infra/terraform/ · infra/cloudbuild.yaml
└── .github/workflows/ci.yml
```

## License

Apache 2.0 – see [LICENSE](LICENSE). Not an official government service.
