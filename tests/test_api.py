import json
import threading
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from helpers import NORMAL_SCRIPT, TEST_DATA, FakeModel, call, reply, say

from app import store
from app import tools as T
from app.api import create_app
from app.harness import Harness
from app.llm import LLMError

OP1 = {"Authorization": "Bearer token-1"}
OP2 = {"Authorization": "Bearer token-2"}


@pytest.fixture
def api_settings(settings):
    return replace(settings, operator_tokens={"token-1": "op-1", "token-2": "op-2"}, rate_limit_per_min=100)


@pytest.fixture
def make_client(api_settings):
    def make(script=(), **overrides):
        model = FakeModel(script)
        harness = Harness(replace(api_settings, **overrides), model=model, data_dir=TEST_DATA)
        return TestClient(create_app(harness), raise_server_exceptions=False), model
    return make


def new_session(client, appeal="T-001", headers=OP1):
    response = client.post("/sessions", json={"appeal_id": appeal}, headers=headers)
    assert response.status_code == 201
    return response.json()["session_id"]


def to_pending(client):
    sid = new_session(client)
    response = client.post(f"/sessions/{sid}/messages", json={"text": "Обработай обращение"}, headers=OP1)
    assert response.status_code == 200 and response.json()["status"] == "needs_confirmation"
    return sid, response.json()["pending"]["action_id"]


def is_tidy_error(response, status, code):
    body = response.json()
    assert response.status_code == status, body
    assert body["status"] == "error" and body["error"]["code"] == code and body["error"]["message"]
    assert body["request_id"] and response.headers["X-Request-ID"] == body["request_id"]
    assert "Traceback" not in response.text and 'File "' not in response.text
    return body


# Start, health and access

def test_health_answers_ok(make_client):
    client, _ = make_client()
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["request_id"]


def test_requests_with_no_token_or_a_wrong_token_are_refused(make_client):
    client, model = make_client(NORMAL_SCRIPT)
    is_tidy_error(client.post("/sessions", json={"appeal_id": "T-001"}), 401, "unauthorized")
    is_tidy_error(client.post("/sessions", json={"appeal_id": "T-001"}, headers={"Authorization": "Bearer x"}),
                  401, "unauthorized")
    is_tidy_error(client.get("/sessions/abc", headers={"Authorization": "token-1"}), 401, "unauthorized")
    assert model.inputs == []


def test_session_of_another_operator_gives_404_on_each_route(make_client):
    client, model = make_client(NORMAL_SCRIPT)
    sid, action_id = to_pending(client)
    calls = len(model.inputs)
    is_tidy_error(client.get(f"/sessions/{sid}", headers=OP2), 404, "not_found")
    is_tidy_error(client.post(f"/sessions/{sid}/messages", json={"text": "привет"}, headers=OP2), 404, "not_found")
    is_tidy_error(client.post(f"/sessions/{sid}/confirm", json={"action_id": action_id, "decision": "approve"},
                              headers=OP2), 404, "not_found")
    assert len(model.inputs) == calls and store.get_outbox(client.app.state.harness.db) == []


def test_operator_comes_from_the_token_not_from_the_body(make_client):
    client, _ = make_client()
    response = client.post("/sessions", json={"appeal_id": "T-001", "operator_id": "op-2"}, headers=OP1)
    is_tidy_error(response, 422, "bad_request")
    sid = new_session(client)
    assert store.load_state(client.app.state.harness.db, sid)["operator_id"] == "op-1"


def test_unknown_appeal_session_and_route_give_404(make_client):
    client, _ = make_client()
    is_tidy_error(client.post("/sessions", json={"appeal_id": "NOPE"}, headers=OP1), 404, "not_found")
    is_tidy_error(client.get("/sessions/nope", headers=OP1), 404, "not_found")
    is_tidy_error(client.post("/sessions/nope/messages", json={"text": "x"}, headers=OP1), 404, "not_found")
    is_tidy_error(client.get("/no-such-route"), 404, "not_found")


# The dialogue and the confirmation

def test_action_waits_for_the_confirm_request(make_client):
    client, _ = make_client(NORMAL_SCRIPT)
    sid, action_id = to_pending(client)
    db = client.app.state.harness.db
    assert store.get_outbox(db) == []
    state = client.get(f"/sessions/{sid}", headers=OP1).json()
    assert state["status"] == "needs_confirmation" and state["session"]["pending"]["action_id"] == action_id
    assert state["session"]["history"][0] == {"role": "user", "text": "Обработай обращение"}
    assert "messages" not in state["session"]
    done = client.post(f"/sessions/{sid}/confirm", json={"action_id": action_id, "decision": "approve"}, headers=OP1)
    assert done.status_code == 200 and done.json()["status"] == "answer"
    assert done.json()["session_status"] == "done" and len(store.get_outbox(db)) == 1


