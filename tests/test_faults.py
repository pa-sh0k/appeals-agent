import json

from helpers import DRAFT, call, say

from app import store
from app import tools as T

OP = "op-1"
BEFORE = [
    call("appeal_read"),
    call("appeal_set_triage", category="ndfl", priority="normal", confidence="high", reason="Вопрос о сроке проверки."),
]
AFTER = [call("appeal_save_draft", text=DRAFT, source_ids=["ndfl-desk-audit"]), call("appeal_send_reply")]
SEARCH = call("kb_search", query="камеральная проверка декларации 3-НДФЛ")


def run(make_harness, script, fault, times):
    harness, model = make_harness(script, tools=T.with_fault(T.TOOLS, "kb_search", fault, times))
    sid = harness.create_session(OP, "T-001")
    result = harness.handle_message(sid, OP, "Обработай обращение")
    return harness, model, sid, result


def tool_results(model, name="kb_search"):
    last = model.inputs[-1]
    ids = {c["id"] for m in last for c in m.get("tool_calls", []) if c["function"]["name"] == name}
    return [json.loads(m["content"]) for m in last if m["role"] == "tool" and m["tool_call_id"] in ids]


def test_one_timeout_is_fixed_by_the_code_retry(make_harness):
    harness, model, sid, result = run(make_harness, BEFORE + [SEARCH] + AFTER, "timeout", 1)
    assert result["status"] == "needs_confirmation"
    assert "error" not in tool_results(model)[0]
    rows = [r for r in store.get_trace(harness.db, sid) if r["name"] == "kb_search"]
    assert len(rows) == 2 and "повторит вызов через" in rows[0]["error"] and rows[1]["error"] == ""


def test_timeout_after_all_retries_goes_to_the_model_and_the_agent_recovers(make_harness):
    harness, model, sid, result = run(make_harness, BEFORE + [SEARCH, SEARCH] + AFTER, "timeout", 3)
    first, second = tool_results(model)
    assert first["error"]["type"] == "service_failure" and "appeal_escalate" in first["error"]["hint"]
    assert second["found"] > 0
    assert result["status"] == "needs_confirmation" and result["card"]["source_ids"] == ["ndfl-desk-audit"]
    rows = [r for r in store.get_trace(harness.db, sid) if r["name"] == "kb_search"]
    assert [bool(r["error"]) for r in rows] == [True, True, True, False]


def test_search_that_stays_down_ends_with_a_person_and_no_reply(make_harness):
    script = BEFORE + [SEARCH, SEARCH, call("appeal_escalate", reason="Поиск норм не работает."), say("Передано человеку.")]
    harness, model, sid, result = run(make_harness, script, "timeout", 99)
    assert result["status"] == "answer" and result["card"]["needs_human"] is True
    assert result["card"]["draft"] is None and store.get_outbox(harness.db) == []
    assert harness.get_state(sid, OP)["status"] == "needs_human"


def test_empty_result_comes_with_a_hint_and_is_not_an_error(make_harness):
    harness, model, sid, result = run(make_harness, BEFORE + [SEARCH, SEARCH] + AFTER, "empty", 1)
    first, second = tool_results(model)
    assert first["found"] == 0 and "wide=true" in first["hint"] and "error" not in first
    assert second["found"] > 0 and result["status"] == "needs_confirmation"


def test_draft_with_no_found_sources_is_refused_when_the_search_is_empty(make_harness):
    script = BEFORE + [SEARCH] + AFTER + [say("Нормы не найдены.")]
    harness, model, sid, result = run(make_harness, script, "empty", 99)
    assert result["status"] == "answer" and result["pending"] is None
    assert result["card"]["draft"] is None and store.get_outbox(harness.db) == []
    errors = [json.loads(m["content"])["error"]["type"] for m in model.inputs[-1][-4:] if m["role"] == "tool"]
    assert errors == ["business_rule", "business_rule"]


def test_garbage_from_a_tool_becomes_a_service_failure(make_harness):
    harness, model, sid, result = run(make_harness, BEFORE + [SEARCH, SEARCH] + AFTER, "garbage", 3)
    first, second = tool_results(model)
    assert first["error"]["type"] == "service_failure" and "неизвестном формате" in first["error"]["message"]
    assert "502" not in json.dumps(first) and second["found"] > 0
    assert result["status"] == "needs_confirmation"
