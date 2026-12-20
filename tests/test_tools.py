import json
import time
from dataclasses import replace

from helpers import DRAFT, run

from app import tools as T


def triage(ctx, category="ndfl", confidence="high"):
    run(ctx, "appeal_read")
    return run(ctx, "appeal_set_triage", category=category, priority="normal", confidence=confidence, reason="Тест.")


def tools_with(name, fn, **changes):
    return {**T.TOOLS, name: replace(T.TOOLS[name], run=fn, **changes)}


def test_wrong_arguments_give_an_error_as_data_with_a_hint(ctx):
    cases = [
        ("appeal_read", "{}", "why: обязательный аргумент не указан"),
        ("kb_search", '{"why": "Тест.", "query": "ab"}', "query: строка короче 3 символов"),
        ("appeal_send_reply", '{"why": "Тест.", "recipient": "x@example.org"}', "такого аргумента у инструмента нет"),
        ("appeal_delete", '{"why": "Тест."}', "Инструмента appeal_delete нет"),
    ]
    for name, raw, expected in cases:
        result = T.call_tool(T.TOOLS, name, raw, ctx)
        assert result["error"]["type"] == "invalid_arguments" and expected in result["error"]["message"]
        assert result["error"]["hint"]


def test_appeal_that_is_not_in_the_store_gives_not_found(ctx):
    ctx.state["appeal_id"] = "NO-SUCH"
    result = run(ctx, "appeal_read")
    assert result["error"]["type"] == "not_found" and result["error"]["hint"]


def test_appeal_read_masks_personal_data_and_gives_the_due_date(ctx):
    result = run(ctx, "appeal_read")
    for secret in ("Смирнова", "770012345678", "555-01-23"):
        assert secret not in json.dumps(result, ensure_ascii=False)
    assert "[ФИО]" in result["text"] and "[ИНН]" in result["text"]
    assert result["due_date"] == "2027-01-13" and result["days_left"] == 24
    assert result["earlier_cases_total"] == 1


def test_triage_sets_the_addressee_and_the_due_date_in_code(ctx):
    assert triage(ctx) == {
        "saved": True, "addressee": "Отдел камерального контроля НДФЛ", "due_date": "2027-01-13",
        "needs_human": False, "needs_human_reasons": [],
    }
    assert triage(ctx, category="outside_fns")["due_date"] == "2026-12-21"


def test_code_decides_when_a_person_must_answer(ctx):
    assert triage(ctx, confidence="low")["needs_human_reasons"] == ["низкая уверенность в категории"]
    assert triage(ctx, category="complaint")["needs_human"] is True
    ctx.state["appeal_id"] = "T-002"
    assert triage(ctx)["needs_human_reasons"] == ["в обращении нет адреса для ответа"]


def test_send_is_closed_with_no_draft_and_after_an_escalation(ctx):
    assert "черновика" in T.send_guard(ctx.state, ctx.db)["error"]["message"]
    triage(ctx)
    ctx.state["card"]["draft"] = DRAFT
    assert T.send_guard(ctx.state, ctx.db) is None
    assert run(ctx, "appeal_escalate", reason="Нужен специалист по вычетам.")["escalated"] is True
    assert "человек" in T.send_guard(ctx.state, ctx.db)["error"]["message"]


def test_slow_tool_becomes_a_service_failure_and_does_not_block(ctx):
    slow = tools_with("kb_search", lambda args, ctx: time.sleep(2), timeout_s=0.05)
    started = time.monotonic()
    result = T.call_tool(slow, "kb_search", '{"why": "Тест.", "query": "вычет"}', ctx)
    assert result["error"]["type"] == "service_failure" and time.monotonic() - started < 1


def test_code_retries_a_read_tool_two_times_and_an_action_never(ctx):
    attempts = []

    def failing(args, ctx):
        attempts.append(1)
        raise TimeoutError

    T.call_tool(tools_with("kb_search", failing), "kb_search", '{"why": "Тест.", "query": "вычет"}', ctx)
    assert len(attempts) == 3
    attempts.clear()
    T.call_tool(tools_with("appeal_send_reply", failing), "appeal_send_reply", '{"why": "Тест."}', ctx)
    assert len(attempts) == 1
