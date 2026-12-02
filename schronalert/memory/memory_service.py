"""Persistent, PII-safe long-term memory service for ADK.

`PersistentVectorMemoryService` implements ADK's `BaseMemoryService` on top of
`SqliteVectorStore`. Before anything is stored, every text is passed through
the PII redactor (PESEL, phone, e-mail, addresses, precise coordinates...).
Writes run in a worker thread (`asyncio.to_thread`) so the event loop – and
the user-facing response – is never blocked.

Production alternative: `VertexAiMemoryBankService` (MEMORY_BACKEND=vertex_memory_bank).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from google.adk.memory import InMemoryMemoryService
from google.adk.memory.base_memory_service import BaseMemoryService, SearchMemoryResponse
from google.adk.memory.memory_entry import MemoryEntry
from google.genai import types

from ..config import Settings
from ..guardrails.pii import get_redactor
from .vector_store import SqliteVectorStore

if TYPE_CHECKING:
    from google.adk.events.event import Event
    from google.adk.sessions.session import Session

logger = logging.getLogger("schronalert.memory")

_MIN_TEXT_LEN = 12


def _event_text(event: Event) -> str:
    if not event.content or not event.content.parts:
        return ""
    return " ".join(p.text for p in event.content.parts if getattr(p, "text", None) and not p.thought).strip()


class PersistentVectorMemoryService(BaseMemoryService):
    """SQLite-backed vector memory with PII redaction before storage."""

    def __init__(self, db_path: str, store: SqliteVectorStore | None = None):
        self._store = store or SqliteVectorStore(db_path)
        self._redactor = get_redactor()

    @property
    def store(self) -> SqliteVectorStore:
        return self._store

    async def add_session_to_memory(self, session: Session) -> None:
        await self.add_events_to_memory(
            app_name=session.app_name, user_id=session.user_id, events=session.events, session_id=session.id
        )

    async def add_events_to_memory(
        self,
        *,
        app_name: str,
        user_id: str,
        events: Sequence[Event],
        session_id: str | None = None,
        custom_metadata: Mapping[str, object] | None = None,
    ) -> None:
        rows = []
        redactions = 0
        for event in events:
            text = _event_text(event)
            if len(text) < _MIN_TEXT_LEN:
                continue
            result = self._redactor.redact(text)
            redactions += sum(result.findings.values())
            rows.append((event, result.text))

        def _write() -> None:
            for event, text in rows:
                self._store.upsert(
                    memory_id=event.id, app_name=app_name, user_id=user_id, text=text[:4000],
                    session_id=session_id, author=event.author,
                    timestamp=str(event.timestamp), metadata=dict(custom_metadata or {}),
                )

        await asyncio.to_thread(_write)
        logger.info(
            "memory.ingested",
            extra={"events_written": len(rows), "pii_redactions": redactions, "session_id": session_id},
        )

    async def add_memory(
        self,
        *,
        app_name: str,
        user_id: str,
        memories: Sequence[MemoryEntry],
        custom_metadata: Mapping[str, object] | None = None,
    ) -> None:
        def _write() -> None:
            for i, mem in enumerate(memories):
                text = " ".join(p.text for p in (mem.content.parts or []) if p.text)
                self._store.upsert(
                    memory_id=mem.id or f"explicit-{user_id}-{i}-{abs(hash(text))}",
                    app_name=app_name, user_id=user_id, text=self._redactor.redact(text).text,
                    author=mem.author or "memory_consolidator", timestamp=mem.timestamp,
                    metadata={**mem.custom_metadata, **dict(custom_metadata or {})},
                )

        await asyncio.to_thread(_write)

    async def search_memory(self, *, app_name: str, user_id: str, query: str) -> SearchMemoryResponse:
        hits = await asyncio.to_thread(self._store.search, app_name=app_name, user_id=user_id, query=query)
        return SearchMemoryResponse(
            memories=[
                MemoryEntry(
                    id=h["id"], author=h["author"], timestamp=h["timestamp"],
                    content=types.Content(role="user", parts=[types.Part(text=h["text"])]),
                    custom_metadata={"score": round(score, 3), **h["metadata"]},
                )
                for h, score in hits
            ]
        )

    async def delete_memory(self, *, app_name: str, user_id: str, memory_id: str | None = None) -> None:
        await asyncio.to_thread(self._store.delete, app_name=app_name, user_id=user_id, memory_id=memory_id)


def build_memory_service(settings: Settings) -> BaseMemoryService:
    """Factory: local persistent vector memory (default) or Vertex AI Memory Bank."""
    if settings.memory_backend == "vertex_memory_bank":  # pragma: no cover - requires GCP
        from google.adk.memory import VertexAiMemoryBankService

        return VertexAiMemoryBankService(
            project=settings.google_cloud_project,
            location=settings.google_cloud_location,
            agent_engine_id=settings.agent_engine_id,
        )
    if settings.memory_backend == "in_memory":
        return InMemoryMemoryService()
    return PersistentVectorMemoryService(settings.memory_db_path)
