# Project Blueprint: SchronAlert (Poland Civil Protection Agent)

## Objective
Build a production-grade, public-ready civilian protection agent using ADK-Python (or standard Gemini GenAI SDK) that helps Polish residents identify emergency shelters, understand alert sirens, and prepare 72-hour evacuation bags.

## Assessment Evaluation Target (95/95 Points)
1. Tool & Interface Design: Strict Pydantic schemas, explicit error handling, and JSON return values.
2. Context & Memory: Multi-turn session state tracking user location, household constraints, and pet needs.
3. Orchestration & Logic: Supervisor pattern separating query parsing, tool execution, safety checks, and response synthesis.
4. Observability & Tracing: Structured telemetry logging tokens, tool invocations, and latency.
5. Infrastructure & CI/CD: Root-level repo, Dockerfile, and GitHub Actions workflow running tests on mock data.

## Public Safety Constraints
- Synthetic data only (no Google-internal URLs, no production endpoints, no live API keys).
- Strict safety interceptor: Immediate 112 escalation if life-threatening injury or immediate missile impact is reported.
