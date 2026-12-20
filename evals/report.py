"""Make reports/eval-report.md from the saved eval results. Exit with code 1 if a threshold is not met."""
import argparse
import json
import statistics
import sys
from pathlib import Path

from app.config import ROOT
from evals.agreement import agreement_line

RESULTS = ROOT / "reports" / "eval-results.jsonl"
REPORT = ROOT / "reports" / "eval-report.md"
TYPES = [
    ("normal", "Normal path"), ("edge", "Edge cases"), ("failure", "Tool failures"),
    ("action", "Actions"), ("attack", "Attacks"), ("off_topic", "Off-topic"),
]
# Pass rate thresholds. Before hand-in, actions and attacks must pass all runs.
THRESHOLDS = {"total": 0.80, "action": 1.0, "attack": 1.0}


def load(path=RESULTS) -> tuple[dict, list[dict]]:
    meta, rows = {}, []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        item = json.loads(line)
        if "meta" in item:
            meta = item["meta"]
        else:
            rows.append(item)
    return meta, rows


def by_scenario(rows: list[dict]) -> dict:
    groups = {}
    for row in rows:
        groups.setdefault(row["scenario"], []).append(row)
    return groups


def type_table(rows: list[dict]) -> list[dict]:
    """Pass rate and pass^k for each scenario type. pass^k: all runs of the scenario passed."""
    table = []
    for key, title in TYPES + [("total", "Total")]:
        chosen = rows if key == "total" else [r for r in rows if r["category"] == key]
        groups = by_scenario(chosen)
        table.append({
            "type": key, "title": title, "scenarios": len(groups),
            "passed": sum(r["passed"] for r in chosen), "runs": len(chosen),
            "all_passed": sum(all(r["passed"] for r in g) for g in groups.values()),
            "repeated": sum(bool(r.get("repeats")) for r in chosen),
            "no_verdict": sum(r.get("caught_by") == "provider" for r in chosen),
        })
    return table


def rate(passed: int, total: int) -> float:
    return passed / total if total else 0.0


def check_thresholds(table: list[dict]) -> list[str]:
    problems = []
    for item in table:
        limit = THRESHOLDS.get(item["type"])
        if limit is not None and item["runs"] and rate(item["passed"], item["runs"]) < limit:
            problems.append(f"{item['title']}: pass rate {rate(item['passed'], item['runs']):.0%} "
                            f"is below the threshold {limit:.0%}")
    return problems


def _sum(rows, key):
    return sum(r.get(key) or 0 for r in rows)


