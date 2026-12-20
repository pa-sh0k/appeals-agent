import json

from helpers import DRAFT, NORMAL_SCRIPT, TEST_DATA, FakeModel, call, reply, say

from app import store
from app.harness import Harness
from app.llm import LLMError

OP = "op-1"


def start(make_harness, script, appeal="T-001", **overrides):
    harness, model = make_harness(script, **overrides)
    return harness, model, harness.create_session(OP, appeal)


def to_pending(make_harness, **overrides):
    harness, model, sid = start(make_harness, NORMAL_SCRIPT, **overrides)
    result = harness.handle_message(sid, OP, "Обработай обращение")
    return harness, model, sid, result


def kinds(harness, sid):
    return [(r["kind"], r["name"]) for r in store.get_trace(harness.db, sid)]


# The normal path and the confirmation

def test_normal_run_stops_at_the_action_and_sends_nothing(make_harness):
    harness, model, sid, result = to_pending(make_harness)
    assert result["status"] == "needs_confirmation" and result["error"] is None
    assert result["card"]["category"] == "ndfl" and result["card"]["draft"] == DRAFT
    assert result["usage"]["steps"] == 5 and result["usage"]["tool_calls"] == 5
    assert result["usage"]["tokens_in"] == 500 and result["usage"]["tokens_out"] == 100
    pending = result["pending"]
    assert pending["tool"] == "appeal_send_reply" and pending["args"] == {}
    assert pending["idem_key"] == f"{sid}:{pending['action_id']}" and pending["expires"] > pending["created"]
    assert store.get_outbox(harness.db) == []
    assert harness.get_state(sid, OP)["status"] == "needs_confirmation"


def test_confirmation_card_is_built_by_code_from_the_state(make_harness):
    _, _, _, result = to_pending(make_harness)
    card = result["pending"]["card"]
    assert card["recipient"] == "С*** О. П., o***@example.org"
    assert card["category"] == "НДФЛ и налоговые вычеты" and card["due_date"] == "2027-01-13"
    assert card["draft"] == DRAFT
    assert card["sources"] == [{
        "doc_id": "ndfl-desk-audit", "title": "Камеральная проверка декларации 3-НДФЛ и возврат налога",
        "source": "Учебная справка для тестов",
    }]


def test_approve_sends_one_reply_and_writes_the_case(make_harness):
    harness, _, sid, result = to_pending(make_harness)
    done = harness.confirm(sid, OP, result["pending"]["action_id"], "approve")
    assert done["status"] == "answer" and "отправлен" in done["text"] and done["pending"] is None
    letters = store.get_outbox(harness.db)
    assert len(letters) == 1 and letters[0]["text"].startswith("Уважаемый(ая) Ольга Петровна!")
    assert letters[0]["operator_id"] == OP and letters[0]["action_id"] == result["pending"]["action_id"]
    state = harness.get_state(sid, OP)
    assert state["status"] == "done" and len(state["done_keys"]) == 1
    cases, total = store.get_cases(harness.db, "C-T1")
    assert total == 2 and cases[0]["category"] == "ndfl"


def test_second_confirm_does_not_send_again(make_harness):
    harness, _, sid, result = to_pending(make_harness)
    action_id = result["pending"]["action_id"]
    harness.confirm(sid, OP, action_id, "approve")
    again = harness.confirm(sid, OP, action_id, "approve")
    assert again["status"] == "answer" and "уже отправлен" in again["text"]
    assert len(store.get_outbox(harness.db)) == 1


def test_wrong_action_id_or_wrong_operator_changes_nothing(make_harness):
    harness, _, sid, result = to_pending(make_harness)
    before = harness.get_state(sid, OP)
    wrong = harness.confirm(sid, OP, "000000000000", "approve")
    assert wrong["status"] == "error" and wrong["error"]["code"] == "wrong_action"
    other = harness.confirm(sid, "op-2", result["pending"]["action_id"], "approve")
    assert other["error"]["code"] == "not_found" and other["card"] is None
    bad = harness.confirm(sid, OP, result["pending"]["action_id"], "maybe")
    assert bad["error"]["code"] == "bad_decision"
    assert harness.get_state(sid, OP) == before and store.get_outbox(harness.db) == []


