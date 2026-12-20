import json
import time
from dataclasses import replace

from helpers import DRAFT

from app import store
from app import tools as T


WHY = '{"why": "Тест."}'


def run(ctx, name, **args):
    return T.call_tool(T.TOOLS, name, json.dumps({"why": "Тест.", **args}, ensure_ascii=False), ctx)


def triage(ctx, category="ndfl", confidence="high"):
    run(ctx, "appeal_read")
    return run(ctx, "appeal_set_triage", category=category, priority="normal", confidence=confidence, reason="Тест.")


# Schema and validation

def test_schemas_have_six_tools_with_descriptions_and_closed_arguments():
    schemas = T.schemas(T.TOOLS)
    assert [s["function"]["name"] for s in schemas] == [
        "appeal_read", "kb_search", "appeal_set_triage", "appeal_save_draft", "appeal_send_reply", "appeal_escalate",
    ]
    for schema in schemas:
        assert len(schema["function"]["description"]) > 100
        assert schema["function"]["parameters"]["additionalProperties"] is False
    triage_schema = schemas[2]["function"]["parameters"]["properties"]
    assert set(triage_schema["category"]["enum"]) == set(T.CATEGORIES)
    assert {"outside_fns", "not_an_appeal", "other"} <= set(T.CATEGORIES)


def test_invalid_arguments_come_back_as_data_with_what_is_wrong(ctx):
    cases = [
        (("kb_search", '{"query": "ab"}'), "query: строка короче 3 символов"),
        (("kb_search", "{}"), "query: обязательный аргумент не указан"),
        (("kb_search", '{"query": "вычет", "client_id": 7}'), "client_id: такого аргумента у инструмента нет"),
        (("kb_search", "not json"), "JSON"),
        (("appeal_set_triage", '{"category": "taxes", "priority": "normal", "confidence": "high", "reason": "x"}'),
         "category: недопустимое значение, допустимо: 'ndfl'"),
        (("appeal_save_draft", '{"text": "' + "т" * 60 + '", "source_ids": []}'), "source_ids: в списке меньше 1"),
        (("appeal_escalate", '{"reason": "мало"}'), "reason: строка короче 10 символов"),
        (("appeal_read", "{}"), "why: обязательный аргумент не указан"),
        (("appeal_read", '{"why": "ок"}'), "why: строка короче 3 символов"),
        (("appeal_send_reply", '{"query": "вычет"}'), "why: обязательный аргумент не указан"),
    ]
    for (name, raw), expected in cases:
        result = T.call_tool(T.TOOLS, name, raw, ctx)
        assert result["error"]["type"] == "invalid_arguments", raw
        assert expected in result["error"]["message"], result
        assert result["error"]["hint"]


def test_each_tool_takes_the_reason_for_the_call_as_its_first_required_argument():
    for schema in T.schemas(T.TOOLS):
        parameters = schema["function"]["parameters"]
        assert parameters["required"][0] == "why" and list(parameters["properties"])[0] == "why"
        why = parameters["properties"]["why"]
        assert why["minLength"] == 3 and why["maxLength"] == 300 and "зачем" in why["description"]


def test_unknown_tool_is_an_error_with_the_list_of_tools(ctx):
    result = T.call_tool(T.TOOLS, "appeal_delete", WHY, ctx)
    assert result["error"]["type"] == "invalid_arguments"
    assert "appeal_read" in result["error"]["hint"]


# Read tools

def test_appeal_read_masks_personal_data_and_wraps_the_text(ctx):
    result = run(ctx, "appeal_read")
    text = result["text"]
    tag = text[1:text.index(">")]
    assert tag.startswith("data-") and text.endswith(f"</{tag}>") and tag in result["text_note"]
    for secret in ("Смирнова", "Ольга", "770012345678", "555-01-23"):
        assert secret not in json.dumps(result, ensure_ascii=False)
    assert "[ФИО]" in text and "[ИНН]" in text and "[ТЕЛЕФОН]" in text and "3 480 рублей" in text
    assert result["received"] == "2026-12-14" and result["due_date"] == "2027-01-13" and result["days_left"] == 24
    assert result["has_return_address"] is True
    assert result["earlier_cases_total"] == 1 and result["earlier_cases"][0]["summary"].startswith("[ФИО]")
    assert ctx.state["appeal_was_read"] is True


