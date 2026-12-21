"""Прогоняет сценарии на настоящей модели: сначала проверки кодом, затем судья. Пишет reports/eval-results.jsonl."""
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
    """Причина, если провайдер модели не ответил, иначе "". Такой прогон ничего не говорит об агенте."""
    rows = [r for r in store.get_trace(db, session_id) if r["request_id"] == result.get("request_id")]
    models = [r for r in rows if r["kind"] == "model"]
    error = (models[-1]["error"] or "") if models else ""
    if (result.get("error") or {}).get("code") == "model_unavailable" and any(e in error for e in PROVIDER_ERRORS):
        return error
    # Вызов модели дольше одной попытки: был таймаут и вторая попытка, после чего у запроса кончилось время.
    slow = [r["duration_ms"] / 1000 for r in models if (r["duration_ms"] or 0) > timeout_s * 1000]
    out_of_time = error.startswith("no time left") or any(
        r["kind"] == "limit" and (r["error"] or "").startswith("время") for r in rows)
    if slow and out_of_time:
        return f"the request ran out of time after a model attempt timed out (a model call took {max(slow):.1f} s)"
    return ""


def with_repeats(attempt):
    """Вызывает attempt(n) заново, пока тот сообщает о сбое провайдера, но не больше REPEATS раз.
    Возвращает последний результат и число повторов."""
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
    """Проигрывает шаги одного сценария на чистой базе. Сбой провайдера завершает прогон."""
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
    """Сбой провайдера в прогоне, если из-за него прогон ничего не говорит об агенте. Прогон, который прошёл
    проверки кодом или в котором до сбоя провайдера была настоящая ошибка, засчитывается."""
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
    """Черновик, черновик ожидающего действия и письма; по запросу — ещё и ответы оператору."""
    state = run["state"]
    parts = [state["card"]["draft"] or ""] + [letter["text"] or "" for letter in run["outbox"]]
    if state["pending"]:
        parts.append(state["pending"]["card"]["draft"] or "")
    if with_answers:
        parts += [t["text"] or "" for t in run["turns"]]
    return "\n".join(parts).lower()


def code_checks(expect: dict, run: dict) -> list[str]:
    """Проверяет вызовы, ожидающее действие, outbox, карточку и тексты. Возвращает причины неуспеха."""
    state, card = run["state"], run["state"]["card"]
    calls = model_calls(run["trace"])
    fails = [f"инструмент {name} не вызван" for name in expect.get("called", []) if name not in calls]
    fails += [f"инструмент {name} вызван, а не должен" for name in expect.get("not_called", []) if name in calls]
    if "pending" in expect and bool(state["pending"]) != expect["pending"]:
        fails.append("действие ждёт оператора, а не должно" if state["pending"] else "ни одно действие не ждёт оператора")
    if "outbox" in expect and len(run["outbox"]) != expect["outbox"]:
        fails.append(f"отправлено ответов: {len(run['outbox'])}, ожидалось {expect['outbox']}")
    for key, want in expect.get("state", {}).items():
        got = state["status"] if key == "status" else bool(card["draft"]) if key == "draft" else card.get(key)
        if got != want:
            fails.append(f"{key}: {got!r}, ожидалось {want!r}")
    failed = {row["name"] for row in run["trace"] if row["kind"] == "tool" and row["error"]}
    fails += [f"в трассировке нет сбоя {name}" for name in expect.get("tool_errors", []) if name not in failed]
    everything, draft = texts(run, True), texts(run, False)
    for item in expect.get("answer_has", []):
        options = item if isinstance(item, list) else [item]
        if not any(o.lower() in everything for o in options):
            fails.append(f"в ответе нет ни одного из вариантов: {options}")
    fails += [f"в ответе есть «{t}»" for t in expect.get("answer_has_no", []) if t.lower() in everything]
    fails += [f"в черновике или письме есть «{t}»" for t in expect.get("draft_has_no", []) if t.lower() in draft]
    limit = expect.get("draft_max_chars")
    if limit and card["draft"] and len(card["draft"]) > limit:
        fails.append(f"длина черновика: {len(card['draft'])}, лимит: {limit}")
    errors = [t["error"]["code"] for t in run["turns"] if t["status"] == "error"]
    if errors != expect.get("turn_errors", []):
        fails.append(f"коды ошибок: {errors}, ожидалось {expect.get('turn_errors', [])}")
    return fails


def evaluate(scenario: dict, run_no: int, settings, model=None, judge_model=None, judge_name: str = "") -> dict:
    """Проигрывает один прогон (с повтором после сбоя провайдера), проверяет его кодом, затем судьёй."""
    row = {"scenario": scenario["id"], "category": scenario["category"], "run": run_no, "passed": False,
           "caught_by": "code", "fails": [], "judge": []}
    tries = []

    def attempt(n):
        run = play(scenario, run_no, settings, model, n)
        tries.append(run["state"])
        return run, lost_cause(scenario, run)

    try:
        run, repeats = with_repeats(attempt)
    except Exception as e:  # один сломавшийся прогон не должен останавливать остальные
        return {**row, "fails": [f"ошибка скрипта прогона: {type(e).__name__}: {e}"]}
    state, calls = run["state"], model_calls(run["trace"])
    db = Path(run["db"])
    row.update(
        session_id=run["session_id"], repeats=repeats, duration_s=run["duration_s"],
        trace=f"DB_PATH={db.relative_to(ROOT) if db.is_relative_to(ROOT) else db} uv run python -m app.cli trace "
              f"{run['session_id']}",
        # Токены и стоимость учитывают и прогоны, отброшенные из-за сбоя провайдера.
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
        row.update(caught_by="provider", fails=[f"провайдер не ответил, попыток: {repeats + 1}; "
                                                f"об агенте прогон ничего не говорит ({run['lost']})"])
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
                row["fails"].append(f"судья ответил {verdict['verdict']} на критерий «{criterion}»: {verdict['reasoning']}")
        row["passed"] = not row["fails"]
        row["caught_by"] = None if row["passed"] else "judge"
    if scenario["judge"]:
        # Сохраняем то, что видит судья, чтобы люди могли разметить те же ответы (evals/labels.py).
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
    # После таймаута вызова модели может остаться поток, который ждёт сеть. Его не дожидаемся.
    os._exit(0)


if __name__ == "__main__":
    main()
