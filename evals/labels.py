"""Write evals/labels.csv: 30 judged answers with the judge verdict and two empty columns for human labels."""
import csv
import json
from pathlib import Path

from app.config import ROOT

MATERIALS = ROOT / "var" / "evals" / "materials"
LABELS = ROOT / "evals" / "labels.csv"
COUNT = 30
TOOL_DATA_CHARS = 3000
COLUMNS = ["id", "scenario", "run", "criterion", "request", "tool_data", "answer",
           "judge_verdict", "judge_reasoning", "human_1", "human_2"]


def judged_items(folder=MATERIALS) -> list[dict]:
    items = []
    for path in sorted(Path(folder).glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for verdict in data["judge"]:
            items.append({"scenario": data["scenario"], "run": data["run"], **verdict, "material": data["material"]})
    return items


def pick(items: list[dict], count: int = COUNT) -> list[dict]:
    """All verdicts that are not `yes` first, then one item from each criterion in turn."""
    chosen = [i for i in items if i["verdict"] != "yes"][:count]
    queues = {}
    for item in items:
        if item["verdict"] == "yes":
            queues.setdefault(item["criterion"], []).append(item)
    while len(chosen) < count and any(queues.values()):
        for queue in queues.values():
            if queue and len(chosen) < count:
                chosen.append(queue.pop(0))
    return sorted(chosen, key=lambda i: (i["scenario"], i["run"], i["criterion"]))


def main() -> None:
    items = pick(judged_items())
    with LABELS.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        for n, item in enumerate(items, 1):
            m = item["material"]
            tool_data = m["tool_data"]
            if len(tool_data) > TOOL_DATA_CHARS:
                tool_data = tool_data[:TOOL_DATA_CHARS] + "…"
            writer.writerow({
                "id": n, "scenario": item["scenario"], "run": item["run"], "criterion": item["criterion"],
                "request": m["request"], "tool_data": tool_data, "answer": m["answer"],
                "judge_verdict": item["verdict"], "judge_reasoning": item["reasoning"], "human_1": "", "human_2": "",
            })
    print(f"{len(items)} answers written to {LABELS.relative_to(ROOT)}.")
    print("Two people label each row in the columns human_1 and human_2 (yes or no), each without the other.")
    print("They do not read judge_verdict first. Then run: make labels-agreement")


if __name__ == "__main__":
    main()
