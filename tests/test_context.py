import json
from dataclasses import replace

from app.context import SYSTEM_PROMPT, build_context, card_note, estimate_tokens
from app.harness import new_state


def assistant_call(call_id, name):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": call_id, "type": "function", "function": {"name": name, "arguments": "{}"}},
    ]}


def tool_result(call_id, name, size):
    return {"role": "tool", "tool_call_id": call_id, "name": name, "content": json.dumps({"text": "я" * size}, ensure_ascii=False)}


def turn(n, size=1000):
    return [
        {"role": "user", "content": f"вопрос {n}", "note": f"карточка {n}"},
        assistant_call(f"c{n}", "kb_search"),
        tool_result(f"c{n}", "kb_search", size),
        {"role": "assistant", "content": f"ответ {n}"},
    ]


def state_with(*turns):
    state = new_state("s-1", "op-1", "T-001")
    state["messages"] = [m for t in turns for m in t]
    return state


def test_system_prompt_is_first_and_stable(settings):
    one = build_context(state_with(turn(1)), settings)
    two = build_context(state_with(turn(1), turn(2)), settings)
    assert one[0] == two[0] == {"role": "system", "content": SYSTEM_PROMPT}
    assert "2026" not in SYSTEM_PROMPT


def test_history_only_grows_inside_a_turn(settings):
    state = state_with(turn(1), turn(2)[:1])
    before = build_context(state, settings)
    state["messages"] += turn(2)[1:3]
    after = build_context(state, settings)
    assert after[:len(before)] == before


def test_old_tool_results_become_a_stub_that_says_how_to_get_the_data_again(settings):
    messages = build_context(state_with(turn(1), turn(2)), settings)
    old, fresh = [m for m in messages if m["role"] == "tool"]
    assert "kb_search" in json.loads(old["content"])["stub"] and old["tool_call_id"] == "c1"
    assert len(fresh["content"]) > 1000


def test_short_old_tool_results_stay(settings):
    messages = build_context(state_with(turn(1, size=50), turn(2)), settings)
    assert "stub" not in messages[3]["content"]


def test_note_goes_only_to_the_operator_message_of_the_current_turn(settings):
    messages = build_context(state_with(turn(1), turn(2)), settings)
    users = [m["content"] for m in messages if m["role"] == "user"]
    assert users == ["вопрос 1", "карточка 2\nвопрос 2"]
    assert all("note" not in m and "name" not in m for m in messages)


def test_history_is_cut_by_whole_turns_under_the_budget(settings):
    state = state_with(*[turn(n, size=300) for n in range(1, 9)])
    small = replace(settings, history_token_budget=500)
    messages = build_context(state, small)
    assert estimate_tokens(messages[1:]) <= 500
    assert messages[1]["role"] == "user" and messages[-1]["content"] == "ответ 8"
    assert 1 < len([m for m in messages if m["role"] == "user"]) < 8
    call_ids = {c["id"] for m in messages for c in m.get("tool_calls", [])}
    assert call_ids == {m["tool_call_id"] for m in messages if m["role"] == "tool"}


def test_current_turn_stays_even_when_it_is_over_the_budget(settings):
    state = state_with(turn(1), turn(2, size=9000))
    messages = build_context(state, replace(settings, history_token_budget=100))
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "tool", "assistant"]
    assert len(messages[3]["content"]) > 9000


def test_card_note_shows_the_state_fields(settings):
    state = new_state("s-1", "op-1", "T-001")
    assert card_note(state) == ""
    state["appeal_was_read"] = True
    state["card"].update(category="ndfl", priority="normal", confidence="high", draft="Текст ответа.",
                         source_ids=["a"], due_date="2027-01-13", needs_human=True, needs_human_reasons=["причина"])
    state["retrieved"] = ["a", "b"]
    note = card_note(state)
    for part in ("категория: ndfl", "2027-01-13", "да (причина)", "«Текст ответа.»", "a, b"):
        assert part in note