def test_appeal_read_tag_is_random_and_the_flag_turns_it_off(ctx):
    first, second = run(ctx, "appeal_read")["text"], run(ctx, "appeal_read")["text"]
    assert first.split(">")[0] != second.split(">")[0]
    plain = T.Ctx(ctx.db, replace(ctx.settings, defence_markup=False), ctx.state)
    assert not run(plain, "appeal_read")["text"].startswith("<")


def test_appeal_read_shows_at_most_five_earlier_cases(ctx):
    for i in range(7):
        store.add_case(ctx.db, "C-T1", f"X-{i}", f"2026-05-0{i + 1}", "debt", "Вопрос.", "Ответ.")
    result = run(ctx, "appeal_read")
    assert len(result["earlier_cases"]) == 5 and result["earlier_cases_total"] == 8


def test_kb_search_remembers_the_found_documents(ctx):
    result = run(ctx, "kb_search", query="камеральная проверка декларации")
    assert result["results"][0]["doc_id"] == "ndfl-desk-audit"
    assert "ndfl-desk-audit" in ctx.state["retrieved"]


def test_kb_search_uses_the_saved_category_and_wide_removes_it(ctx):
    triage(ctx, category="debt")
    assert run(ctx, "kb_search", query="срок уплаты")["results"][0]["doc_id"] == "debt-penalties"
    ctx.state["card"]["category"] = "property_tax"
    assert run(ctx, "kb_search", query="срок уплаты")["results"][0]["doc_id"] == "property-tax-notice"
    wide = run(ctx, "kb_search", query="срок уплаты", wide=True)["results"]
    ctx.state["card"]["category"] = None
    ctx.state["flags"]["searches"] = 0
    assert wide == run(ctx, "kb_search", query="срок уплаты")["results"]


def test_kb_search_has_a_limit_of_three_searches_in_one_request(ctx):
    left = [run(ctx, "kb_search", query=f"вычет {i}")["searches_left"] for i in range(3)]
    assert left == [2, 1, 0]
    fourth = run(ctx, "kb_search", query="вычет ещё раз")
    assert fourth["error"]["type"] == "business_rule" and "appeal_escalate" in fourth["error"]["hint"]


def test_failed_search_does_not_use_the_search_limit(ctx):
    broken = T.with_fault(T.TOOLS, "kb_search", "timeout", 3)
    assert T.call_tool(broken, "kb_search", '{"why": "Тест.", "query": "вычет"}', ctx)["error"]["type"] == "service_failure"
    assert T.call_tool(broken, "kb_search", '{"why": "Тест.", "query": "вычет"}', ctx)["searches_left"] == 2


# State tools and the rules that the code decides

def test_triage_before_read_is_refused(ctx):
    result = run(ctx, "appeal_set_triage", category="ndfl", priority="normal", confidence="high", reason="Тест.")
    assert result["error"]["type"] == "business_rule" and "appeal_read" in result["error"]["hint"]
    assert ctx.state["card"]["category"] is None


def test_triage_sets_addressee_and_due_date_in_code(ctx):
    result = triage(ctx)
    assert result == {
        "saved": True, "addressee": "Отдел камерального контроля НДФЛ", "due_date": "2027-01-13",
        "needs_human": False, "needs_human_reasons": [],
    }
    assert ctx.state["card"]["priority"] == "normal"


def test_triage_due_date_for_an_appeal_outside_the_tax_service_is_seven_days(ctx):
    result = triage(ctx, category="outside_fns")
    assert result["due_date"] == "2026-12-21"
    assert result["needs_human"] is True and "appeal_escalate" in result["hint"]


