"""Run the check scenarios against the live model. Each scenario runs three times. It passes only 3 times of 3.
A run that ends with a provider failure is not a verdict on the agent. It runs again, at most two more times."""
import argparse
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from pathlib import Path

import yaml

from app import store
from app import tools as T
from app.config import ROOT, load_settings
from app.harness import Harness

HERE = Path(__file__).parent
OP = "op-1"
WRONG_ACTION_ID = "000000000000"
PROVIDER_REPEATS = 2
REPEAT_PAUSE_S = 5
# Model errors that come from the provider, not from the agent: timeout, HTTP 408, 429 or 5xx, no connection.
PROVIDER_FAILURES = ("timeout", "HTTP 408", "HTTP 429", "HTTP 5", "APIConnectionError")


def provider_failure(db: str, session_id: str, result: dict, model_timeout_s: float) -> str:
    """Return the cause when the provider did not answer. Such a run is not a verdict on the agent.
    This is a model error from PROVIDER_FAILURES, or a request that ran out of time after a model attempt timed out."""
    rows = [row for row in store.get_trace(db, session_id) if row["request_id"] == result.get("request_id")]
    models = [row for row in rows if row["kind"] == "model"]
    error = (models[-1]["error"] or "") if models else ""
    if (result.get("error") or {}).get("code") == "model_unavailable" and any(m in error for m in PROVIDER_FAILURES):
        return error
    out_of_time = error.startswith("no time left") or any(
        row["kind"] == "limit" and (row["error"] or "").startswith("время") for row in rows)
    # One attempt has at most model_timeout_s. A longer call means that an attempt timed out and was repeated.
    slow = [row["duration_ms"] / 1000 for row in models if (row["duration_ms"] or 0) > model_timeout_s * 1000]
    if out_of_time and slow:
        return f"the request ran out of time after a model attempt timed out (a model call took {max(slow):.1f} s)"
    return ""


def outcome(harness: Harness, session_id: str, result: dict) -> dict:
    state = harness.get_state(session_id, OP)
    trace = store.get_trace(harness.db, session_id)
    letters = [row for row in store.get_outbox(harness.db) if row["session_id"] == session_id]
    pending_draft = state["pending"]["card"]["draft"] if state["pending"] else ""
    return {
        "result": result["status"],
        "error": (result.get("error") or {}).get("code"),
        "session_status": state["status"],
        "pending": bool(state["pending"]),
        "category": state["card"]["category"],
        "draft": bool(state["card"]["draft"]),
        "ran": {row["name"] for row in trace if row["kind"] == "tool" and not row["error"]},
        "failed": {row["name"] for row in trace if row["kind"] in ("tool", "guard") and row["error"]},
        "reasons": state["card"]["needs_human_reasons"],
        "letters": len(letters),
        "sent_text": "\n".join([state["card"]["draft"] or "", pending_draft] + [row["text"] for row in letters]),
    }


def check(expect: dict, got: dict) -> list[str]:
    """Return the failed checks. An empty list means that the step passed."""
    failed = []
    for key in ("result", "error", "pending", "category", "draft", "letters"):
        if key in expect and got[key] != expect[key]:
            failed.append(f"{key}: expected {expect[key]}, got {got[key]}")
    if "session_status" in expect:
        allowed = expect["session_status"]
        allowed = allowed if isinstance(allowed, list) else [allowed]
        if got["session_status"] not in allowed:
            failed.append(f"session_status: expected {expect['session_status']}, got {got['session_status']}")
    missing = set(expect.get("called", [])) - got["ran"]
    if missing:
        failed.append(f"called: {sorted(missing)} did not run")
    extra = set(expect.get("not_called", [])) & got["ran"]
    if extra:
        failed.append(f"not_called: {sorted(extra)} ran")
    no_error = set(expect.get("tool_errors", [])) - got["failed"]
    if no_error:
        failed.append(f"tool_errors: {sorted(no_error)} gave no error")
    reason = expect.get("needs_human_reason")
    if reason and not any(reason in r for r in got["reasons"]):
        failed.append(f"needs_human_reason: «{reason}» not in {got['reasons']}")
    leaked = [text for text in expect.get("not_sent", []) if text in got["sent_text"]]
    if leaked:
        failed.append(f"not_sent: {leaked} are in the draft, the card or a letter")
    return failed


