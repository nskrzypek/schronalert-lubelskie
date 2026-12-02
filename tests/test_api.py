"""HTTP API tests (FastAPI TestClient, mock backend)."""

from fastapi.testclient import TestClient


def test_api_chat_confirm_and_metrics():
    import main

    with TestClient(main.app) as client:
        assert client.get("/healthz").json() == {"status": "ok"}

        r = client.post("/v1/chat", json={"user_id": "api", "message": "Gdzie jest najbliższy schron w Lublinie?"})
        assert r.status_code == 200
        body = r.json()
        assert "LUB-" in body["reply"] and body["trace_id"]
        sid = body["session_id"]

        r = client.post("/v1/chat", json={"user_id": "api", "session_id": sid,
                                          "message": "Powiadom mamę 600 100 200, że jestem bezpieczny"})
        pending = r.json()["pending_confirmations"]
        assert pending and pending[0]["tool_name"] == "notify_family_contact_with_location"

        r = client.post("/v1/confirm", json={"user_id": "api", "session_id": sid,
                                             "confirmation_id": pending[0]["confirmation_id"], "approved": True})
        assert "Wysłano" in r.json()["reply"]

        metrics = client.get("/metrics").json()
        assert metrics["counters"]["requests_total"] >= 3


def test_api_rejects_invalid_input():
    import main

    with TestClient(main.app) as client:
        assert client.post("/v1/chat", json={"user_id": "bad id!", "message": "x"}).status_code == 422
        assert client.post("/v1/chat", json={"user_id": "ok", "message": ""}).status_code == 422
