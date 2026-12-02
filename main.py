"""FastAPI entry point (Cloud Run).

Endpoints:
  GET  /healthz                  liveness probe
  POST /v1/chat                  one user turn  -> reply (+ pending HITL confirmations)
  POST /v1/confirm               approve / reject a pending high-stakes tool call
  GET  /metrics                  in-process AgentOps counters (tool calls, tokens, latency)
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from schronalert.observability.telemetry_plugin import METRICS
from schronalert.runtime import SchronAlertService

service: SchronAlertService | None = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    global service
    service = SchronAlertService()
    yield
    await service.shutdown()


app = FastAPI(
    title="SchronAlert – Lubelskie civil protection agent",
    version="1.0.0",
    description="AI-for-Good civil protection (Ochrona Ludności) assistant. Shelter data is synthetic.",
    lifespan=lifespan,
)


class ChatRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")
    message: str = Field(min_length=1, max_length=4000)
    session_id: str | None = Field(default=None, max_length=64)


class ConfirmRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")
    session_id: str = Field(min_length=1, max_length=64)
    confirmation_id: str = Field(min_length=1, max_length=128)
    approved: bool


def _svc() -> SchronAlertService:
    if service is None:
        raise HTTPException(status_code=503, detail="Service is starting")
    return service


@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok"}


@app.post("/v1/chat")
async def chat(req: ChatRequest) -> dict:
    result = await _svc().chat(req.user_id, req.message, req.session_id)
    return result.to_dict()


@app.post("/v1/confirm")
async def confirm(req: ConfirmRequest) -> dict:
    result = await _svc().confirm(req.user_id, req.session_id, req.confirmation_id, req.approved)
    return result.to_dict()


@app.get("/metrics")
async def metrics() -> dict:
    return METRICS.snapshot()