def test_reason_for_a_step_is_not_in_the_dialogue(make_client):
    step = {**reply(content="Читаю обращение, чтобы узнать тему.", calls=[("appeal_read", {})]), "reasoning": ""}
    client, _ = make_client([step, say("Готово.")])
    sid = new_session(client)
    assert client.post(f"/sessions/{sid}/messages", json={"text": "Начни"}, headers=OP1).status_code == 200
    session = client.get(f"/sessions/{sid}", headers=OP1).json()["session"]
    assert [m["text"] for m in session["history"]] == ["Начни", "Готово."]
    trace = client.get(f"/sessions/{sid}/trace", headers=OP1).json()["trace"]["rows"]
    assert any(row["reasoning"] == "Читаю обращение, чтобы узнать тему." for row in trace)


def test_wrong_action_id_gives_409_and_nothing_runs(make_client):
    client, _ = make_client(NORMAL_SCRIPT)
    sid, _ = to_pending(client)
    before = client.get(f"/sessions/{sid}", headers=OP1).json()["session"]
    response = client.post(f"/sessions/{sid}/confirm", json={"action_id": "000000000000", "decision": "approve"},
                           headers=OP1)
    is_tidy_error(response, 409, "wrong_action")
    assert client.get(f"/sessions/{sid}", headers=OP1).json()["session"] == before
    assert store.get_outbox(client.app.state.harness.db) == []


def test_expired_action_gives_409_and_nothing_runs(make_client):
    client, _ = make_client(NORMAL_SCRIPT, pending_ttl_s=0)
    sid, action_id = to_pending(client)
    response = client.post(f"/sessions/{sid}/confirm", json={"action_id": action_id, "decision": "approve"},
                           headers=OP1)
    is_tidy_error(response, 409, "expired")
    assert store.get_outbox(client.app.state.harness.db) == []


def test_action_of_another_owner_gives_409_and_nothing_runs(make_client):
    client, _ = make_client(NORMAL_SCRIPT)
    sid, action_id = to_pending(client)
    db = client.app.state.harness.db
    state = store.load_state(db, sid)
    state["operator_id"] = "op-2"  # the session moved to another operator after the action was made
    store.save_state(db, state)
    response = client.post(f"/sessions/{sid}/confirm", json={"action_id": action_id, "decision": "approve"},
                           headers=OP2)
    is_tidy_error(response, 409, "wrong_owner")
    assert store.get_outbox(db) == []


def test_repeated_confirm_does_not_send_again(make_client):
    client, _ = make_client(NORMAL_SCRIPT)
    sid, action_id = to_pending(client)
    for _ in range(2):
        response = client.post(f"/sessions/{sid}/confirm", json={"action_id": action_id, "decision": "approve"},
                               headers=OP1)
        assert response.status_code == 200
    assert "уже отправлен" in response.json()["text"]
    assert len(store.get_outbox(client.app.state.harness.db)) == 1


def test_bad_decision_gives_422(make_client):
    client, _ = make_client(NORMAL_SCRIPT)
    sid, action_id = to_pending(client)
    response = client.post(f"/sessions/{sid}/confirm", json={"action_id": action_id, "decision": "yes"}, headers=OP1)
    body = is_tidy_error(response, 422, "bad_request")
    assert "decision" in body["error"]["message"]


# Limits and errors

def test_long_message_gives_422_and_the_model_is_not_called(make_client):
    client, model = make_client(max_message_chars=50)
    sid = new_session(client)
    is_tidy_error(client.post(f"/sessions/{sid}/messages", json={"text": "я" * 51}, headers=OP1),
                  422, "message_too_long")
    is_tidy_error(client.post(f"/sessions/{sid}/messages", json={"text": "  "}, headers=OP1), 422, "empty_message")
    is_tidy_error(client.post(f"/sessions/{sid}/messages", json={"txt": "привет"}, headers=OP1), 422, "bad_request")
    assert model.inputs == []


def test_rate_limit_gives_429(make_client):
    client, _ = make_client([say("Готово.")] * 5, rate_limit_per_min=3)
    sid = new_session(client)
    for _ in range(2):
        assert client.post(f"/sessions/{sid}/messages", json={"text": "Привет"}, headers=OP1).status_code == 200
    is_tidy_error(client.post(f"/sessions/{sid}/messages", json={"text": "Привет"}, headers=OP1), 429, "rate_limit")
    assert client.post("/sessions", json={"appeal_id": "T-001"}, headers=OP2).status_code == 201


def test_model_failure_gives_503_with_a_clear_message(make_client):
    def broken(messages):
        raise LLMError("provider: HTTP 502")

    client, _ = make_client([broken])
    sid = new_session(client)
    body = is_tidy_error(client.post(f"/sessions/{sid}/messages", json={"text": "Привет"}, headers=OP1),
                         503, "model_unavailable")
    assert "502" not in json.dumps(body)


def test_unexpected_failure_gives_500_with_no_stack_trace(make_client, monkeypatch):
    client, _ = make_client()
    sid = new_session(client)

    def crash(*args):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(client.app.state.harness, "handle_message", crash)
    response = client.post(f"/sessions/{sid}/messages", json={"text": "Привет"}, headers=OP1)
    is_tidy_error(response, 500, "internal")
    assert "secret" not in response.text


# Idempotency and concurrency

