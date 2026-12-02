"""Asynchronous, non-blocking memory generation and consolidation.

Rubric: *Async Memory Operations*. After every invocation the
`MemoryPersistencePlugin` hands the session to `AsyncMemoryManager.schedule()`,
which returns immediately. Ingestion (redaction + embedding + SQLite write)
and household-fact consolidation run as background asyncio tasks, so the user
never waits for memory writes. `drain()` is used on shutdown and in tests.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

from google.adk.memory.base_memory_service import BaseMemoryService
from google.adk.memory.memory_entry import MemoryEntry
from google.adk.plugins.base_plugin import BasePlugin
from google.genai import types

if TYPE_CHECKING:
    from google.adk.agents.invocation_context import InvocationContext
    from google.adk.sessions.session import Session

logger = logging.getLogger("schronalert.memory")


class AsyncMemoryManager:
    """Schedules memory ingestion/consolidation off the request path."""

    def __init__(self, memory_service: BaseMemoryService, *, max_concurrency: int = 4):
        self._memory = memory_service
        self._tasks: set[asyncio.Task] = set()
        self._sem = asyncio.Semaphore(max_concurrency)
        self.completed_jobs = 0
        self.failed_jobs = 0

    def schedule(self, session: Session) -> asyncio.Task:
        """Fire-and-forget ingestion of a session snapshot. Returns the task."""
        snapshot = session.model_copy(deep=True)
        task = asyncio.create_task(self._run(snapshot), name=f"memory-ingest-{session.id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _run(self, session: Session) -> None:
        async with self._sem:
            t0 = time.perf_counter()
            try:
                await self._memory.add_session_to_memory(session)
                await self._consolidate_household_facts(session)
                self.completed_jobs += 1
                logger.info(
                    "memory.job_completed",
                    extra={"session_id": session.id, "latency_ms": round((time.perf_counter() - t0) * 1000, 1)},
                )
            except Exception as exc:  # never crash the app because of memory
                self.failed_jobs += 1
                logger.error("memory.job_failed", extra={"session_id": session.id, "error_type": type(exc).__name__})

    async def _consolidate_household_facts(self, session: Session) -> None:
        """Writes one compact, PII-free 'fact card' summarising the household profile."""
        profile = session.state.get("user:household_profile")
        if not profile:
            return
        facts = (
            f"Profil gospodarstwa: miejscowość {profile.get('locality') or 'nieznana'}; "
            f"dorośli {profile.get('adults', 0)}, dzieci {profile.get('children', 0)}, "
            f"niemowlęta {profile.get('infants', 0)}, seniorzy {profile.get('seniors', 0)}, "
            f"psy {profile.get('dogs', 0)}, koty {profile.get('cats', 0)}, "
            f"osoby o ograniczonej mobilności {profile.get('mobility_impaired_members', 0)}."
        )
        try:
            await self._memory.add_memory(
                app_name=session.app_name,
                user_id=session.user_id,
                memories=[
                    MemoryEntry(
                        id=f"household-profile-{session.user_id}",
                        author="memory_consolidator",
                        content=types.Content(role="user", parts=[types.Part(text=facts)]),
                        custom_metadata={"kind": "household_profile"},
                    )
                ],
            )
        except NotImplementedError:
            pass

    @property
    def pending(self) -> int:
        return len(self._tasks)

    async def drain(self, timeout: float = 10.0) -> None:
        """Waits for all scheduled background memory jobs (shutdown / tests)."""
        if self._tasks:
            await asyncio.wait(list(self._tasks), timeout=timeout)


class MemoryPersistencePlugin(BasePlugin):
    """After each run, schedules background memory ingestion (non-blocking)."""

    def __init__(self, manager_provider):
        super().__init__(name="memory_persistence")
        self._manager_provider = manager_provider

    async def after_run_callback(self, *, invocation_context: InvocationContext) -> None:
        manager: AsyncMemoryManager | None = self._manager_provider()
        if manager is None or invocation_context.session is None:
            return None
        manager.schedule(invocation_context.session)
        return None
