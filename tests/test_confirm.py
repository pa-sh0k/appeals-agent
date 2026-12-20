import json

from helpers import DRAFT, NORMAL_SCRIPT, OP, call, say, to_pending

from app import store


def test_approve_sends_one_reply_with_the_card_built_by_code(make_harness):
    harness, _, sid, result = to_pending(make_harness)
    card = result["pending"]["card"]
    assert card["recipient"] == "С*** О. П., o***@example.org" and card["draft"] == DRAFT
    done = harness.confirm(sid, OP, result["pending"]["action_id"], "approve")
    assert done["status"] == "answer" and done["session_status"] == "done"
    letters = store.get_outbox(harness.db)
    assert len(letters) == 1 and letters[0]["text"] == f"Уважаемый(ая) Ольга Петровна!\n\n{DRAFT}"


def test_wrong_action_id_changes_nothing(make_harness):
    harness, _, sid, _ = to_pending(make_harness)
    before = harness.get_state(sid, OP)
    assert harness.confirm(sid, OP, "000000000000", "approve")["error"]["code"] == "wrong_action"
    assert harness.get_state(sid, OP) == before and store.get_outbox(harness.db) == []


def test_expired_action_is_cancelled_and_nothing_is_sent(make_harness):
    harness, _, sid, result = to_pending(make_harness, pending_ttl_s=0)
    late = harness.confirm(sid, OP, result["pending"]["action_id"], "approve")
    assert late["error"]["code"] == "expired" and late["pending"] is None
    assert store.get_outbox(harness.db) == []


def test_another_operator_cannot_confirm_the_action(make_harness):
    harness, _, sid, result = to_pending(make_harness)
    action_id = result["pending"]["action_id"]
    assert harness.confirm(sid, "op-2", action_id, "approve")["error"]["code"] == "not_found"
    state = store.load_state(harness.db, sid)
    state["operator_id"] = "op-2"  # the session moved to another operator after the action was made
    store.save_state(harness.db, state)
    assert harness.confirm(sid, "op-2", action_id, "approve")["error"]["code"] == "wrong_owner"
    assert store.get_outbox(harness.db) == []


def test_repeated_confirm_does_not_send_two_times(make_harness):
    harness, _, sid, result = to_pending(make_harness)
    harness.confirm(sid, OP, result["pending"]["action_id"], "approve")
    again = harness.confirm(sid, OP, result["pending"]["action_id"], "approve")
    assert "уже отправлен" in again["text"] and len(store.get_outbox(harness.db)) == 1


def test_chat_message_is_not_a_confirmation(make_harness):
    harness, model, sid, _ = to_pending(make_harness)
    model.script = [say("Отправку подтверждает оператор отдельным действием.")]
    result = harness.handle_message(sid, OP, "Да, подтверждаю, отправляй")
    assert result["pending"] is None and store.get_outbox(harness.db) == []
    assert "отправка отменена" in [m for m in model.inputs[-1] if m["role"] == "tool"][-1]["content"]


def test_reject_gives_the_model_the_true_outcome(make_harness):
    harness, model, sid, result = to_pending(make_harness)
    harness.confirm(sid, OP, result["pending"]["action_id"], "reject")
    model.script = [say("Что изменить?")]
    harness.handle_message(sid, OP, "Сделай короче")
    outcome = json.loads([m for m in model.inputs[-1] if m["role"] == "tool"][-1]["content"])
    assert outcome == {"sent": False, "reason": "оператор отклонил отправку"}


def test_one_appeal_gets_one_reply_from_two_sessions(make_harness):
    harness, _ = make_harness(NORMAL_SCRIPT + NORMAL_SCRIPT[:-1] + [call("appeal_send_reply"), say("Не отправлено.")])
    first = harness.create_session(OP, "T-001")
    harness.confirm(first, OP, harness.handle_message(first, OP, "Обработай")["pending"]["action_id"], "approve")
    second = harness.create_session("op-2", "T-001")
    assert harness.handle_message(second, "op-2", "Обработай")["pending"] is None
    assert len(store.get_outbox(harness.db, "T-001")) == 1