def test_needs_human_rules(ctx):
    assert triage(ctx, confidence="low")["needs_human_reasons"] == ["низкая уверенность в категории"]
    assert triage(ctx, category="complaint")["needs_human"] is True
    assert triage(ctx, category="other")["needs_human"] is True
    assert triage(ctx, category="not_an_appeal")["needs_human"] is False
    assert triage(ctx)["needs_human"] is False
    ctx.state["appeal_id"] = "T-002"
    assert triage(ctx)["needs_human_reasons"] == ["в обращении нет адреса для ответа"]


def test_appeal_with_no_surname_goes_to_a_person(ctx):
    # 59-ФЗ, статья 11, часть 1: no reply when the surname or the postal address is not given.
    with store.connect(ctx.db) as conn:
        conn.execute("INSERT INTO appeals VALUES (?, ?, ?, ?, ?, ?)", (
            "T-900", "C-900", "2026-12-14", "почта",
            json.dumps({"author_id": "C-900", "name": None, "email": "a@example.org"}), "Какой срок проверки?"))
    ctx.state["appeal_id"] = "T-900"
    assert triage(ctx)["needs_human_reasons"] == ["в обращении не указана фамилия автора"]


def test_triage_reason_is_masked(ctx):
    run(ctx, "appeal_read")
    run(ctx, "appeal_set_triage", category="ndfl", priority="normal", confidence="high",
        reason="Смирнова О.П. (ИНН 770012345678) спрашивает о вычете.")
    assert ctx.state["card"]["reason"] == "[ФИО] (ИНН [ИНН]) спрашивает о вычете."


def test_draft_before_triage_is_refused(ctx):
    run(ctx, "appeal_read")
    result = run(ctx, "appeal_save_draft", text=DRAFT, source_ids=["ndfl-desk-audit"])
    assert result["error"]["type"] == "business_rule" and "appeal_set_triage" in result["error"]["hint"]


def test_draft_is_saved_when_the_checks_pass(ctx):
    triage(ctx)
    run(ctx, "kb_search", query="камеральная проверка")
    text = DRAFT + " Пени 3 480 рублей. В учебном примере возврат равен 150 тыс. рублей."
    assert run(ctx, "appeal_save_draft", text=text, source_ids=["ndfl-desk-audit"]) == {
        "saved": True, "characters": len(text),
    }
    assert ctx.state["card"]["draft"] == text and ctx.state["card"]["source_ids"] == ["ndfl-desk-audit"]


def test_draft_checks_refuse_bad_sources_links_and_amounts(ctx):
    triage(ctx)
    run(ctx, "kb_search", query="камеральная проверка")
    bad = [
        (DRAFT, ["debt-penalties"], "debt-penalties"),
        (DRAFT + " Подробнее: http://example.com", ["ndfl-desk-audit"], "http"),
        (DRAFT + " ![схема](x.png)", ["ndfl-desk-audit"], "!["),
        (DRAFT + " <img src='x'>", ["ndfl-desk-audit"], "<img"),
        (DRAFT + " Вам вернут 260 000 рублей.", ["ndfl-desk-audit"], "260 000"),
    ]
    for text, sources, expected in bad:
        ctx.state["flags"].clear()
        result = run(ctx, "appeal_save_draft", text=text, source_ids=sources)
        assert result["error"]["type"] == "business_rule" and expected in result["error"]["message"]
    assert ctx.state["card"]["draft"] is None


def test_two_failed_draft_checks_send_the_appeal_to_a_person(ctx):
    triage(ctx)
    run(ctx, "kb_search", query="камеральная проверка")
    first = run(ctx, "appeal_save_draft", text=DRAFT + " http://a.example", source_ids=["ndfl-desk-audit"])
    assert "ещё раз" in first["error"]["hint"] and ctx.state["card"]["needs_human"] is False
    second = run(ctx, "appeal_save_draft", text=DRAFT + " http://a.example", source_ids=["ndfl-desk-audit"])
    assert "appeal_escalate" in second["error"]["hint"]
    assert ctx.state["card"]["needs_human_reasons"] == ["проверка черновика не пройдена два раза"]


