"""Context & memory: persistent vector memory, async manager, compaction, sessions."""

import asyncio

from google.adk.apps.app import EventsCompactionConfig
from google.adk.events.event import Event
from google.adk.sessions import InMemorySessionService
from google.genai import types

from schronalert.agent import build_app
from schronalert.config import Settings
from schronalert.memory.context_window import ContextWindowManager
from schronalert.memory.memory_manager import AsyncMemoryManager
from schronalert.memory.memory_service import PersistentVectorMemoryService
from schronalert.memory.session import build_session_service


def _event(author: str, text: str, idx: int) -> Event:
    return Event(
        id=f"evt-{idx}", invocation_id="inv-1", author=author,
        content=types.Content(role="user" if author == "user" else "model", parts=[types.Part(text=text)]),
    )


async def _session_with_events(texts):
    svc = InMemorySessionService()
    session = await svc.create_session(app_name="schronalert", user_id="u1", session_id="s1")
    for i, (author, text) in enumerate(texts):
        session.events.append(_event(author, text, i))
    return session


async def test_vector_memory_persists_and_redacts_pii(tmp_db_path):
    mem = PersistentVectorMemoryService(tmp_db_path)
    session = await _session_with_events([
        ("user", "Mieszkam w Puławach, mój PESEL 44051401359, telefon 600 100 200, mamy kota"),
        ("schronalert_coordinator", "Najbliższy schron w Puławach to Hala garażowa Puławy Centrum"),
    ])
    await mem.add_session_to_memory(session)

    # A brand-new service instance on the same DB file sees the data (persistence).
    reopened = PersistentVectorMemoryService(tmp_db_path)
    result = await reopened.search_memory(app_name="schronalert", user_id="u1", query="schron w Puławach")
    assert result.memories
    stored = " ".join(m.content.parts[0].text for m in result.memories)
    assert "44051401359" not in stored and "600 100 200" not in stored
    assert "[PESEL]" in stored
    # Scoped per user.
    other = await reopened.search_memory(app_name="schronalert", user_id="someone-else", query="Puławy")
    assert not other.memories


async def test_async_memory_manager_does_not_block(tmp_db_path):
    mem = PersistentVectorMemoryService(tmp_db_path)
    manager = AsyncMemoryManager(mem)
    session = await _session_with_events([("user", "Jest nas troje, mieszkamy w Zamościu i mamy psa")])
    session.state["user:household_profile"] = {"locality": "Zamość", "adults": 2, "children": 1, "dogs": 1}

    task = manager.schedule(session)
    assert isinstance(task, asyncio.Task)
    assert manager.pending == 1  # returned immediately, work happens in background
    await manager.drain()
    assert manager.completed_jobs == 1 and manager.failed_jobs == 0
    assert mem.store.count(app_name="schronalert", user_id="u1") == 2  # event + consolidated fact card
    facts = await mem.search_memory(app_name="schronalert", user_id="u1", query="profil gospodarstwa Zamość")
    assert any("Profil gospodarstwa" in m.content.parts[0].text for m in facts.memories)


def test_context_window_trims_at_safe_boundary():
    manager = ContextWindowManager(token_budget=200, min_recent_contents=2)
    long = "x" * 600
    contents = []
    for i in range(6):
        contents.append(types.Content(role="user", parts=[types.Part(text=f"pytanie {i} {long}")]))
        contents.append(types.Content(role="model", parts=[types.Part(text=f"odpowiedź {i} {long}")]))
    trimmed, dropped = manager.trim(contents, profile={"locality": "Lublin", "adults": 2})
    assert dropped > 0
    assert "Kontekst skrócony" in trimmed[0].parts[0].text
    assert "Lublin" in trimmed[0].parts[0].text  # key facts survive compaction
    assert trimmed[1].role == "user"  # window starts at a user turn
    assert trimmed[-1] is contents[-1]


def test_context_window_noop_when_within_budget():
    manager = ContextWindowManager(token_budget=10_000)
    contents = [types.Content(role="user", parts=[types.Part(text="krótko")])]
    assert manager.trim(contents) == (contents, 0)


def test_app_configures_event_compaction():
    app = build_app(Settings(model_backend="mock"))
    cfg = app.events_compaction_config
    assert isinstance(cfg, EventsCompactionConfig)
    assert cfg.compaction_interval > 0 and cfg.token_threshold > 0
    assert cfg.summarizer is not None


async def test_database_session_service_is_persistent(tmp_path):
    db_url = f"sqlite+aiosqlite:///{tmp_path}/sessions.db"
    svc = build_session_service(Settings(session_db_url=db_url))
    session = await svc.create_session(app_name="schronalert", user_id="u1", state={"user:household_profile": {"adults": 2}})
    reopened = build_session_service(Settings(session_db_url=db_url))
    loaded = await reopened.get_session(app_name="schronalert", user_id="u1", session_id=session.id)
    assert loaded is not None
    assert loaded.state["user:household_profile"] == {"adults": 2}
    # user: state is shared by new sessions of the same user
    new_session = await reopened.create_session(app_name="schronalert", user_id="u1")
    assert new_session.state["user:household_profile"] == {"adults": 2}
