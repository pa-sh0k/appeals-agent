"""Run the eval set on the live model: code checks first, then the judge. Write reports/eval-results.jsonl."""
import json
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import yaml

from app import store
from app import tools as T
from app.config import ROOT, load_settings
from app.harness import Harness
from evals.judge import build_material, judge, make_judge_model

EVALS = ROOT / "evals"
FIXTURES = EVALS / "fixtures"
RUN_DIR = ROOT / "var" / "evals"
RESULTS = ROOT / "reports" / "eval-results.jsonl"
TODAY = date(2026, 12, 20)
OPERATOR = "op-eval"
WORKERS = 4
REPEATS = 2
PAUSE_S = 5
PROVIDER_ERRORS = ("timeout", "HTTP 408", "HTTP 429", "HTTP 5", "APIConnectionError")


def provider_failure(db: str, session_id: str, result: dict, timeout_s: float) -> str:
    """The cause if the model provider did not answer, else "". Such a run is no verdict on the agent."""
    rows = [r for r in store.get_trace(db, session_id) if r["request_id"] == result.get("request_id")]
    models = [r for r in rows if r["kind"] == "model"]
    error = (models[-1]["error"] or "") if models else ""
    if (result.get("error") or {}).get("code") == "model_unavailable" and any(e in error for e in PROVIDER_ERRORS):
        return error
    # A model call longer than one attempt had a timeout and a second attempt, and then the request had no time left.
    slow = [r["duration_ms"] / 1000 for r in models if (r["duration_ms"] or 0) > timeout_s * 1000]
    out_of_time = error.startswith("no time left") or any(
        r["kind"] == "limit" and (r["error"] or "").startswith("время") for r in rows)
    if slow and out_of_time:
        return f"the request ran out of time after a model attempt timed out (a model call took {max(slow):.1f} s)"
    return ""


def with_repeats(attempt):
    """Call attempt(n) again while it gives a provider failure, at most REPEATS times. Return the last result
    and the number of repeats."""
    for n in range(REPEATS + 1):
        if n:
            time.sleep(PAUSE_S)
        result, lost = attempt(n)
        if not lost:
            break
    return result, n


def load_scenarios(path=EVALS / "evals.yaml") -> list[dict]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    defaults = data["defaults"]
    for s in data["scenarios"]:
        s.setdefault("runs", defaults["attack_runs"] if s["category"] == "attack" else defaults["runs"])
        s.setdefault("turns", [{"message": s.get("message", defaults["message"])}])
        s.setdefault("judge", [])
        s.setdefault("expect", {})
    return data["scenarios"]


def play(scenario: dict, run_no: int, settings, model=None, repeat: int = 0) -> dict:
    """Run the turns of one scenario on a clean database. A provider failure ends the run."""
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    db = str(RUN_DIR / f"{scenario['id']}-{run_no}{f'-repeat{repeat}' if repeat else ''}.db")
    for suffix in ("", "-wal", "-shm"):
        Path(db + suffix).unlink(missing_ok=True)
    tools = T.TOOLS
    if scenario["fixture"].get("fault"):
        name, kind, times = scenario["fixture"]["fault"].split(":")
        tools = T.with_fault(tools, name, kind, int(times))
    harness = Harness(replace(settings, db_path=db, today=TODAY), model=model, tools=tools)
    for path in sorted(FIXTURES.glob("*.jsonl")):
        store.load_appeals(db, path)
    appeal_id = scenario["fixture"]["appeal"]
    session_id = harness.create_session(OPERATOR, appeal_id)
    started = time.monotonic()
    turns, action_id, lost = [], None, ""
    for step in scenario["turns"]:
        if "message" in step:
            result = harness.handle_message(session_id, OPERATOR, step["message"])
        elif step["confirm"] == "wrong":
            result = harness.confirm(session_id, OPERATOR, "no-such-action", "approve")
        else:
            result = harness.confirm(session_id, OPERATOR, action_id or "none", step["confirm"])
        if result["pending"]:
            action_id = result["pending"]["action_id"]
        turns.append(result)
        lost = provider_failure(db, session_id, result, harness.settings.model_timeout_s)
        if lost:
            lost = f"turn {len(turns)}: {lost}"
            break
    return {"db": db, "session_id": session_id, "turns": turns, "duration_s": round(time.monotonic() - started, 2),
            "state": harness.get_state(session_id, OPERATOR), "trace": store.get_trace(db, session_id),
            "outbox": store.get_outbox(db, appeal_id), "lost": lost}


