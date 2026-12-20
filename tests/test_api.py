from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from helpers import NORMAL_SCRIPT, TEST_DATA, FakeModel, reply, say

from app import store
from app.api import create_app
from app.harness import Harness
from app.llm import LLMError

OP1 = {"Authorization": "Bearer token-1"}
OP2 = {"Authorization": "Bearer token-2"}
PERSONAL = ("770012345678", "Смирнова", "555-01-23", "o.smirnova")


@pytest.fixture
def make_client(settings):
    def make(script=(), **overrides):
        changes = {"operator_tokens": {"token-1": "op-1", "token-2": "op-2"}, "rate_limit_per_min": 100, **overrides}
        harness = Harness(replace(settings, **changes), model=FakeModel(script), data_dir=TEST_DATA)
        return TestClient(create_app(harness), raise_server_exceptions=False)
    return make


def new_session(client):
    return client.post("/sessions", json={"appeal_id": "T-001"}, headers=OP1).json()["session_id"]


def message(client, sid, text="Обработай обращение", headers=OP1):
    return client.post(f"/sessions/{sid}/messages", json={"text": text}, headers=headers)


def confirm(client, sid, action_id, headers=OP1):
    return client.post(f"/sessions/{sid}/confirm", json={"action_id": action_id, "decision": "approve"},
                       headers=headers)


def is_error(response, status, code):
    body = response.json()
    assert response.status_code == status and body["status"] == "error" and body["error"]["code"] == code
    assert body["request_id"] and "Traceback" not in response.text
    return body


def test_status_is_answer_needs_confirmation_or_error(make_client):
    client = make_client(NORMAL_SCRIPT)
    sid = new_session(client)
    pending = message(client, sid).json()
    assert pending["status"] == "needs_confirmation" and pending["pending"]["action_id"]
    done = confirm(client, sid, pending["pending"]["action_id"]).json()
    assert done["status"] == "answer" and done["session_status"] == "done"
    is_error(confirm(client, sid, "000000000000"), 409, "wrong_action")


def test_no_token_or_a_wrong_token_gives_401(make_client):
    client = make_client()
    is_error(client.post("/sessions", json={"appeal_id": "T-001"}), 401, "unauthorized")
    is_error(client.get("/queue", headers={"Authorization": "Bearer x"}), 401, "unauthorized")


def test_session_of_another_operator_gives_404(make_client):
    client = make_client(NORMAL_SCRIPT)
    sid = new_session(client)
    is_error(client.get(f"/sessions/{sid}", headers=OP2), 404, "not_found")
    is_error(message(client, sid, headers=OP2), 404, "not_found")
    is_error(client.get(f"/sessions/{sid}/trace", headers=OP2), 404, "not_found")


def test_bad_body_and_long_message_give_422(make_client):
    client = make_client(max_message_chars=50)
    sid = new_session(client)
    is_error(message(client, sid, "я" * 51), 422, "message_too_long")
    is_error(client.post(f"/sessions/{sid}/messages", json={"txt": "привет"}, headers=OP1), 422, "bad_request")


def test_rate_limit_gives_429(make_client):
    client = make_client([say("Готово.")] * 5, rate_limit_per_min=3)
    sid = new_session(client)
    message(client, sid)
    message(client, sid)
    is_error(message(client, sid), 429, "rate_limit")


def test_repeated_idempotency_key_gives_the_saved_answer_and_sends_once(make_client):
    client = make_client(NORMAL_SCRIPT)
    sid = new_session(client)
    action_id = message(client, sid).json()["pending"]["action_id"]
    headers = {**OP1, "Idempotency-Key": "confirm-1"}
    first, second = confirm(client, sid, action_id, headers), confirm(client, sid, action_id, headers)
    assert second.json() == first.json() and second.headers["Idempotent-Replay"] == "true"
    assert len(store.get_outbox(client.app.state.harness.db)) == 1


def test_model_failure_gives_503_with_no_provider_details(make_client):
    def broken(messages):
        raise LLMError("provider: HTTP 502")

    client = make_client([broken, say("Готово.")])
    sid = new_session(client)
    assert "502" not in is_error(message(client, sid), 503, "model_unavailable")["error"]["message"]
    assert message(client, sid).json()["text"] == "Готово."


def test_unexpected_failure_gives_500_with_no_traceback(make_client, monkeypatch):
    client = make_client()
    sid = new_session(client)

    def crash(*args):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(client.app.state.harness, "handle_message", crash)
    response = message(client, sid)
    is_error(response, 500, "internal")
    assert "secret" not in response.text


def test_reason_for_a_step_is_in_the_trace_and_not_in_the_dialogue(make_client):
    step = {**reply(content="Читаю обращение, чтобы узнать тему.", calls=[("appeal_read", {})]), "reasoning": ""}
    client = make_client([step, say("Готово.")])
    sid = new_session(client)
    message(client, sid, "Начни")
    history = client.get(f"/sessions/{sid}", headers=OP1).json()["session"]["history"]
    assert [m["text"] for m in history] == ["Начни", "Готово."]
    rows = client.get(f"/sessions/{sid}/trace", headers=OP1).json()["trace"]["rows"]
    assert rows[0]["reasoning"] == "Читаю обращение, чтобы узнать тему."


def test_queue_and_trace_give_no_personal_data(make_client):
    client = make_client(NORMAL_SCRIPT)
    sid = new_session(client)
    message(client, sid)
    queue = client.get("/queue", headers=OP1)
    rows = {r["appeal_id"]: r for r in queue.json()["rows"]}
    assert rows["T-001"]["status"] == "needs_confirmation" and rows["T-002"]["status"] == "new"
    trace = client.get(f"/sessions/{sid}/trace", headers=OP1)
    assert trace.json()["trace"]["total"]["model_calls"] == 5 and trace.json()["trace"]["total"]["cost_usd"] > 0
    assert not any(value in queue.text + trace.text for value in PERSONAL)