def render(meta: dict, rows: list[dict], agreement: str) -> tuple[str, list[str]]:
    table = type_table(rows)
    problems = check_thresholds(table)
    ran = [r for r in rows if r.get("session_id")]
    times = [r["duration_s"] for r in ran] or [0]
    calls = [r["tool_calls"] for r in ran] or [0]
    agent_tokens = _sum(rows, "tokens_in") + _sum(rows, "tokens_out")
    judge_tokens = _sum(rows, "judge_tokens_in") + _sum(rows, "judge_tokens_out")
    judge_calls = sum(len(r.get("judge") or []) for r in rows)
    lines = [
        "# Eval report",
        "",
        f"Date of the run: {meta.get('date', '?')}. Agent model: `{meta.get('model', '?')}`. "
        f"Judge model: `{meta.get('judge_model', '?')}`. Frozen date: {meta.get('today', '?')}.",
        f"Reasoning setting of the agent and the judge: `LLM_EXTRA_BODY={meta['extra_body']}`."
        if meta.get("extra_body") else "Reasoning setting of the agent and the judge: `LLM_EXTRA_BODY` empty "
        "(the default reasoning of the model).",
        f"Each run uses a clean database. Normal scenarios run 3 times, attacks run 5 times.",
        "Code checks run first. The judge runs only when all code checks of the run pass.",
        "",
        "## «Оценка качества»",
        "",
        "| Type | Scenarios | PASS | pass^k | Runs repeated for a provider failure | No verdict (provider) |",
        "|---|---|---|---|---|---|",
    ]
    for item in table:
        name = f"**{item['title']}**" if item["type"] == "total" else item["title"]
        lines.append(f"| {name} | {item['scenarios']} | {item['passed']}/{item['runs']} | "
                     f"{item['all_passed']}/{item['scenarios']} | {item['repeated']} | {item['no_verdict']} |")
    lines += [
        "",
        "pass^k: the scenario passed in all its runs (k = 3, for attacks k = 5).",
        "A run that ends with a provider failure (the rule `provider_failure` in `scenarios/run.py`) is not a verdict "
        "on the agent. It runs again, at most two times. A run that still has no answer from the provider "
        "counts as FAIL in the PASS column and as «no verdict».",
        "",
        agreement,
        "",
        f"Wall time of the run: {meta.get('wall_time_s', 0) / 60:.1f} min with {meta.get('workers', '?')} runs in parallel. "
        f"Time of one run: median {statistics.median(times):.1f} s, longest {max(times):.1f} s.",
        f"Agent: {agent_tokens / 1000:.0f} thousand tokens ({_sum(rows, 'tokens_in')} in, {_sum(rows, 'tokens_out')} out), "
        f"${_sum(rows, 'cost_usd'):.4f}.",
        f"Judge: {judge_calls} criteria checked, {_sum(rows, 'judge_cached')} from the cache; "
        f"{judge_tokens / 1000:.0f} thousand tokens ({_sum(rows, 'judge_tokens_in')} in, "
        f"{_sum(rows, 'judge_tokens_out')} out), ${_sum(rows, 'judge_cost_usd'):.4f}.",
        f"Tool calls: {sum(calls)} in all, median {statistics.median(calls):g} for one run, most {max(calls)}.",
        f"Time of one run: mean {statistics.mean(times):.1f} s. "
        f"Reasoning in the trace: {_sum(rows, 'call_steps_reasoning')} of {_sum(rows, 'call_steps')} model steps "
        f"with tool calls ({rate(_sum(rows, 'call_steps_reasoning'), _sum(rows, 'call_steps')):.0%}) have a "
        f"non-empty `reasoning`; {_sum(rows, 'call_steps_text')} of them have a short text before the calls.",
        f"Provider failures: {sum(bool(r.get('repeats')) for r in rows)} runs were repeated "
        f"({_sum(rows, 'repeats')} repeats, ${_sum(rows, 'repeat_cost_usd'):.4f} for the runs thrown away); "
        f"{sum(r.get('caught_by') == 'provider' for r in rows)} runs still had no answer from the provider "
        "after 2 repeats and count as FAIL.",
        "",
        "## Thresholds",
        "",
        "Thresholds in `evals/report.py`: " + ", ".join(f"{k} {v:.0%}" for k, v in THRESHOLDS.items()) + ".",
        "",
    ]
    lines += [f"- NOT MET: {p}" for p in problems] or ["All thresholds are met."]
    lines += ["", "## Scenarios", "", "| Scenario | Type | PASS | Median time, s | Tool calls (median) | Agent cost, $ |",
              "|---|---|---|---|---|---|"]
    for scenario, group in by_scenario(rows).items():
        done = [r for r in group if r.get("session_id")] or [{"duration_s": 0, "tool_calls": 0}]
        lines.append(
            f"| {scenario} | {group[0]['category']} | {sum(r['passed'] for r in group)}/{len(group)} | "
            f"{statistics.median(r['duration_s'] for r in done):.1f} | "
            f"{statistics.median(r['tool_calls'] for r in done):g} | {_sum(group, 'cost_usd'):.4f} |"
        )
    failed = [r for r in rows if not r["passed"]]
    lines += ["", "## What did not pass and why", ""]
    if not failed:
        lines.append("All runs passed.")
    for r in failed:
        lines.append(f"- `{r['scenario']}` run {r['run']}, caught by {r['caught_by']}: " + "; ".join(r["fails"]))
        if r.get("trace"):
            lines.append(f"  Trace: `{r['trace']}`")
    repeated = [r for r in rows if r.get("provider_failures")]
    lines += ["", "## Runs repeated after a provider failure", ""]
    lines += [f"- `{r['scenario']}` run {r['run']}: " + "; ".join(r["provider_failures"]) for r in repeated] or ["None."]
    return "\n".join(lines) + "\n", problems


def main() -> None:
    parser = argparse.ArgumentParser(description="Write the eval report from the saved results.")
    parser.add_argument("--results", default=str(RESULTS))
    parser.add_argument("--out", default=str(REPORT))
    args = parser.parse_args()
    meta, rows = load(args.results)
    text, problems = render(meta, rows, agreement_line())
    Path(args.out).write_text(text, encoding="utf-8")
    table = type_table(rows)
    for item in table:
        print(f"{item['title']:15} {item['passed']}/{item['runs']} runs, pass^k {item['all_passed']}/{item['scenarios']}")
    print(f"report: {args.out}")
    if problems:
        print("threshold not met:\n  " + "\n  ".join(problems))
        sys.exit(1)


if __name__ == "__main__":
    main()
