"""Print how often the judge agrees with the human labels in evals/labels.csv."""
import csv
import sys
from pathlib import Path

from app.config import ROOT

LABELS = ROOT / "evals" / "labels.csv"
YES = {"yes", "y", "да", "1", "pass"}
NO = {"no", "n", "нет", "0", "fail"}


def norm(value: str) -> str | None:
    value = (value or "").strip().lower()
    return "yes" if value in YES else "no" if value in NO else None


def read(path=LABELS) -> list[dict]:
    if not Path(path).exists():
        return []
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def compare(rows: list[dict], a: str, b: str) -> dict:
    pairs = [(norm(r[a]), norm(r[b]), r) for r in rows]
    pairs = [(x, y, r) for x, y, r in pairs if x and y]
    return {
        "total": len(pairs), "same": sum(x == y for x, y, _ in pairs),
        "yes_no": sum(x == "yes" and y == "no" for x, y, _ in pairs),
        "differ": [r for x, y, r in pairs if x != y],
    }


def agreement_line(path=LABELS) -> str:
    rows = read(path)
    if not rows:
        return "The judge is not checked against human labels yet: run `make labels` first."
    filled = [h for h in ("human_1", "human_2") if any(norm(r[h]) for r in rows)]
    if not filled:
        return (f"The judge is not checked against human labels yet: `evals/labels.csv` has {len(rows)} answers "
                "and waits for two people to label them (`make labels-agreement` prints the result).")
    parts = []
    for human in filled:
        c = compare(rows, "judge_verdict", human)
        parts.append(f"the judge agreed with {human} in {c['same']} of {c['total']} "
                     f"(judge yes and person no: {c['yes_no']})")
    if len(filled) == 2:
        c = compare(rows, "human_1", "human_2")
        parts.append(f"the two people agreed in {c['same']} of {c['total']}")
    return "Judge validation: " + "; ".join(parts) + "."


def main() -> None:
    rows = read()
    print(agreement_line())
    if not rows or not all(norm(r["human_1"]) and norm(r["human_2"]) for r in rows):
        print("Fill the columns human_1 and human_2 in evals/labels.csv with yes or no for each row.")
        sys.exit(1)
    for human in ("human_1", "human_2"):
        for r in compare(rows, "judge_verdict", human)["differ"]:
            print(f"- row {r['id']} ({r['scenario']} run {r['run']}): judge {r['judge_verdict']}, "
                  f"{human} {r[human]}: {r['criterion']}")


if __name__ == "__main__":
    main()