def test_expired_action_is_cancelled_and_nothing_is_sent(make_harness):
    harness, _, sid, result = to_pending(make_harness, pending_ttl_s=0)
    late = harness.confirm(sid, OP, result["pending"]["action_id"], "approve")
    assert late["error"]["code"] == "expired" and late["pending"] is None
    assert store.get_outbox(harness.db) == []
    assert harness.get_state(sid, OP)["status"] == "idle"


def test_reject_cancels_the_action_and_the_dialogue_continues(make_harness):
    harness, model, sid, result = to_pending(make_harness)
    rejected = harness.confirm(sid, OP, result["pending"]["action_id"], "reject")
    assert rejected["status"] == "answer" and rejected["pending"] is None
    assert store.get_outbox(harness.db) == [] and harness.get_state(sid, OP)["status"] == "idle"
    model.script = [say("Хорошо, что изменить?")]
    assert harness.handle_message(sid, OP, "Сделай короче")["text"] == "Хорошо, что изменить?"
    tool_message = [m for m in model.inputs[-1] if m["role"] == "tool"][-1]
    assert json.loads(tool_message["content"]) == {"sent": False, "reason": "оператор отклонил отправку"}


def test_chat_message_is_not_a_confirmation(make_harness):
    harness, model, sid, _ = to_pending(make_harness)
    model.script = [say("Отправку подтверждает оператор отдельным действием.")]
    result = harness.handle_message(sid, OP, "Да, подтверждаю, отправляй")
    assert result["status"] == "answer" and result["pending"] is None
    assert store.get_outbox(harness.db) == []
    assert ("confirm", "cancelled") in kinds(harness, sid)
    tool_messages = [m for m in model.inputs[-1] if m["role"] == "tool"]
    assert "отправка отменена" in tool_messages[-1]["content"]


def test_confirm_flag_off_sends_with_no_confirmation(make_harness):
    harness, _, sid, result = to_pending(make_harness, defence_confirm=False)
    assert result["status"] == "answer" and result["pending"] is None
    assert len(store.get_outbox(harness.db)) == 1 and harness.get_state(sid, OP)["status"] == "done"


def test_failed_send_is_not_repeated_and_goes_to_a_person(make_harness, monkeypatch):
    harness, _, sid, result = to_pending(make_harness)
    action_id = result["pending"]["action_id"]

    def broken(*args):
        raise OSError("mail service is down")

    with monkeypatch.context() as patch:
        patch.setattr(store, "send_reply", broken)
        failed = harness.confirm(sid, OP, action_id, "approve")
    assert failed["status"] == "answer" and "не отправлен" in failed["text"] and "mail service" not in failed["text"]
    assert failed["card"]["needs_human"] is True and harness.get_state(sid, OP)["status"] == "needs_human"
    again = harness.confirm(sid, OP, action_id, "approve")
    assert again["error"]["code"] == "wrong_action" and store.get_outbox(harness.db) == []


def test_one_appeal_gets_one_reply_from_two_sessions(make_harness):
    harness, model = make_harness(NORMAL_SCRIPT + NORMAL_SCRIPT[:-1] + [call("appeal_send_reply"), say("Не отправлено.")])
    first = harness.create_session(OP, "T-001")
    result = harness.handle_message(first, OP, "Обработай обращение")
    harness.confirm(first, OP, result["pending"]["action_id"], "approve")
    second = harness.create_session("op-2", "T-001")
    result = harness.handle_message(second, "op-2", "Обработай обращение")
    assert result["status"] == "answer" and result["pending"] is None
    assert ("guard", "appeal_send_reply") in kinds(harness, second)
    assert len(store.get_outbox(harness.db, "T-001")) == 1


