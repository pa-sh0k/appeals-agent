"""Судья и люди. `make labels` печатает, как часто судья согласен с разметкой людей в evals/labels.csv.
`uv run python -m evals.labels --write` заново собирает файл из последнего `make evals`, колонки людей пустые."""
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
        return (f"С ручной разметкой судья пока не сверен: в `evals/labels.csv` ответов — {len(rows)}, "
                "колонки human_1 и human_2 пустые.")
    parts = []
    for human in filled:
        pairs = [(norm(r["judge_verdict"]), norm(r[human])) for r in rows if norm(r[human])]
        parts.append(f"с {human} судья согласен в {sum(j == h for j, h in pairs)} из {len(pairs)}, "
                     f"а ответов, которые {human} оценил как no, судья пропустил "
                     f"{sum(j == 'yes' and h == 'no' for j, h in pairs)}")
    if len(filled) == 2:
        pairs = [(norm(r["human_1"]), norm(r["human_2"])) for r in rows if norm(r["human_1"]) and norm(r["human_2"])]
        parts.append(f"оценки двух человек совпадают в {sum(a == b for a, b in pairs)} из {len(pairs)}")
    return "Судья и люди: " + "; ".join(parts) + "."


def pick(materials: list[dict], judge_late, count: int = COUNT) -> list[dict]:
    """Все вердикты, кроме yes; все прогоны, не прошедшие проверку кодом, — их судья оценивает сейчас;
    затем вердикты yes, по одному на критерий за круг."""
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