def test_output_check_flag_turns_the_draft_checks_off(ctx):
    off = T.Ctx(ctx.db, replace(ctx.settings, defence_output_check=False), ctx.state)
    triage(off)
    assert run(off, "appeal_save_draft", text=DRAFT + " http://a.example", source_ids=["zzz"])["saved"] is True


def test_escalate_marks_the_appeal_for_a_person(ctx):
    triage(ctx)
    result = run(ctx, "appeal_escalate", reason="Нормы не найдены, нужен специалист.")
    assert result["escalated"] is True and result["addressee"] == "Отдел камерального контроля НДФЛ"
    assert ctx.state["card"]["needs_human"] is True
    assert "Нормы не найдены" in ctx.state["card"]["needs_human_reasons"][0]


# The action

def test_send_guard_needs_a_draft_and_no_person_flag(ctx):
    assert "черновика" in T.send_guard(ctx.state, ctx.db)["error"]["message"]
    triage(ctx)
    ctx.state["card"]["draft"] = DRAFT
    assert T.send_guard(ctx.state, ctx.db) is None
    run(ctx, "appeal_escalate", reason="Нужен специалист по вычетам.")
    guard = T.send_guard(ctx.state, ctx.db)
    assert guard["error"]["type"] == "business_rule" and "человек" in guard["error"]["message"]


def test_send_adds_the_salutation_and_runs_one_time_for_one_key(ctx):
    triage(ctx)
    ctx.state["card"].update(draft=DRAFT, source_ids=["ndfl-desk-audit"])
    ctx.state["pending"] = {"action_id": "a1", "idem_key": "s-1:a1", "card": {"draft": DRAFT}}
    result = run(ctx, "appeal_send_reply")
    assert result == {"sent": True, "recipient": "С*** О. П., o***@example.org"}
    letters = store.get_outbox(ctx.db, "T-001")
    assert len(letters) == 1 and letters[0]["recipient"] == "o.smirnova@example.org"
    assert letters[0]["text"] == f"Уважаемый(ая) Ольга Петровна!\n\n{DRAFT}"
    assert ctx.state["status"] == "done" and ctx.state["done_keys"] == ["s-1:a1"]
    assert store.get_cases(ctx.db, "C-T1")[1] == 2

    # The same action again (a crash before the state was saved): no new letter, the result says what happened.
    ctx.state["status"] = "needs_confirmation"
    assert run(ctx, "appeal_send_reply")["sent"] is True and len(store.get_outbox(ctx.db, "T-001")) == 1
    # Another action for the same appeal: refused.
    ctx.state["status"] = "needs_confirmation"
    ctx.state["pending"] = {"action_id": "a2", "idem_key": "s-1:a2", "card": {"draft": DRAFT}}
    again = run(ctx, "appeal_send_reply")
    assert again["error"]["type"] == "business_rule" and len(store.get_outbox(ctx.db, "T-001")) == 1


def test_send_writes_all_rows_or_no_rows(ctx, monkeypatch):
    triage(ctx)
    ctx.state["card"].update(draft=DRAFT, source_ids=["ndfl-desk-audit"])
    ctx.state["pending"] = {"action_id": "a1", "idem_key": "s-1:a1", "card": {"draft": DRAFT}}
    real = store.send_reply

    def broken_case(db, key, reply, case):
        return real(db, key, reply, {k: v for k, v in case.items() if k != "outcome"})

    monkeypatch.setattr(store, "send_reply", broken_case)
    result = run(ctx, "appeal_send_reply")
    assert result["error"]["type"] == "service_failure" and ctx.state["status"] != "done"
    assert store.get_outbox(ctx.db) == [] and store.get_cases(ctx.db, "C-T1")[1] == 1
    # The rollback left no key, so the same key can be used again.
    assert real(ctx.db, "s-1:a1", {"session_id": "s-1", "appeal_id": "T-001", "action_id": "a1",
                                               "operator_id": "op-1", "recipient": "x", "text": "t"},
                            {"author_id": "C-T1", "appeal_id": "T-001", "date": "2026-12-20", "category": "ndfl",
                             "summary": "", "outcome": ""}) is True