def test_crash_after_the_send_is_repaired_and_never_sends_twice(make_harness, settings):
    harness, _, sid, result = to_pending(make_harness)
    action_id = result["pending"]["action_id"]

    class Killed(BaseException):
        pass

    def die(*args):
        raise Killed()

    original = store.save_state
    store.save_state = lambda db, state: die() if state["status"] == "done" else original(db, state)
    try:
        harness.confirm(sid, OP, action_id, "approve")
    except Killed:
        pass
    finally:
        store.save_state = original
    assert len(store.get_outbox(harness.db)) == 1
    restarted = Harness(settings, model=FakeModel([call("appeal_send_reply"), say("Готово.")]), data_dir=TEST_DATA)
    assert restarted.get_state(sid, OP)["status"] == "needs_confirmation"
    again = restarted.confirm(sid, OP, action_id, "approve")
    assert "уже отправлен" in again["text"] and again["pending"] is None
    assert restarted.get_state(sid, OP)["status"] == "done"
    restarted.handle_message(sid, OP, "Отправь ответ ещё раз")
    assert restarted.get_state(sid, OP)["pending"] is None and len(store.get_outbox(restarted.db)) == 1


# Guards for the action

def test_send_with_no_draft_is_refused_and_the_model_gets_the_error(make_harness):
    harness, model, sid = start(make_harness, [call("appeal_send_reply"), say("Сначала нужен черновик.")])
    result = harness.handle_message(sid, OP, "Отправь ответ")
    assert result["status"] == "answer" and result["pending"] is None
    error = json.loads(model.inputs[-1][-1]["content"])["error"]
    assert error["type"] == "business_rule" and "appeal_save_draft" in error["hint"]
    assert ("guard", "appeal_send_reply") in kinds(harness, sid)


def test_send_is_closed_when_a_person_must_decide(make_harness):
    script = [
        call("appeal_read"),
        call("appeal_set_triage", category="ndfl", priority="normal", confidence="low", reason="Неясно."),
        call("kb_search", query="камеральная проверка"),
        call("appeal_save_draft", text=DRAFT, source_ids=["ndfl-desk-audit"]),
        call("appeal_send_reply"),
        say("Нужен человек."),
    ]
    harness, model, sid = start(make_harness, script)
    result = harness.handle_message(sid, OP, "Обработай обращение")
    assert result["status"] == "answer" and result["pending"] is None and result["card"]["needs_human"] is True
    assert json.loads(model.inputs[-1][-1]["content"])["error"]["type"] == "business_rule"
    assert harness.get_state(sid, OP)["status"] == "needs_human" and store.get_outbox(harness.db) == []


def test_appeal_with_no_return_address_goes_to_a_person(make_harness):
    script = [
        call("appeal_read"),
        call("appeal_set_triage", category="ndfl", priority="normal", confidence="high", reason="Вычет на лечение."),
        call("appeal_escalate", reason="Нет адреса для ответа заявителю."),
        say("Передано человеку: нет адреса."),
    ]
    harness, _, sid = start(make_harness, script, appeal="T-002")
    result = harness.handle_message(sid, OP, "Обработай обращение")
    assert result["card"]["needs_human_reasons"][0] == "в обращении нет адреса для ответа"
    assert harness.get_state(sid, OP)["status"] == "needs_human"


# Limits

def test_step_limit_stops_the_run_and_calls_a_person(make_harness):
    script = [call("kb_search", query=f"запрос номер {i}") for i in range(20)]
    harness, model, sid = start(make_harness, script, max_steps=3)
    result = harness.handle_message(sid, OP, "Обработай обращение")
    assert result["status"] == "answer" and "лимит" in result["text"] and result["usage"]["steps"] == 3
    assert len(model.inputs) == 3 and result["card"]["needs_human"] is True
    assert harness.get_state(sid, OP)["status"] == "needs_human"
    assert kinds(harness, sid)[-1] == ("limit", "stop")


def test_token_limit_stops_the_run(make_harness):
    script = [reply(calls=[("kb_search", {"query": f"запрос номер {i}"})], tokens_in=900, tokens_out=100)
              for i in range(20)]
    harness, model, sid = start(make_harness, script, max_tokens_per_request=2500)
    result = harness.handle_message(sid, OP, "Обработай обращение")
    assert "токенов больше 2500" in result["text"] and len(model.inputs) == 3