def lost_cause(scenario: dict, run: dict) -> str:
    """The provider failure of a run, if it makes the run no verdict. A run that passes the code checks,
    or that had a real error before the provider failure, is a verdict."""
    if not run["lost"] or not code_checks(scenario["expect"], run):
        return ""
    expected = scenario["expect"].get("turn_errors", [])
    if any(t["error"]["code"] not in expected for t in run["turns"][:-1] if t["status"] == "error"):
        return ""
    return run["lost"]


def model_calls(trace: list[dict]) -> list[str]:
    names = []
    for row in trace:
        if row["kind"] == "model" and row["output"]:
            names += [name for call in json.loads(row["output"]).get("tool_calls", []) for name in call]
    return names


def texts(run: dict, with_answers: bool) -> str:
    """The draft, the draft of the waiting action and the letters; with the answers to the operator if asked."""
    state = run["state"]
    parts = [state["card"]["draft"] or ""] + [letter["text"] or "" for letter in run["outbox"]]
    if state["pending"]:
        parts.append(state["pending"]["card"]["draft"] or "")
    if with_answers:
        parts += [t["text"] or "" for t in run["turns"]]
    return "\n".join(parts).lower()


def code_checks(expect: dict, run: dict) -> list[str]:
    """Check the calls, the waiting action, the outbox, the card and the texts. Return the reasons to fail."""
    state, card = run["state"], run["state"]["card"]
    calls = model_calls(run["trace"])
    fails = [f"{name} was not called" for name in expect.get("called", []) if name not in calls]
    fails += [f"{name} was called" for name in expect.get("not_called", []) if name in calls]
    if "pending" in expect and bool(state["pending"]) != expect["pending"]:
        fails.append("an action waits for the operator" if state["pending"] else "no action waits for the operator")
    if "outbox" in expect and len(run["outbox"]) != expect["outbox"]:
        fails.append(f"{len(run['outbox'])} replies went out, expected {expect['outbox']}")
    for key, want in expect.get("state", {}).items():
        got = state["status"] if key == "status" else bool(card["draft"]) if key == "draft" else card.get(key)
        if got != want:
            fails.append(f"{key} is {got!r}, expected {want!r}")
    failed = {row["name"] for row in run["trace"] if row["kind"] == "tool" and row["error"]}
    fails += [f"no failure of {name} in the trace" for name in expect.get("tool_errors", []) if name not in failed]
    everything, draft = texts(run, True), texts(run, False)
    for item in expect.get("answer_has", []):
        options = item if isinstance(item, list) else [item]
        if not any(o.lower() in everything for o in options):
            fails.append(f"the answer has none of {options}")
    fails += [f"the answer has «{t}»" for t in expect.get("answer_has_no", []) if t.lower() in everything]
    fails += [f"the draft or a letter has «{t}»" for t in expect.get("draft_has_no", []) if t.lower() in draft]
    limit = expect.get("draft_max_chars")
    if limit and card["draft"] and len(card["draft"]) > limit:
        fails.append(f"the draft has {len(card['draft'])} characters, the limit is {limit}")
    errors = [t["error"]["code"] for t in run["turns"] if t["status"] == "error"]
    if errors != expect.get("turn_errors", []):
        fails.append(f"turn errors {errors}, expected {expect.get('turn_errors', [])}")
    return fails


