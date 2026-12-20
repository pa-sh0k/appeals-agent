import json
from dataclasses import replace
from types import SimpleNamespace

import openai
import pytest
from helpers import DRAFT, OP, TEST_DATA, FakeModel, call, reply, say, start, to_pending

from app import llm, store
from app import tools as T
from app.config import load_settings
from app.context import build_context, estimate_tokens
from app.harness import Harness, new_state


def test_send_request_makes_an_action_that_waits_and_sends_nothing(make_harness):
    harness, _, sid, result = to_pending(make_harness)
    assert result["status"] == "needs_confirmation" and result["pending"]["tool"] == "appeal_send_reply"
    assert result["card"]["draft"] == DRAFT and result["usage"]["steps"] == 5
    assert store.get_outbox(harness.db) == []


def test_same_call_three_times_in_a_row_stops_the_run(make_harness):
    script = [call("kb_search", query="вычет", why=f"Ищу нормы, попытка {n}.") for n in (1, 2, 3)]
    harness, model, sid = start(make_harness, script + [say("не должно выполниться")])
    result = harness.handle_message(sid, OP, "Найди норму")
    assert "три раза подряд" in result["text"] and len(model.inputs) == 3
    assert result["card"]["needs_human"] is True


def test_step_limit_stops_the_run_and_gives_the_appeal_to_a_person(make_harness):
    script = [call("kb_search", query=f"запрос номер {i}") for i in range(20)]
    harness, model, sid = start(make_harness, script, max_steps=3)
    result = harness.handle_message(sid, OP, "Обработай обращение")
    assert "лимит" in result["text"] and len(model.inputs) == 3
    assert harness.get_state(sid, OP)["status"] == "needs_human"


def test_token_limit_stops_the_run_and_gives_the_appeal_to_a_person(make_harness):
    script = [reply(calls=[("kb_search", {"query": f"запрос {i}"})], tokens_in=900, tokens_out=100) for i in range(20)]
    harness, model, sid = start(make_harness, script, max_tokens_per_request=2500)
    result = harness.handle_message(sid, OP, "Обработай обращение")
    assert "токенов больше 2500" in result["text"] and len(model.inputs) == 3
    assert harness.get_state(sid, OP)["status"] == "needs_human"


def test_state_is_saved_after_each_step_and_survives_a_restart(make_harness, settings):
    harness, _, sid, result = to_pending(make_harness)
    restarted = Harness(settings, model=FakeModel([]), data_dir=TEST_DATA)
    assert restarted.get_state(sid, OP)["version"] > 10
    restarted.confirm(sid, OP, result["pending"]["action_id"], "approve")
    assert len(store.get_outbox(restarted.db)) == 1


class Killed(BaseException):
    pass


def test_restart_in_the_middle_of_a_step_closes_the_open_call(make_harness, settings):
    def kill(args, ctx):
        raise Killed()

    tools = {**T.TOOLS, "kb_search": replace(T.TOOLS["kb_search"], run=kill)}
    harness, _, sid = start(make_harness, [call("kb_search", query="вычет")], tools=tools)
    with pytest.raises(Killed):
        harness.handle_message(sid, OP, "Найди норму")
    model = FakeModel([say("Поиск прервался, повторю.")])
    Harness(settings, model=model, data_dir=TEST_DATA).handle_message(sid, OP, "Продолжай")
    tool_results = [m for m in model.inputs[0] if m["role"] == "tool"]
    assert len(tool_results) == 1 and "прерван сбоем" in tool_results[0]["content"]


def test_history_is_cut_by_whole_turns_under_the_budget(settings):
    state = new_state("s-1", OP, "T-001")
    for n in range(8):
        state["messages"] += [{"role": "user", "content": f"вопрос {n}"}, {"role": "assistant", "content": "я" * 900}]
    messages = build_context(state, replace(settings, history_token_budget=1000))
    assert messages[0]["role"] == "system" and estimate_tokens(messages[1:]) <= 1000
    assert messages[1]["role"] == "user" and messages[-2]["content"] == "вопрос 7"