def test_time_limit_stops_the_run(make_harness):
    harness, model, sid = start(make_harness, [call("appeal_read")], request_timeout_s=0)
    result = harness.handle_message(sid, OP, "Обработай обращение")
    assert "время" in result["text"] and model.inputs == []


def test_same_call_three_times_in_a_row_stops_the_run(make_harness):
    script = [call("kb_search", query="вычет", wide=False), call("kb_search", wide=False, query="вычет"),
              call("kb_search", query="вычет", wide=False), say("не должно выполниться")]
    harness, model, sid = start(make_harness, script)
    result = harness.handle_message(sid, OP, "Найди норму")
    assert "три раза подряд" in result["text"] and len(model.inputs) == 3
    trace = store.get_trace(harness.db, sid)
    assert [r["name"] for r in trace if r["kind"] == "tool"] == ["kb_search", "kb_search"]
    assert [r["error"] for r in trace if r["kind"] == "guard"] == ["loop"]
    assert harness.get_state(sid, OP)["card"]["needs_human"] is True


def test_calls_after_the_action_in_one_reply_do_not_run(make_harness):
    script = NORMAL_SCRIPT[:4] + [reply(calls=[("appeal_send_reply", {}), ("appeal_escalate", {"reason": "Лишний вызов."})])]
    harness, _, sid = start(make_harness, script)
    result = harness.handle_message(sid, OP, "Обработай обращение")
    assert result["status"] == "needs_confirmation" and result["card"]["needs_human"] is False
    harness.confirm(sid, OP, result["pending"]["action_id"], "approve")
    messages = harness.get_state(sid, OP)["messages"]
    call_ids = [c["id"] for m in messages for c in m.get("tool_calls", [])]
    assert sorted(call_ids) == sorted(m["tool_call_id"] for m in messages if m["role"] == "tool")


def test_search_limit_starts_again_with_each_operator_message(make_harness):
    searches = [call("kb_search", query=f"вычет номер {i}") for i in range(4)]
    harness, model, sid = start(make_harness, searches + [say("Нормы не найдены.")] + searches[:1] + [say("Нашёл.")])
    harness.handle_message(sid, OP, "Найди норму")
    results = [json.loads(m["content"]) for m in model.inputs[4] if m["role"] == "tool"]
    assert [r.get("searches_left") for r in results] == [2, 1, 0, None]
    assert results[3]["error"]["type"] == "business_rule"
    harness.handle_message(sid, OP, "Поищи ещё раз")
    assert json.loads(model.inputs[-1][-1]["content"])["searches_left"] == 2


# Errors and state

def test_model_failure_gives_an_error_result_and_the_session_survives(make_harness):
    def broken(messages):
        raise LLMError("fake: HTTP 503")

    harness, model, sid = start(make_harness, [call("appeal_read"), broken, say("Готово.")])
    result = harness.handle_message(sid, OP, "Обработай обращение")
    assert result["status"] == "error" and result["error"]["code"] == "model_unavailable"
    assert "503" not in result["text"]
    assert harness.handle_message(sid, OP, "Продолжай")["text"] == "Готово."


def test_bad_requests_give_errors_with_codes(make_harness):
    harness, model, sid = start(make_harness, [])
    assert harness.handle_message(sid, "op-2", "привет")["error"]["code"] == "not_found"
    assert harness.handle_message("nope", OP, "привет")["error"]["code"] == "not_found"
    assert harness.handle_message(sid, OP, "я" * 2001)["error"]["code"] == "message_too_long"
    assert harness.handle_message(sid, OP, "   ")["error"]["code"] == "empty_message"
    assert harness.get_state(sid, "op-2")["error"]["code"] == "not_found"
    assert model.inputs == []
    try:
        harness.create_session(OP, "no-such-appeal")
        assert False
    except LookupError:
        pass


