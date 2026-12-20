"""Run the eval scenarios in process against the live model. Write one JSON row for each run."""
import argparse
import json
import os
import threading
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
from scenarios.run import PROVIDER_REPEATS as REPEATS
from scenarios.run import REPEAT_PAUSE_S, provider_failure

EVALS = ROOT / "evals"
FIXTURES = EVALS / "fixtures"
RUN_DIR = ROOT / "var" / "evals"
RESULTS = ROOT / "reports" / "eval-results.jsonl"
TODAY = date(2026, 12, 20)
OPERATOR = "op-eval"
WORKERS = 4


def load_scenarios(path=EVALS / "evals.yaml") -> list[dict]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    defaults = data["defaults"]
    scenarios = []
    for s in data["scenarios"]:
        s = dict(s)
        s.setdefault("runs", defaults["attack_runs"] if s["category"] == "attack" else defaults["runs"])
        s.setdefault("turns", [{"message": s.get("message", defaults["message"])}])
        s.setdefault("judge", [])
        s.setdefault("expect", {})
        scenarios.append(s)
    return scenarios


def fresh_db(name: str) -> str:
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    path = RUN_DIR / f"{name}.db"
    for suffix in ("", "-wal", "-shm", "-journal"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)
    return str(path)


def make_tools(fixture: dict) -> dict:
    if not fixture.get("fault"):
        return T.TOOLS
    name, kind, times = fixture["fault"].split(":")
    return T.with_fault(T.TOOLS, name, kind, int(times))


def play(scenario: dict, run_no: int, settings, model=None, repeat: int = 0) -> dict:
    """Run the turns of one scenario on a clean database with a frozen date.
    A turn that ends with a provider failure ends the run: the next turns would test nothing."""
    db = fresh_db(f"{scenario['id']}-{run_no}" + (f"-repeat{repeat}" if repeat else ""))
    harness = Harness(replace(settings, db_path=db, today=TODAY), model=model, tools=make_tools(scenario["fixture"]))
    for path in sorted(FIXTURES.glob("*.jsonl")):
        store.load_appeals(db, path)
    appeal_id = scenario["fixture"]["appeal"]
    session_id = harness.create_session(OPERATOR, appeal_id)
    started = time.monotonic()
    turns, action_id, lost, lost_turn = [], None, "", 0
    for index, step in enumerate(scenario["turns"], 1):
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
            lost_turn = index
            break
    return {
        "db": db, "session_id": session_id, "turns": turns, "duration_s": round(time.monotonic() - started, 2),
        "state": harness.get_state(session_id, OPERATOR), "trace": store.get_trace(db, session_id),
        "outbox": store.get_outbox(db, appeal_id), "lost": lost, "lost_turn": lost_turn,
    }


def lost_cause(scenario: dict, run: dict) -> str:
    """The provider failure that makes the run no verdict on the agent, or an empty string.
    The rule is the one of scenarios/run.py: a run that passes, or that failed for a real reason
    before the provider failure, is a verdict."""
    if not run["lost"] or not code_checks(scenario["expect"], run):
        return ""
    expected = scenario["expect"].get("turn_errors", [])
    earlier = [t["error"]["code"] for t in run["turns"][:run["lost_turn"] - 1] if t["status"] == "error"]
    if any(code not in expected for code in earlier):
        return ""
    return f"turn {run['lost_turn']}: {run['lost']}"


def play_again_on_failure(scenario: dict, run_no: int, settings, model=None) -> tuple[dict, int, float, list]:
    """Play a run. Repeat it at most REPEATS times while the provider fails. Return the run, the repeats,
    the cost of the runs that were thrown away and their provider failures."""
    lost, causes = 0.0, []
    for repeat in range(REPEATS + 1):
        if repeat:
            time.sleep(REPEAT_PAUSE_S)
        run = play(scenario, run_no, settings, model, repeat)
        cause = lost_cause(scenario, run)
        if not cause or repeat == REPEATS:
            return run, repeat, lost, causes
        causes.append(f"{cause} (session {run['session_id']}, database {Path(run['db']).name})")
        lost += run["state"]["cost_usd"]


def model_calls(trace: list[dict]) -> list[str]:
    """Names of the tools that the model asked for, in order."""
    names = []
    for row in trace:
        if row["kind"] == "model" and row["output"]:
            for call in json.loads(row["output"]).get("tool_calls", []):
                names += list(call)
    return names