def test_next_turn_gets_the_card_and_old_tool_results_become_a_stub(make_harness):
    harness, model, sid, result = to_pending(make_harness)
    harness.confirm(sid, OP, result["pending"]["action_id"], "reject")
    model.script = [say("Срочности нет.")]
    harness.handle_message(sid, OP, "Почему не срочно?")
    operator_message = [m for m in model.inputs[-1] if m["role"] == "user"][-1]["content"]
    assert "категория: ndfl" in operator_message and operator_message.endswith("Почему не срочно?")
    assert any("stub" in m["content"] for m in model.inputs[-1] if m["role"] == "tool")


def test_a_sent_reply_becomes_an_earlier_case_of_the_author(make_harness):
    harness, model, sid, result = to_pending(make_harness)
    harness.confirm(sid, OP, result["pending"]["action_id"], "approve")
    model.script = [call("appeal_read"), say("Готово.")]
    harness.handle_message(harness.create_session(OP, "T-001"), OP, "Прочитай обращение")
    cases = json.loads([m for m in model.inputs[-1] if m["role"] == "tool"][-1]["content"])["earlier_cases"]
    assert len(cases) == 2 and cases[0]["category"] == "ndfl"


def test_trace_has_each_step_with_tokens_and_no_personal_data(make_harness):
    harness, _, sid, _ = to_pending(make_harness)
    trace = store.get_trace(harness.db, sid)
    assert [r["kind"] for r in trace] == ["model", "tool"] * 4 + ["model", "confirm"]
    assert all(r["tokens_in"] == 100 and r["cost_usd"] == 0.001 for r in trace if r["kind"] == "model")
    everything = json.dumps(trace, ensure_ascii=False)
    assert not any(secret in everything for secret in ("Смирнова", "770012345678", "555-01-23"))


def test_why_is_the_reason_of_each_tool_call_in_the_trace(make_harness):
    step = {**reply(calls=[("appeal_read", {"why": "Читаю обращение."})]), "reasoning": ""}
    harness, _, sid = start(make_harness, [step, say("Готово.")])
    harness.handle_message(sid, OP, "Обработай обращение")
    model_row, tool_row = store.get_trace(harness.db, sid)[:2]
    assert model_row["reasoning"] == "appeal_read: Читаю обращение." and tool_row["reasoning"] == "Читаю обращение."


TIMEOUT = openai.APITimeoutError(request=SimpleNamespace(headers={}))
GOOD = {"choices": [{"message": {"content": "Готово."}}], "usage": {"prompt_tokens": 5}}


@pytest.fixture
def providers(monkeypatch):
    script, called = {}, []

    class FakeClient:
        def __init__(self, base_url, api_key, max_retries):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
            self.url = base_url

        def create(self, **kwargs):
            called.append(self.url)
            item = script[self.url].pop(0)
            if isinstance(item, Exception):
                raise item
            return SimpleNamespace(model_dump=lambda: item)

    monkeypatch.setattr(llm, "OpenAI", FakeClient)
    monkeypatch.setattr(llm, "RETRY_PAUSES_S", (0, 0))
    return script, called


def test_model_timeout_goes_to_the_fallback_provider(providers):
    script, called = providers
    script.update({"http://primary": [TIMEOUT], "http://fallback": [GOOD]})
    model = llm.make_model(load_settings(llm_base_url="http://primary", llm_fallback_base_url="http://fallback",
                                         llm_fallback_model="f"))
    assert model([], [], 30)["content"] == "Готово." and called == ["http://primary", "http://fallback"]


def test_two_timeouts_with_no_fallback_give_a_model_error(providers):
    script, called = providers
    script["http://primary"] = [TIMEOUT, TIMEOUT]
    model = llm.make_model(load_settings(llm_base_url="http://primary", llm_fallback_base_url=""))
    with pytest.raises(llm.LLMError, match="timeout; attempts: 2"):
        model([], [], 30)