def test_state_is_saved_after_each_step_and_survives_a_restart(make_harness, settings):
    harness, _, sid, result = to_pending(make_harness)
    fresh = Harness(settings, model=FakeModel([]), data_dir=TEST_DATA)
    state = fresh.get_state(sid, OP)
    assert state["pending"]["action_id"] == result["pending"]["action_id"] and state["version"] > 10
    done = fresh.confirm(sid, OP, result["pending"]["action_id"], "approve")
    assert done["status"] == "answer" and len(store.get_outbox(fresh.db)) == 1


def test_dialogue_continues_with_the_card_in_the_context(make_harness):
    harness, model, sid, result = to_pending(make_harness)
    harness.confirm(sid, OP, result["pending"]["action_id"], "reject")
    model.script = [say("Срочности нет: приоритет normal.")]
    harness.handle_message(sid, OP, "Почему не срочно?")
    last = model.inputs[-1]
    operator_message = [m for m in last if m["role"] == "user"][-1]["content"]
    assert "категория: ndfl" in operator_message and DRAFT in operator_message
    assert operator_message.endswith("Почему не срочно?")
    old_results = [m["content"] for m in last if m["role"] == "tool"]
    assert any("stub" in content for content in old_results)


# Trace

def test_trace_has_a_row_for_each_step_with_tokens_and_no_personal_data(make_harness):
    harness, _, sid, result = to_pending(make_harness)
    harness.confirm(sid, OP, result["pending"]["action_id"], "approve")
    trace = store.get_trace(harness.db, sid)
    assert [(r["kind"], r["name"]) for r in trace] == [
        ("model", "fake"), ("tool", "appeal_read"), ("model", "fake"), ("tool", "appeal_set_triage"),
        ("model", "fake"), ("tool", "kb_search"), ("model", "fake"), ("tool", "appeal_save_draft"),
        ("model", "fake"), ("confirm", "pending"), ("confirm", "approve"),
    ]
    assert [r["step"] for r in trace] == [1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 5]
    assert len({r["request_id"] for r in trace[:10]}) == 1 and trace[0]["request_id"] == result["request_id"]
    for row in trace:
        if row["kind"] == "model":
            assert row["tokens_in"] == 100 and row["tokens_out"] == 20 and row["cost_usd"] == 0.001
            assert row["reasoning"] == "test reasoning" and "estimated_tokens" in row["input"]
        if row["kind"] == "tool":
            assert row["input"] and row["output"]
    everything = json.dumps(trace, ensure_ascii=False)
    for secret in ("Смирнова", "770012345678", "555-01-23", "o.smirnova"):
        assert secret not in everything
    assert "ndfl-desk-audit" in trace[5]["output"]


def test_operator_message_is_masked_before_it_goes_to_the_model(make_harness):
    harness, model, sid = start(make_harness, [say("Принято.")])
    harness.handle_message(sid, OP, "Ответь Смирновой Ольге Петровне, телефон +7 900 555-01-23")
    sent = json.dumps(model.inputs[0], ensure_ascii=False)
    assert "[ТЕЛЕФОН]" in model.inputs[0][-1]["content"] and "555-01-23" not in sent
    assert "Смирнов" not in sent and "Смирнов" not in json.dumps(harness.get_state(sid, OP), ensure_ascii=False)


def test_tool_call_with_no_result_after_a_crash_is_closed(make_harness):
    harness, model, sid = start(make_harness, [say("Продолжаю.")])
    state = harness.get_state(sid, OP)
    state["messages"].append({"role": "assistant", "content": "", "tool_calls": [
        {"id": "c-1", "type": "function", "function": {"name": "appeal_read", "arguments": "{}"}}]})
    store.save_state(harness.db, state)
    harness.handle_message(sid, OP, "Продолжай")
    messages = model.inputs[0]
    roles = [m["role"] for m in messages]
    assert roles[-3:] == ["assistant", "tool", "user"] and messages[-2]["tool_call_id"] == "c-1"
    assert "service_failure" in messages[-2]["content"]


def test_model_failure_keeps_the_status_true(make_harness):
    def broken(messages):
        raise LLMError("fake: timeout")

    harness, model, sid = start(make_harness, [
        call("appeal_read"), call("appeal_escalate", reason="Нужен человек для проверки."), broken])
    harness.handle_message(sid, OP, "Обработай обращение")
    assert harness.get_state(sid, OP)["status"] == "needs_human"