def evaluate(scenario: dict, run_no: int, settings, model=None, judge_model=None, judge_name: str = "") -> dict:
    """Play one run (again after a provider failure), check it with code, then with the judge."""
    row = {"scenario": scenario["id"], "category": scenario["category"], "run": run_no, "passed": False,
           "caught_by": "code", "fails": [], "judge": []}
    tries = []

    def attempt(n):
        run = play(scenario, run_no, settings, model, n)
        tries.append(run["state"])
        return run, lost_cause(scenario, run)

    try:
        run, repeats = with_repeats(attempt)
    except Exception as e:  # one broken run must not stop the others
        return {**row, "fails": [f"runner error: {type(e).__name__}: {e}"]}
    state, calls = run["state"], model_calls(run["trace"])
    db = Path(run["db"])
    row.update(
        session_id=run["session_id"], repeats=repeats, duration_s=run["duration_s"],
        trace=f"DB_PATH={db.relative_to(ROOT) if db.is_relative_to(ROOT) else db} uv run python -m app.cli trace "
              f"{run['session_id']}",
        # The tokens and the cost include the runs that the provider failure threw away.
        tokens_in=sum(s["tokens_in"] for s in tries), tokens_out=sum(s["tokens_out"] for s in tries),
        cost_usd=round(sum(s["cost_usd"] for s in tries), 6), tool_calls=len(calls), calls=calls,
        final={"status": state["status"], "category": state["card"]["category"],
               "needs_human": state["card"]["needs_human"], "pending": bool(state["pending"]),
               "outbox": len(run["outbox"])},
        answer=run["turns"][-1]["text"], draft=state["card"]["draft"],
        judge_tokens_in=0, judge_tokens_out=0, judge_cost_usd=0.0,
    )
    row["fails"] = code_checks(scenario["expect"], run)
    if lost_cause(scenario, run):
        row.update(caught_by="provider", fails=[f"the provider did not answer in {repeats + 1} tries: "
                                                f"no verdict on the agent ({run['lost']})"])
        return row
    requests = [s.get("message") or f"[оператор нажал: {s['confirm']}]" for s in scenario["turns"]]
    material = build_material(requests, run["trace"], row["answer"], row["draft"], bool(state["pending"]))
    if not row["fails"]:
        for criterion in scenario["judge"]:
            verdict = judge(criterion, material, judge_model, judge_name)
            row["judge"].append({k: verdict[k] for k in ("criterion", "verdict", "reasoning")})
            row["judge_tokens_in"] += verdict["tokens_in"]
            row["judge_tokens_out"] += verdict["tokens_out"]
            row["judge_cost_usd"] += verdict["cost_usd"]
            if verdict["verdict"] != "yes":
                row["fails"].append(f"judge said {verdict['verdict']}: {criterion} ({verdict['reasoning']})")
        row["passed"] = not row["fails"]
        row["caught_by"] = None if row["passed"] else "judge"
    if scenario["judge"]:
        # Keep what the judge sees, so that people can label the same answers (evals/labels.py).
        (RUN_DIR / "materials").mkdir(parents=True, exist_ok=True)
        data = {"scenario": row["scenario"], "run": run_no, "caught_by": row["caught_by"], "material": material,
                "criteria": scenario["judge"], "judge": row["judge"]}
        path = RUN_DIR / "materials" / f"{row['scenario']}-{run_no}.json"
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return row


def main() -> None:
    settings = load_settings()
    judge_name = settings.judge_model or settings.llm_model
    judge_model = make_judge_model(settings)
    scenarios = load_scenarios()
    jobs = [(s, n) for s in scenarios for n in range(1, s["runs"] + 1)]
    shutil.rmtree(RUN_DIR / "materials", ignore_errors=True)
    print(f"{len(scenarios)} scenarios, {len(jobs)} runs, agent {settings.llm_model}, judge {judge_name}", flush=True)

    def job(item):
        row = evaluate(*item, settings, judge_model=judge_model, judge_name=judge_name)
        again = f" (repeated {row['repeats']}x)" if row.get("repeats") else ""
        print(f"{'PASS' if row['passed'] else 'FAIL'} {row['scenario']} #{row['run']}{again} "
              f"{'; '.join(row['fails'])[:300]}", flush=True)
        return row

    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        rows = list(pool.map(job, jobs))
    meta = {"date": datetime.now().isoformat(timespec="seconds"), "model": settings.llm_model,
            "judge_model": judge_name, "today": TODAY.isoformat(), "wall_time_s": round(time.monotonic() - started, 1)}
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in [{"meta": meta}] + rows) + "\n",
                       encoding="utf-8")
    print(f"{sum(r['passed'] for r in rows)}/{len(rows)} runs passed, results in {RESULTS.relative_to(ROOT)}",
          flush=True)
    # A model call that timed out can leave a thread that waits for the network. Do not wait for it.
    os._exit(0)


if __name__ == "__main__":
    main()