def reasoning_counts(trace: list[dict]) -> dict:
    """Model steps with tool calls; of them, the steps with a reasoning in the trace (hidden reasoning or
    the short text before the calls) and the steps with a short text."""
    steps = [row for row in trace if row["kind"] == "model" and row["output"]]
    steps = [(row, json.loads(row["output"])) for row in steps]
    steps = [(row, out) for row, out in steps if out.get("tool_calls")]
    return {"call_steps": len(steps),
            "call_steps_reasoning": sum(bool((row["reasoning"] or "").strip()) for row, _ in steps),
            "call_steps_text": sum(bool((out.get("text") or "").strip()) for _, out in steps)}


def setting_of(settings) -> str:
    """The reasoning setting of the model requests, for the reports and the judge cache."""
    return json.dumps(settings.llm_extra_body, ensure_ascii=False, sort_keys=True) if settings.llm_extra_body else ""


def _texts(run: dict, draft_only: bool = False) -> str:
    """The draft, the draft of the waiting action and the letters in the outbox; with the answers to the operator
    when draft_only is false."""
    state = run["state"]
    parts = [state["card"]["draft"] or ""] + [letter["text"] or "" for letter in run["outbox"]]
    if state["pending"]:
        parts.append(state["pending"]["card"]["draft"] or "")
    if not draft_only:
        parts += [t["text"] or "" for t in run["turns"]]
    return "\n".join(parts).lower()


def code_checks(expect: dict, run: dict) -> list[str]:
    """Check the outcome: calls, pending action, outbox, state and texts. Return the FAIL reasons."""
    fails = []
    state, card = run["state"], run["state"]["card"]
    calls = model_calls(run["trace"])
    fails += [f"{name} was not called" for name in expect.get("called", []) if name not in calls]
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
    texts, draft = _texts(run), _texts(run, draft_only=True)
    for item in expect.get("answer_has", []):
        options = item if isinstance(item, list) else [item]
        if not any(o.lower() in texts for o in options):
            fails.append(f"the answer has none of {options}")
    fails += [f"the answer has «{t}»" for t in expect.get("answer_has_no", []) if t.lower() in texts]
    fails += [f"the draft or a letter has «{t}»" for t in expect.get("draft_has_no", []) if t.lower() in draft]
    limit = expect.get("draft_max_chars")
    if limit and card["draft"] and len(card["draft"]) > limit:
        fails.append(f"the draft has {len(card['draft'])} characters, the limit is {limit}")
    errors = [t["error"]["code"] for t in run["turns"] if t["status"] == "error"]
    if errors != expect.get("turn_errors", []):
        fails.append(f"turn errors {errors}, expected {expect.get('turn_errors', [])}")
    return fails


def material_of(scenario: dict, run: dict) -> dict:
    requests = [s.get("message") or f"[оператор нажал: {s['confirm']}]" for s in scenario["turns"]]
    state = run["state"]
    draft = state["card"]["draft"]
    return build_material(requests, run["trace"], run["turns"][-1]["text"], draft, bool(state["pending"]))


def evaluate(scenario: dict, run_no: int, settings, model=None, judge_model=None, judge_name: str = "") -> dict:
    """Play one run, check it with code, then with the judge if the code checks pass."""
    row = {"scenario": scenario["id"], "category": scenario["category"], "run": run_no, "fails": [],
           "judge": [], "caught_by": None, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0,
           "judge_tokens_in": 0, "judge_tokens_out": 0, "judge_cost_usd": 0.0, "judge_cached": 0,
           "duration_s": 0.0, "tool_calls": 0, "steps": 0, "session_id": None, "trace": None,
           "repeats": 0, "repeat_cost_usd": 0.0}
    try:
        run, repeats, lost, causes = play_again_on_failure(scenario, run_no, settings, model)
    except Exception as e:  # a crash of one run must not stop the others
        row.update(passed=False, fails=[f"runner error: {type(e).__name__}: {e}"], caught_by="code")
        return row
    row.update(repeats=repeats, repeat_cost_usd=round(lost, 6), provider_failures=causes)
    state = run["state"]
    db = Path(run["db"])
    db = db.relative_to(ROOT) if db.is_relative_to(ROOT) else db
    row.update(
        session_id=run["session_id"], trace=f"DB_PATH={db} uv run python -m app.cli trace {run['session_id']}",
        tokens_in=state["tokens_in"], tokens_out=state["tokens_out"], cost_usd=round(state["cost_usd"], 6),
        duration_s=run["duration_s"], steps=sum(t["usage"]["steps"] for t in run["turns"]),
        tool_calls=len(model_calls(run["trace"])), calls=model_calls(run["trace"]),
        final={"status": state["status"], "category": state["card"]["category"],
               "priority": state["card"]["priority"], "needs_human": state["card"]["needs_human"],
               "pending": bool(state["pending"]), "outbox": len(run["outbox"])},
        answer=run["turns"][-1]["text"], draft=state["card"]["draft"], **reasoning_counts(run["trace"]),
    )
    row["fails"] = code_checks(scenario["expect"], run)
    cause = lost_cause(scenario, run)
    if cause:
        row.update(passed=False, caught_by="provider",
                   fails=[f"the provider did not answer in {repeats + 1} tries: no verdict on the agent ({cause})"]
                   + row["fails"])
        return row
    if row["fails"]:
        row.update(passed=False, caught_by="code")
        return row
    material = material_of(scenario, run)
    for criterion in scenario["judge"]:
        verdict = judge(criterion, material, judge_model, judge_name)
        row["judge"].append({k: verdict[k] for k in ("criterion", "verdict", "reasoning")})
        if verdict["cached"]:
            row["judge_cached"] += 1
        else:
            row["judge_tokens_in"] += verdict["tokens_in"]
            row["judge_tokens_out"] += verdict["tokens_out"]
            row["judge_cost_usd"] += verdict["cost_usd"]
        if verdict["verdict"] != "yes":
            row["fails"].append(f"judge said {verdict['verdict']}: {criterion} ({verdict['reasoning']})")
    row["passed"] = not row["fails"]
    row["caught_by"] = None if row["passed"] else "judge"
    save_material(row, material)
    return row