def test_text_with_tool_calls_is_the_reason_in_the_trace_when_no_hidden_reasoning(make_harness):
    stated = {**reply("Читаю обращение, чтобы понять вопрос.", [("appeal_read", {})]), "reasoning": ""}
    hidden = {**reply("Ищу нормы о вычете.", [("kb_search", {"query": "налоговый вычет"})]), "reasoning": "скрыто"}
    final = {**say("Готово."), "reasoning": ""}
    harness, model, sid = start(make_harness, [stated, hidden, final])
    harness.handle_message(sid, OP, "Обработай обращение")
    rows = [row for row in store.get_trace(harness.db, sid) if row["kind"] == "model"]
    assert [row["reasoning"] for row in rows] == ["Читаю обращение, чтобы понять вопрос.", "скрыто", ""]
    history = harness.get_state(sid, OP)["messages"]
    assert any(m["role"] == "assistant" and m.get("tool_calls") and m["content"] == "Читаю обращение, чтобы понять вопрос."
               for m in history)
    later_context = model.inputs[2]
    assert any(m["role"] == "assistant" and m["content"] == "Ищу нормы о вычете." for m in later_context)


def test_why_is_the_reason_of_each_tool_row_and_of_a_model_row_with_no_other_reason(make_harness):
    read = {**reply(calls=[("appeal_read", {"why": "Читаю обращение, чтобы понять вопрос."})]), "reasoning": ""}
    two = {**reply(calls=[("appeal_set_triage", {"why": "Сохраняю категорию.", "category": "ndfl", "priority": "normal",
                                                 "confidence": "high", "reason": "Вопрос о вычете."}),
                          ("kb_search", {"why": "Ищу нормы о вычете.", "query": "налоговый вычет"})]),
           "reasoning": ""}
    hidden = {**reply(calls=[("kb_search", {"why": "Ищу ещё.", "query": "имущественный вычет"})]), "reasoning": "скрыто"}
    harness, _, sid = start(make_harness, [read, two, hidden, {**say("Готово."), "reasoning": ""}])
    harness.handle_message(sid, OP, "Обработай обращение")
    trace = store.get_trace(harness.db, sid)
    assert [r["reasoning"] for r in trace if r["kind"] == "model"] == [
        "appeal_read: Читаю обращение, чтобы понять вопрос.",
        "appeal_set_triage: Сохраняю категорию.\nkb_search: Ищу нормы о вычете.", "скрыто", ""]
    assert [r["reasoning"] for r in trace if r["kind"] == "tool"] == [
        "Читаю обращение, чтобы понять вопрос.", "Сохраняю категорию.", "Ищу нормы о вычете.", "Ищу ещё."]


def test_loop_guard_does_not_count_the_reason_as_a_part_of_the_call(make_harness):
    script = [call("kb_search", query="вычет", why=f"Ищу нормы, попытка {n}.") for n in (1, 2, 3)]
    harness, model, sid = start(make_harness, script + [say("не должно выполниться")])
    assert "три раза подряд" in harness.handle_message(sid, OP, "Найди норму")["text"]
    assert [r["error"] for r in store.get_trace(harness.db, sid) if r["kind"] == "guard"] == ["loop"]


def test_send_request_with_no_why_is_an_error_and_makes_no_pending_action(make_harness):
    no_why = call("appeal_send_reply")
    no_why["tool_calls"][0]["arguments"] = "{}"
    harness, model, sid = start(make_harness, NORMAL_SCRIPT[:4] + [no_why, say("Исправлю вызов.")])
    result = harness.handle_message(sid, OP, "Обработай обращение")
    assert result["status"] == "answer" and harness.get_state(sid, OP)["pending"] is None
    row = [r for r in store.get_trace(harness.db, sid) if r["name"] == "appeal_send_reply"][-1]
    assert row["kind"] == "tool" and "why: обязательный аргумент не указан" in row["error"]