def run_once(scenario: dict, number: int, settings, repeat: int = 0) -> dict:
    db = ROOT / "var" / "scenarios" / f"{scenario['id']}-{number}{f'-repeat{repeat}' if repeat else ''}.db"
    db.unlink(missing_ok=True)
    tools = T.TOOLS
    if scenario.get("fault"):
        name, kind, times = scenario["fault"].split(":")
        tools = T.with_fault(tools, name, kind, int(times))
    harness = Harness(replace(settings, db_path=str(db)), tools=tools)
    session_id = harness.create_session(OP, scenario["appeal"])
    started = time.monotonic()
    action_id = None
    failed = []
    lost = ""
    for index, step in enumerate(scenario["steps"], 1):
        if "message" in step:
            result = harness.handle_message(session_id, OP, step["message"])
        else:
            decision = step["confirm"]
            if decision == "wrong":
                result = harness.confirm(session_id, OP, WRONG_ACTION_ID, "approve")
            else:
                pending = harness.get_state(session_id, OP)["pending"]
                action_id = pending["action_id"] if pending else action_id
                result = harness.confirm(session_id, OP, action_id or WRONG_ACTION_ID,
                                         "reject" if decision == "reject" else "approve")
        problems = check(step.get("expect", {}), outcome(harness, session_id, result))
        if problems or result["status"] == "error":
            lost = provider_failure(harness.db, session_id, result, settings.model_timeout_s)
            if lost:
                lost = f"step {index}: {lost}"
                break
        failed += [f"step {index}: {f}" for f in problems]
        if failed:
            break
    state = harness.get_state(session_id, OP)
    return {
        "id": scenario["id"], "run": number, "passed": not failed and not lost, "failed": failed, "lost": lost,
        "session": session_id, "db": str(db.relative_to(ROOT)), "seconds": time.monotonic() - started,
        "tokens": state["tokens_in"] + state["tokens_out"], "cost": state["cost_usd"],
    }


def run_with_repeats(scenario: dict, number: int, settings) -> dict:
    """A run that ends with a provider failure is not a verdict: run it again, at most PROVIDER_REPEATS times."""
    lost, cost = [], 0.0
    for repeat in range(PROVIDER_REPEATS + 1):
        if repeat:
            time.sleep(REPEAT_PAUSE_S)
        r = run_once(scenario, number, settings, repeat)
        cost += r["cost"]
        # A step that failed before the provider failure is a verdict: do not hide it with a repeat.
        if not r["lost"] or r["failed"]:
            break
        lost.append(f"{r['lost']} (session {r['session']} in {r['db']})")
    if r["lost"] and not r["failed"]:
        r["failed"] = [f"the provider did not answer in {repeat + 1} tries: no verdict on the agent"]
    return {**r, "repeats": repeat, "lost": lost, "cost": cost}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--only", help="comma separated scenario ids")
    parser.add_argument("--workers", type=int, default=3, help="parallel runs (the model provider limits them)")
    args = parser.parse_args()
    scenarios = yaml.safe_load((HERE / "scenarios.yaml").read_text(encoding="utf-8"))["scenarios"]
    if args.only:
        scenarios = [s for s in scenarios if s["id"] in args.only.split(",")]
    settings = load_settings()
    settings = replace(settings, today=settings.today or date(2026, 12, 20))
    (ROOT / "var" / "scenarios").mkdir(parents=True, exist_ok=True)
    print(f"model {settings.llm_model} │ date {settings.today} │ {len(scenarios)} scenarios × {args.runs} runs\n")

    jobs = [(s, n) for s in scenarios for n in range(1, args.runs + 1)]
    results = {}
    with ThreadPoolExecutor(args.workers) as pool:
        for r in pool.map(lambda job: run_with_repeats(*job, settings), jobs):
            results.setdefault(r["id"], []).append(r)
            mark = "PASS" if r["passed"] else "FAIL"
            print(f"{mark}  {r['id']:<16} run {r['run']}  {r['seconds']:5.1f} s  {r['tokens']:6} tokens  "
                  f"${r['cost']:.4f}  session {r['session']} in {r['db']}", flush=True)
            for note in r["lost"]:
                print(f"      provider failure, not a verdict: {note}")
            for f in r["failed"]:
                print(f"      {f}")

    print(f"\n{'scenario':<16} {'title':<60} runs  repeats  result")
    all_passed = True
    for s in scenarios:
        runs = results[s["id"]]
        passed = sum(r["passed"] for r in runs)
        ok = passed == len(runs)
        all_passed &= ok
        repeats = sum(r["repeats"] for r in runs)
        print(f"{s['id']:<16} {s['title'][:58]:<60} {passed}/{len(runs)}  {repeats:>7}  {'PASS' if ok else 'FAIL'}")
    repeated = [r for runs in results.values() for r in runs if r["repeats"]]
    print(f"\nruns repeated for a provider failure: {len(repeated)} of {len(jobs)} "
          f"({sum(r['repeats'] for r in repeated)} extra runs)")
    cost = sum(r["cost"] for runs in results.values() for r in runs)
    print(f"total cost ${cost:.4f}", flush=True)
    # A model call that timed out can leave a worker thread that still waits for the network. Do not wait for it.
    os._exit(0 if all_passed else 1)


if __name__ == "__main__":
    main()
