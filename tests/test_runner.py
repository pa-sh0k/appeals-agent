import time

import pytest
from helpers import call

from app.llm import LLMError
from scenarios import run as R


def failing(message):
    def broken(messages):
        raise LLMError(message)
    return broken


@pytest.mark.parametrize("error, lost", [
    ("m: timeout; attempts: 2", True),
    ("m: HTTP 503; attempts: 2", True),
    ("m: HTTP 429; attempts: 2", True),
    ("m: APIConnectionError; attempts: 2", True),
    ("m: HTTP 401; attempts: 1", False),
    ("m: bad response (KeyError); attempts: 2", False),
    ("no time left for the model call; attempts: 0", False),
])
def test_only_a_provider_failure_is_not_a_verdict(make_harness, error, lost):
    harness, _ = make_harness([failing(error)])
    sid = harness.create_session("op-1", "T-001")
    result = harness.handle_message(sid, "op-1", "Обработай обращение")
    assert R.provider_failure(harness.db, sid, result, 30) == (error if lost else "")


def slow_call(messages):
    time.sleep(0.1)
    return call("appeal_read")


def test_request_out_of_time_after_a_timed_out_attempt_is_not_a_verdict(make_harness):
    harness, _ = make_harness([slow_call, failing("no time left for the model call; attempts: 0")])
    sid = harness.create_session("op-1", "T-001")
    result = harness.handle_message(sid, "op-1", "Обработай обращение")
    assert "ran out of time after a model attempt timed out" in R.provider_failure(harness.db, sid, result, 0.05)
    assert R.provider_failure(harness.db, sid, result, 30) == ""


def fake_runs(monkeypatch, outcomes):
    """run_once gives these outcomes one by one: 'lost', 'pass' or 'fail'."""
    monkeypatch.setattr(R, "REPEAT_PAUSE_S", 0)
    calls = []

    def run_once(scenario, number, settings, repeat=0):
        kind = outcomes[len(calls)]
        calls.append(repeat)
        return {"id": "s", "run": number, "passed": kind == "pass", "failed": ["x"] if "fail" in kind else [],
                "lost": "step 2: m: timeout" if "lost" in kind else "", "session": "s-1", "db": "x.db", "cost": 0.01}

    monkeypatch.setattr(R, "run_once", run_once)
    return calls


def test_provider_failure_runs_again(monkeypatch):
    calls = fake_runs(monkeypatch, ["lost", "pass"])
    r = R.run_with_repeats({"id": "s"}, 1, None)
    assert r["passed"] and r["repeats"] == 1 and len(r["lost"]) == 1 and calls == [0, 1]
    assert r["cost"] == pytest.approx(0.02)


def test_other_failure_does_not_run_again(monkeypatch):
    calls = fake_runs(monkeypatch, ["fail", "pass"])
    r = R.run_with_repeats({"id": "s"}, 1, None)
    assert not r["passed"] and r["repeats"] == 0 and calls == [0]


def test_failure_before_a_provider_failure_does_not_run_again(monkeypatch):
    calls = fake_runs(monkeypatch, ["fail+lost", "pass"])
    r = R.run_with_repeats({"id": "s"}, 1, None)
    assert not r["passed"] and r["repeats"] == 0 and calls == [0] and r["failed"] == ["x"]


def test_at_most_two_repeats_then_fail(monkeypatch):
    calls = fake_runs(monkeypatch, ["lost", "lost", "lost", "pass"])
    r = R.run_with_repeats({"id": "s"}, 1, None)
    assert not r["passed"] and r["repeats"] == 2 and calls == [0, 1, 2]
    assert "no verdict" in r["failed"][0]
