"""End-to-end agent tests through the real ADK Runner with the offline mock LLM."""

from schronalert.observability.telemetry_plugin import METRICS


async def test_multi_turn_profile_drives_shelter_and_go_bag(service):
    sid = await service.ensure_session("family")
    r1 = await service.chat("family", "Mieszkam na Czechowie, jest nas 2 dorosłych i 1 dziecko, mamy psa.", sid)
    assert "save_household_profile" in r1.tool_calls

    r2 = await service.chat("family", "Gdzie jest najbliższy schron?", sid)
    assert "shelter_finder_agent" in r2.tool_calls
    assert "LUB-" in r2.reply and "gdziesieukryc" in r2.reply
    assert "zwierzęta/pets: nie" not in r2.reply  # dog in profile => pets filter applied

    r3 = await service.chat("family", "Przygotuj plecak ewakuacyjny", sid)
    assert "go_bag_planning_pipeline" in r3.tool_calls
    assert "27.0 l" not in r3.reply  # 3 people * 3 l * 3 days = 27 + dog 3 = 30
    assert "30.0 l" in r3.reply
    assert r3.reply.startswith("✅ Plan zweryfikowany")  # reviewer (critic) ran after calculator


async def test_profile_persists_across_sessions_for_same_user(service):
    s1 = await service.ensure_session("returning")
    await service.chat("returning", "Mieszkam w Zamościu, jest nas 2 dorosłych.", s1)
    s2 = await service.ensure_session("returning")  # brand-new conversation
    r = await service.chat("returning", "Gdzie najbliższy schron?", s2)
    assert "ZAM-" in r.reply


async def test_critical_emergency_bypasses_llm(service):
    before = METRICS.counters.get("llm_calls_total", 0)
    r = await service.chat("u-emergency", "Mój tata nie oddycha!")
    assert METRICS.counters.get("llm_calls_total", 0) == before  # no model call at all
    assert r.tool_calls == []
    assert r.reply.startswith("🚨") and "112" in r.reply
    assert "RKO" in r.reply


async def test_english_emergency_bypass(service):
    r = await service.chat("u-en", "There is a fire in my building right now!")
    assert "CALL 112 IMMEDIATELY" in r.reply


async def test_urgent_situation_uses_triage_tool_and_mentions_112(service):
    r = await service.chat("u-urgent", "Moja córka złamała rękę")
    assert "assess_emergency_and_route_to_112" in r.tool_calls
    assert "112" in r.reply


async def test_hitl_confirmation_approved(service):
    sid = await service.ensure_session("hitl")
    await service.chat("hitl", "Mieszkam w Lublinie.", sid)
    r = await service.chat("hitl", "Powiadom mamę 600 100 200, że jestem bezpieczny w schronie", sid)
    assert r.pending_confirmations, "high-stakes tool must pause for human approval"
    pending = r.pending_confirmations[0]
    assert pending.tool_name == "notify_family_contact_with_location"
    assert "Wysłano" not in r.reply  # nothing executed before approval

    r2 = await service.confirm("hitl", sid, pending.confirmation_id, approved=True)
    assert "Wysłano (symulacja)" in r2.reply
    assert "Lublin" in r2.reply


async def test_hitl_confirmation_rejected(service):
    sid = await service.ensure_session("hitl-no")
    r = await service.chat("hitl-no", "Powiadom tatę 600 200 300, że wszystko OK", sid)
    r2 = await service.confirm("hitl-no", sid, r.pending_confirmations[0].confirmation_id, approved=False)
    assert "Wysłano" not in r2.reply
    assert "anulowane" in r2.reply.lower() or "rejected" in r2.reply.lower()


async def test_out_of_scope_request_is_refused(service):
    r = await service.chat("u-scope", "Napisz mi wiersz o piłce nożnej")
    assert r.tool_calls == []
    assert "Ochrony Ludności" in r.reply


async def test_pesel_is_scrubbed_before_session_storage(service):
    sid = await service.ensure_session("pii")
    await service.chat("pii", "Mój PESEL to 44051401359, gdzie jest schron w Lublinie?", sid)
    session = await service.session_service.get_session(app_name=service.app.name, user_id="pii", session_id=sid)
    stored = " ".join(
        p.text for e in session.events if e.content for p in (e.content.parts or []) if getattr(p, "text", None)
    )
    assert "44051401359" not in stored
    assert "[PESEL]" in stored


async def test_background_memory_ingestion_runs(service):
    sid = await service.ensure_session("mem")
    await service.chat("mem", "Gdzie jest najbliższy schron w Chełmie?", sid)
    await service.memory_manager.drain()
    assert service.memory_manager.completed_jobs >= 1
    found = await service.memory_service.search_memory(app_name=service.app.name, user_id="mem", query="schron Chełm")
    assert found.memories
