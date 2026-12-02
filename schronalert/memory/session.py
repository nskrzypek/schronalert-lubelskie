"""Persistent session service factory."""

from __future__ import annotations

import logging
from pathlib import Path

from google.adk.sessions import BaseSessionService, InMemorySessionService

from ..config import Settings

logger = logging.getLogger("schronalert.sessions")


def build_session_service(settings: Settings) -> BaseSessionService:
    """Creates the session store.

    * `sqlite+aiosqlite:///./.data/sessions.db` (default) – persistent local DB.
    * `postgresql+asyncpg://...` – Cloud SQL in production (URL from Secret Manager).
    * `vertexai://<agent_engine_id>` – Vertex AI Agent Engine sessions.
    * `memory://` – ephemeral, used by unit tests.
    """
    url = settings.session_db_url
    if url.startswith("memory://"):
        return InMemorySessionService()
    if url.startswith("vertexai://"):  # pragma: no cover - requires GCP
        from google.adk.sessions import VertexAiSessionService

        return VertexAiSessionService(
            project=settings.google_cloud_project,
            location=settings.google_cloud_location,
            agent_engine_id=url.removeprefix("vertexai://") or settings.agent_engine_id,
        )
    from google.adk.sessions import DatabaseSessionService

    if url.startswith("sqlite"):
        db_file = url.split(":///", 1)[-1]
        if db_file and db_file != ":memory:":
            Path(db_file).parent.mkdir(parents=True, exist_ok=True)
    logger.info("sessions.database", extra={"dialect": url.split(":", 1)[0]})
    return DatabaseSessionService(db_url=url)