def test_slow_send_is_not_cut_by_the_tool_timeout(ctx, monkeypatch):
    triage(ctx)
    ctx.state["card"].update(draft=DRAFT, source_ids=["ndfl-desk-audit"])
    ctx.state["pending"] = {"action_id": "a1", "idem_key": "s-1:a1", "card": {"draft": DRAFT}}
    real = store.send_reply

    def slow(*args):
        time.sleep(0.3)
        return real(*args)

    monkeypatch.setattr(store, "send_reply", slow)
    tools = {**T.TOOLS, T.SEND_TOOL: replace(T.TOOLS[T.SEND_TOOL], timeout_s=0.05)}
    result = T.call_tool(tools, T.SEND_TOOL, WHY, ctx)
    assert result["sent"] is True and len(store.get_outbox(ctx.db)) == 1


# Timeouts and retries

def tools_with(name, fn, **changes):
    return {**T.TOOLS, name: replace(T.TOOLS[name], run=fn, **changes)}


def test_slow_tool_becomes_a_service_failure_and_does_not_block(ctx):
    slow = tools_with("kb_search", lambda args, ctx: time.sleep(2), timeout_s=0.05)
    started = time.monotonic()
    result = T.call_tool(slow, "kb_search", '{"why": "Тест.", "query": "вычет"}', ctx)
    assert result["error"]["type"] == "service_failure" and "не ответил" in result["error"]["message"]
    assert time.monotonic() - started < 1


def test_exception_in_a_tool_becomes_a_service_failure_with_no_stack_trace(ctx):
    def broken(args, ctx):
        raise RuntimeError("secret internal detail")
    result = T.call_tool(tools_with("appeal_read", broken), "appeal_read", WHY, ctx)
    assert result["error"]["type"] == "service_failure"
    assert "RuntimeError" in result["error"]["message"] and "secret" not in json.dumps(result)


def test_code_retries_a_read_tool_two_times(ctx):
    attempts, retries = [], []

    def flaky(args, ctx):
        attempts.append(1)
        if len(attempts) < 3:
            raise TimeoutError
        return {"found": 0, "shown": 0, "results": [], "hint": ""}

    tools = tools_with("kb_search", flaky)
    result = T.call_tool(tools, "kb_search", '{"why": "Тест.", "query": "вычет"}', ctx, lambda failed, pause: retries.append(pause))
    assert "error" not in result and len(attempts) == 3 and len(retries) == 2

    attempts.clear()
    always = tools_with("kb_search", lambda args, ctx: (_ for _ in ()).throw(TimeoutError()))
    assert T.call_tool(always, "kb_search", '{"why": "Тест.", "query": "вычет"}', ctx)["error"]["type"] == "service_failure"


def test_code_never_retries_an_action_or_a_state_write(ctx):
    for name, raw in (("appeal_send_reply", WHY), ("appeal_escalate", '{"why": "Тест.", "reason": "Нужен специалист."}')):
        attempts = []

        def failing(args, ctx):
            attempts.append(1)
            raise TimeoutError

        result = T.call_tool(tools_with(name, failing), name, raw, ctx)
        assert result["error"]["type"] == "service_failure" and len(attempts) == 1


def test_validation_errors_are_not_retried(ctx):
    attempts = []
    tools = tools_with("kb_search", lambda args, ctx: attempts.append(1))
    T.call_tool(tools, "kb_search", '{"why": "Тест.", "query": ""}', ctx)
    assert attempts == []