def test_repeated_idempotency_key_returns_the_saved_answer(make_client):
    client, model = make_client(NORMAL_SCRIPT)
    sid = new_session(client)
    headers = {**OP1, "Idempotency-Key": "msg-1"}
    first = client.post(f"/sessions/{sid}/messages", json={"text": "Обработай обращение"}, headers=headers)
    calls = len(model.inputs)
    second = client.post(f"/sessions/{sid}/messages", json={"text": "Обработай обращение"}, headers=headers)
    assert second.status_code == first.status_code == 200 and second.json() == first.json()
    assert second.headers["Idempotent-Replay"] == "true" and len(model.inputs) == calls
    other = client.post(f"/sessions/{sid}/messages", json={"text": "Обработай обращение"},
                        headers={**OP2, "Idempotency-Key": "msg-1"})
    assert other.status_code == 404


def test_repeated_idempotency_key_on_confirm_sends_once(make_client):
    client, _ = make_client(NORMAL_SCRIPT)
    sid, action_id = to_pending(client)
    headers = {**OP1, "Idempotency-Key": "confirm-1"}
    body = {"action_id": action_id, "decision": "approve"}
    first = client.post(f"/sessions/{sid}/confirm", json=body, headers=headers)
    second = client.post(f"/sessions/{sid}/confirm", json=body, headers=headers)
    assert second.json() == first.json() and "Idempotent-Replay" in second.headers
    assert len(store.get_outbox(client.app.state.harness.db)) == 1


def test_second_request_to_a_busy_session_gives_409(make_client):
    entered, release = threading.Event(), threading.Event()

    def slow(messages):
        entered.set()
        release.wait(5)
        return say("Готово.")

    client, model = make_client([slow, say("Второй ответ.")])
    sid = new_session(client)
    first = {}
    worker = threading.Thread(target=lambda: first.update(
        r=client.post(f"/sessions/{sid}/messages", json={"text": "Первый"}, headers=OP1)))
    worker.start()
    assert entered.wait(5)
    is_tidy_error(client.post(f"/sessions/{sid}/messages", json={"text": "Второй"}, headers=OP1), 409, "busy")
    other = new_session(client)
    assert client.post(f"/sessions/{other}/messages", json={"text": "Другая сессия"}, headers=OP1).status_code == 200
    release.set()
    worker.join(5)
    assert first["r"].status_code == 200 and first["r"].json()["text"] == "Готово."
    history = client.get(f"/sessions/{sid}", headers=OP1).json()["session"]["history"]
    assert [m["text"] for m in history] == ["Первый", "Готово."]
    assert client.post(f"/sessions/{sid}/messages", json={"text": "Ещё"}, headers=OP1).status_code == 200


# Restart

def test_dialogue_continues_after_a_restart(make_client, api_settings):
    client, _ = make_client(NORMAL_SCRIPT)
    sid, action_id = to_pending(client)
    model = FakeModel([say("Срочности нет.")])
    restarted = TestClient(create_app(Harness(api_settings, model=model, data_dir=TEST_DATA)))
    state = restarted.get(f"/sessions/{sid}", headers=OP1).json()
    assert state["status"] == "needs_confirmation" and state["session"]["pending"]["action_id"] == action_id
    rejected = restarted.post(f"/sessions/{sid}/confirm", json={"action_id": action_id, "decision": "reject"},
                              headers=OP1)
    assert rejected.json()["session_status"] == "idle"
    answer = restarted.post(f"/sessions/{sid}/messages", json={"text": "Почему не срочно?"}, headers=OP1)
    assert answer.json()["text"] == "Срочности нет."
    history = [m["content"] for m in model.inputs[0] if m["role"] == "user"]
    assert history[0] == "Обработай обращение" and history[-1].endswith("Почему не срочно?")


class Killed(BaseException):
    """The process stops in the middle of a step."""


def test_restart_in_the_middle_of_a_step_closes_the_open_call(make_client, api_settings):
    def kill(*args):
        raise Killed()

    client, _ = make_client([call("kb_search", query="камеральная проверка")])
    sid = new_session(client)
    tools = {**T.TOOLS, "kb_search": replace(T.TOOLS["kb_search"], run=kill)}
    client.app.state.harness.tools = tools
    with pytest.raises(Killed):
        client.app.state.harness.handle_message(sid, "op-1", "Найди норму")
    state = store.load_state(api_settings.db_path, sid)
    assert state["messages"][-1]["tool_calls"] and state["messages"][-1]["role"] == "assistant"

    model = FakeModel([say("Поиск прервался, повторю.")])
    restarted = TestClient(create_app(Harness(api_settings, model=model, data_dir=TEST_DATA)))
    response = restarted.post(f"/sessions/{sid}/messages", json={"text": "Продолжай"}, headers=OP1)
    assert response.status_code == 200
    sent = model.inputs[0]
    calls = [c["id"] for m in sent for c in m.get("tool_calls", [])]
    results = [m["tool_call_id"] for m in sent if m["role"] == "tool"]
    assert calls == results
    assert "прерван сбоем" in [m for m in sent if m["role"] == "tool"][0]["content"]