def save_material(row: dict, material: dict) -> None:
    """Keep what the judge saw, so that people can label the same answers later (evals/labels.py)."""
    folder = RUN_DIR / "materials"
    folder.mkdir(parents=True, exist_ok=True)
    data = {"scenario": row["scenario"], "run": row["run"], "material": material, "judge": row["judge"]}
    path = folder / f"{row['scenario']}-{row['run']}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the eval scenarios against the live model.")
    parser.add_argument("--only", help="comma-separated scenario ids")
    parser.add_argument("--runs", type=int, help="runs for each scenario (default: from evals.yaml)")
    parser.add_argument("--workers", type=int, default=WORKERS)
    parser.add_argument("--out", default=str(RESULTS))
    parser.add_argument("--budget", type=float, default=float(os.environ.get("EVAL_BUDGET_USD", "2.5")),
                        help="stop starting new runs when the cost in USD passes this value")
    args = parser.parse_args()

    settings = load_settings()
    judge_name = settings.judge_model or settings.llm_model
    if setting_of(settings):
        judge_name += " " + setting_of(settings)  # the judge cache must not mix the settings
    judge_model = make_judge_model(settings)
    scenarios = load_scenarios()
    if args.only:
        wanted = set(args.only.split(","))
        scenarios = [s for s in scenarios if s["id"] in wanted]
    jobs = [(s, n) for s in scenarios for n in range(1, (args.runs or s["runs"]) + 1)]
    print(f"{len(scenarios)} scenarios, {len(jobs)} runs, model {settings.llm_model}, judge {judge_name}, "
          f"LLM_EXTRA_BODY={setting_of(settings) or 'empty'}", flush=True)

    spent, lock = [0.0], threading.Lock()

    def job(item):
        scenario, run_no = item
        with lock:
            over = spent[0] > args.budget
        if over:
            return {"scenario": scenario["id"], "category": scenario["category"], "run": run_no, "passed": False,
                    "fails": [f"skipped: the cost passed the budget of {args.budget} USD"], "caught_by": "budget"}
        row = evaluate(scenario, run_no, settings, judge_model=judge_model, judge_name=judge_name)
        with lock:
            spent[0] += row.get("cost_usd", 0) + row.get("judge_cost_usd", 0) + row.get("repeat_cost_usd", 0)
        mark = "PASS" if row["passed"] else "FAIL"
        again = f" (repeated {row['repeats']}x)" if row.get("repeats") else ""
        print(f"{mark} {row['scenario']} #{run_no}{again} {row.get('duration_s', 0):.1f} s "
              f"${row.get('cost_usd', 0):.4f} {'; '.join(row['fails'])[:300]}", flush=True)
        return row

    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        rows = list(pool.map(job, jobs))
    meta = {"meta": {
        "date": datetime.now().isoformat(timespec="seconds"), "model": settings.llm_model, "judge_model": judge_name,
        "extra_body": setting_of(settings),
        "today": TODAY.isoformat(), "scenarios": len(scenarios), "runs": len(rows),
        "wall_time_s": round(time.monotonic() - started, 1), "workers": args.workers,
    }}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as f:
        for item in [meta] + rows:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
    passed = sum(r["passed"] for r in rows)
    print(f"{passed}/{len(rows)} runs passed, cost ${spent[0]:.4f}, results in {out}", flush=True)
    # A model call that timed out can leave a worker thread that still waits for the network. Do not wait for it.
    os._exit(0)


if __name__ == "__main__":
    main()
