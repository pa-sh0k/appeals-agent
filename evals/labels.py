"""The judge against people. `make labels` prints how often the judge agrees with the labels in evals/labels.csv.
`uv run python -m evals.labels --write` makes the file again from the last `make evals`, with empty human columns."""
import csv
import json
import sys
from pathlib import Path

from app.config import ROOT, load_settings
from evals.judge import judge, make_judge_model
from evals.run import RUN_DIR

LABELS = ROOT / "evals" / "labels.csv"
COUNT = 20
COLUMNS = ["id", "source", "scenario", "run", "criterion", "request", "tool_data", "answer",
           "judge_verdict", "judge_reasoning", "human_1", "human_2"]


def read(path=LABELS) -> list[dict]:
    if not Path(path).exists():
        return []
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def norm(value: str) -> str | None:
    value = (value or "").strip().lower()
    return "yes" if value in ("yes", "да") else "no" if value in ("no", "нет") else None


def agreement_line(path=LABELS) -> str:
    rows = read(path)
    filled = [h for h in ("human_1", "human_2") if any(norm(r[h]) for r in rows)]
    if not filled:
        return (f"The judge is not checked against people yet: `evals/labels.csv` has {len(rows)} answers, "
                "and the columns human_1 and human_2 are empty.")
    parts = []
    for human in filled:
        pairs = [(norm(r["judge_verdict"]), norm(r[human])) for r in rows if norm(r[human])]
        parts.append(f"the judge agrees with {human} in {sum(j == h for j, h in pairs)} of {len(pairs)}, "
                     f"and it said yes to {sum(j == 'yes' and h == 'no' for j, h in pairs)} answers "
                     f"that {human} labelled no")
    if len(filled) == 2:
        pairs = [(norm(r["human_1"]), norm(r["human_2"])) for r in rows if norm(r["human_1"]) and norm(r["human_2"])]
        parts.append(f"the two people agree in {sum(a == b for a, b in pairs)} of {len(pairs)}")
    return "Judge against people: " + "; ".join(parts) + "."


def pick(materials: list[dict], judge_late, count: int = COUNT) -> list[dict]:
    """Each verdict that is not yes; each run that a code check failed, judged now; then yes verdicts,
    one criterion at a time."""
    verdicts = [{**v, "item": m} for m in materials for v in m["judge"]]
    chosen = [v for v in verdicts if v["verdict"] != "yes"]
    for m in materials:
        if m["caught_by"] == "code":
            chosen += [{**judge_late(c, m["material"]), "item": m, "late": True} for c in m["criteria"]]
    by_criterion = {}
    for v in verdicts:
        if v["verdict"] == "yes":
            by_criterion.setdefault(v["criterion"], []).append(v)
    while len(chosen) < count and any(by_criterion.values()):
        for queue in by_criterion.values():
            if queue and len(chosen) < count:
                chosen.append(queue.pop(0))
    return chosen


def row(n: int, v: dict, source: str) -> dict:
    m = v["item"]["material"]
    return {"id": n, "source": source, "scenario": v["item"]["scenario"], "run": v["item"]["run"],
            "criterion": v["criterion"], "request": m["request"], "tool_data": m["tool_data"], "answer": m["answer"],
            "judge_verdict": v["verdict"], "judge_reasoning": v["reasoning"], "human_1": "", "human_2": ""}


def write(rows: list[dict], path=LABELS) -> None:
    if any(norm(r["human_1"]) or norm(r["human_2"]) for r in read(path)):
        sys.exit(f"{path} has labels of people. Do not write over them.")
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    if "--write" in sys.argv:
        settings = load_settings()
        model, name = make_judge_model(settings), settings.judge_model or settings.llm_model
        materials = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((RUN_DIR / "materials").glob("*.json"))]
        chosen = pick(materials, lambda criterion, material: judge(criterion, material, model, name))
        write([row(n, v, "last eval run, a code check failed" if v.get("late") else "last eval run")
               for n, v in enumerate(chosen, 1)])
        print(f"{len(chosen)} answers in {LABELS.relative_to(ROOT)}. Two people fill human_1 and human_2 "
              "with yes or no, each without the other and without the judge verdict.")
        return
    print(agreement_line())


if __name__ == "__main__":
    main()
