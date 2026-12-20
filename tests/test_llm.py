import time
from types import SimpleNamespace

import openai
import pytest
from helpers import TEST_DATA

from app import llm, store
from app.config import load_settings
from app.harness import Harness

GOOD = {"choices": [{"message": {"content": "Готово.", "tool_calls": None}}], "usage": {"prompt_tokens": 5},
        "model": "fallback"}


class FakeClient:
    """Stands in for the OpenAI client. Each item is a dict to return or an exception to raise."""

    calls = []
    bodies = []

    def __init__(self, base_url, api_key, max_retries):
        self.base_url = base_url
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        item = FakeClient.script[self.base_url].pop(0)
        FakeClient.calls.append((self.base_url, kwargs["timeout"]))
        FakeClient.bodies.append((self.base_url, kwargs.get("extra_body")))
        if isinstance(item, Exception):
            raise item
        if isinstance(item, float):
            time.sleep(item)  # a provider that sends nothing useful for this long
            return SimpleNamespace(model_dump=lambda: GOOD)
        return SimpleNamespace(model_dump=lambda: item)


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setattr(llm, "OpenAI", FakeClient)
    monkeypatch.setattr(llm, "RETRY_PAUSES_S", (0, 0))
    FakeClient.calls = []
    FakeClient.bodies = []
    settings = load_settings(llm_base_url="http://primary", llm_api_key="k", llm_model="m",
                             llm_fallback_base_url="http://fallback", llm_fallback_model="f", model_timeout_s=10)
    return llm.make_model(settings)


def test_reply_in_a_wrong_form_becomes_a_model_error(model):
    FakeClient.script = {"http://primary": [{"choices": [{"message": None}]}, "<html>502</html>"],
                         "http://fallback": [{"choices": [{"message": {"tool_calls": [{"id": "x"}]}}]}] * 2}
    with pytest.raises(llm.LLMError, match="bad response"):
        model([], [], 30)


def test_timeout_of_the_primary_goes_to_the_fallback(model):
    timeout = openai.APITimeoutError(request=SimpleNamespace(headers={}))
    FakeClient.script = {"http://primary": [timeout], "http://fallback": [GOOD]}
    assert model([], [], 30)["content"] == "Готово."
    assert [url for url, _ in FakeClient.calls] == ["http://primary", "http://fallback"]
    assert all(t <= 10 for _, t in FakeClient.calls)


def test_slow_reply_is_cut_by_the_whole_call_limit(model):
    settings = load_settings(llm_base_url="http://primary", llm_api_key="k", llm_model="m",
                             llm_fallback_base_url="http://fallback", llm_fallback_model="f", model_timeout_s=0.2)
    slow_then_good = llm.make_model(settings)
    FakeClient.script = {"http://primary": [1.0], "http://fallback": [GOOD]}
    started = time.monotonic()
    assert slow_then_good([], [], 30)["model"] == "fallback"
    assert time.monotonic() - started < 0.8


TIMEOUT = openai.APITimeoutError(request=SimpleNamespace(headers={}))


def single(**overrides):
    """A model with no fallback provider."""
    settings = load_settings(llm_base_url="http://primary", llm_api_key="k", llm_model="m",
                             llm_fallback_base_url="", llm_fallback_model="", **{"model_timeout_s": 10, **overrides})
    return llm.make_model(settings)


def test_timeout_with_no_fallback_tries_the_same_provider_again(model):
    FakeClient.script = {"http://primary": [TIMEOUT, GOOD]}
    assert single()([], [], 30)["content"] == "Готово."
    assert [url for url, _ in FakeClient.calls] == ["http://primary", "http://primary"]


def test_two_timeouts_with_no_fallback_give_a_model_error(model):
    FakeClient.script = {"http://primary": [TIMEOUT, TIMEOUT, GOOD]}
    with pytest.raises(llm.LLMError, match="m: timeout; attempts: 2"):
        single()([], [], 30)
    assert len(FakeClient.calls) == 2


def test_second_attempt_gets_only_the_time_left(model):
    FakeClient.script = {"http://primary": [2.0, GOOD]}
    assert single(model_timeout_s=1.0)([], [], 1.8)["content"] == "Готово."
    assert FakeClient.calls[0][1] == 1.0
    assert 0.5 < FakeClient.calls[1][1] < 0.85


def test_no_second_attempt_when_no_time_is_left(model):
    FakeClient.script = {"http://primary": [1.0, GOOD]}
    started = time.monotonic()
    with pytest.raises(llm.LLMError, match="timeout; attempts: 1"):
        single(model_timeout_s=0.3)([], [], 0.6)
    assert time.monotonic() - started < 0.5
    assert len(FakeClient.calls) == 1


def test_slow_first_attempt_is_cut_and_the_second_attempt_answers(model):
    FakeClient.script = {"http://primary": [1.0, GOOD]}
    started = time.monotonic()
    assert single(model_timeout_s=0.2)([], [], 30)["content"] == "Готово."
    assert time.monotonic() - started < 0.8


def test_session_stays_usable_when_all_attempts_time_out(model, settings):
    harness = Harness(settings, model=single(), data_dir=TEST_DATA)
    sid = harness.create_session("op-1", "T-001")
    FakeClient.script = {"http://primary": [TIMEOUT, TIMEOUT]}
    result = harness.handle_message(sid, "op-1", "Обработай обращение")
    assert result["error"]["code"] == "model_unavailable" and "timeout" not in result["text"]
    rows = [row for row in store.get_trace(harness.db, sid) if row["kind"] == "model"]
    assert rows[-1]["error"] == "m: timeout; attempts: 2"
    state = harness.get_state(sid, "op-1")
    assert state["status"] == "idle" and not state["pending"]
    FakeClient.script = {"http://primary": [GOOD]}
    assert harness.handle_message(sid, "op-1", "Продолжай")["text"] == "Готово."


LOW = {"reasoning": {"effort": "low"}}


def test_extra_body_goes_to_each_provider_and_keeps_the_usage_field(model):
    settings = load_settings(llm_base_url="https://openrouter.test/api/v1", llm_api_key="k", llm_model="m",
                             llm_extra_body={**LOW, "usage": {"include": False}},
                             llm_fallback_base_url="http://fallback", llm_fallback_model="f",
                             llm_fallback_extra_body={"temperature_note": 1}, model_timeout_s=10)
    FakeClient.script = {"https://openrouter.test/api/v1": [TIMEOUT], "http://fallback": [GOOD]}
    llm.make_model(settings)([], [], 30)
    assert FakeClient.bodies == [("https://openrouter.test/api/v1", {**LOW, "usage": {"include": True}}),
                                 ("http://fallback", {"temperature_note": 1})]


def test_empty_extra_body_sends_no_extra_fields(model):
    FakeClient.script = {"http://primary": [GOOD]}
    single(llm_extra_body={})([], [], 30)
    assert FakeClient.bodies == [("http://primary", None)]


def test_extra_body_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("LLM_EXTRA_BODY", '{"reasoning": {"effort": "low"}}')
    monkeypatch.setenv("LLM_FALLBACK_EXTRA_BODY", "")
    settings = load_settings()
    assert settings.llm_extra_body == LOW and settings.llm_fallback_extra_body == {}


@pytest.mark.parametrize("name", ["LLM_EXTRA_BODY", "LLM_FALLBACK_EXTRA_BODY"])
@pytest.mark.parametrize("value", ['["low"]', "effort=low", '"low"', '{"reasoning": '])
def test_extra_body_that_is_not_a_json_object_stops_the_start(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(SystemExit, match=f"{name} must be a JSON object"):
        load_settings()
