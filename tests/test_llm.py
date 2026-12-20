import time
from types import SimpleNamespace

import openai
import pytest

from app import llm
from app.config import load_settings

GOOD = {"choices": [{"message": {"content": "Готово.", "tool_calls": None}}], "usage": {"prompt_tokens": 5},
        "model": "fallback"}


class FakeClient:
    """Stands in for the OpenAI client. Each item is a dict to return or an exception to raise."""

    calls = []

    def __init__(self, base_url, api_key, max_retries):
        self.base_url = base_url
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        item = FakeClient.script[self.base_url].pop(0)
        FakeClient.calls.append((self.base_url, kwargs["timeout"]))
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
