from datetime import date

from helpers import NORMAL_SCRIPT, call

from app import views

OP = "op-1"
TODAY = date(2026, 12, 20)


def processed(make_harness, script=NORMAL_SCRIPT, appeal="T-001"):
    harness, _ = make_harness(script)
    sid = harness.create_session(OP, appeal)
    harness.handle_message(sid, OP, "Обработай обращение")
    return harness, sid


def test_queue_has_one_row_for_each_appeal_with_the_card_of_its_session(make_harness):
    harness, sid = processed(make_harness)
    rows = {r["appeal_id"]: r for r in views.queue_rows(harness.db, TODAY)}
    assert set(rows) == {"T-001", "T-002", "T-003"}
    row = rows["T-001"]
    assert row["session_id"] == sid and row["status"] == "needs_confirmation"
    assert row["category"] == "ndfl" and row["category_title"] == "НДФЛ и налоговые вычеты"
    assert row["priority"] == "normal" and row["due_date"] == "2027-01-13" and row["days_left"] == 24
    assert row["draft"] and row["sources"][0]["doc_id"] == "ndfl-desk-audit"
    assert row["needs_human"] is False and row["pending_action"] and row["cost_usd"] > 0
    assert "770012345678" not in row["preview"] and "Смирнова" not in row["preview"]
    new = rows["T-002"]
    assert new["status"] == "new" and new["session_id"] is None and new["category"] is None
    assert new["due_date"] == "2027-01-15" and new["draft"] is None and new["sources"] == []


def test_queue_puts_appeals_that_need_a_person_first(make_harness):
    script = [
        call("appeal_read"),
        call("appeal_set_triage", category="outside_fns", priority="normal", confidence="high",
             reason="Вопрос о пенсии."),
        call("appeal_escalate", reason="Вопрос о пенсии вне компетенции ФНС."),
    ]
    harness, _ = processed(make_harness, script, appeal="T-003")
    rows = views.queue_rows(harness.db, TODAY)
    assert rows[0]["appeal_id"] == "T-003" and rows[0]["needs_human"] is True
    assert rows[0]["status"] == "needs_human" and rows[0]["needs_human_reasons"]


def test_queue_shows_the_newest_session_of_an_appeal(make_harness):
    harness, first = processed(make_harness)
    second = harness.create_session(OP, "T-001")
    rows = {r["appeal_id"]: r for r in views.queue_rows(harness.db, TODAY)}
    assert rows["T-001"]["session_id"] == second != first
    assert rows["T-001"]["status"] == "idle" and rows["T-001"]["draft"] is None


def test_trace_view_gives_the_cost_of_each_step_and_of_the_session(make_harness):
    harness, sid = processed(make_harness)
    view = views.trace_view(harness.db, sid, OP)
    state = harness.get_state(sid, OP)
    assert view["appeal_id"] == "T-001" and view["status"] == "needs_confirmation"
    assert [s["step"] for s in view["by_step"]] == [1, 2, 3, 4, 5]
    assert all(s["model_calls"] == 1 and s["tokens_in"] == 100 for s in view["by_step"])
    assert view["by_step"][0]["tool_calls"] == 1 and view["by_step"][4]["tool_calls"] == 0
    total = view["total"]
    assert total["model_calls"] == 5 and total["tool_calls"] == 4 and total["requests"] == 1
    assert total["tokens_in"] == state["tokens_in"] == 500 and total["tokens_out"] == state["tokens_out"]
    assert abs(total["cost_usd"] - state["cost_usd"]) < 1e-9
    assert len(view["rows"]) == len([r for r in view["rows"] if r["step"] in range(1, 6)])
    assert "step  model" in views.format_cost(view)


def test_trace_view_of_another_operator_or_an_unknown_session_is_none(make_harness):
    harness, sid = processed(make_harness)
    assert views.trace_view(harness.db, sid, "op-2") is None
    assert views.trace_view(harness.db, "no-such-session", OP) is None
    assert views.trace_view(harness.db, sid) is not None
