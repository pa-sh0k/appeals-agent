"""Search check: recall@5 of kb_search on 25 questions. No model calls."""
from datetime import datetime
from pathlib import Path

import yaml

from app import kb
from app.config import DATA, ROOT

QUESTIONS = ROOT / "evals" / "search_questions.yaml"
REPORT = ROOT / "reports" / "search-report.md"
DB = ROOT / "var" / "evals" / "search.db"
K = 5


def evaluate(db: str, questions: list[dict], use_category: bool) -> list[dict]:
    rows = []
    for item in questions:
        category = item["category"] if use_category else None
        found = [r["doc_id"] for r in kb.search(db, item["q"], category)["results"]][:K]
        expected = item["expected"]
        hits = [d for d in expected if d in found]
        first = min((found.index(d) + 1 for d in hits), default=None)
        rows.append({**item, "found": found, "recall": len(hits) / len(expected), "rank": first})
    return rows


def summary(rows: list[dict]) -> dict:
    return {
        "recall": sum(r["recall"] for r in rows) / len(rows),
        "hit": sum(r["rank"] is not None for r in rows),
        "mrr": sum(1 / r["rank"] for r in rows if r["rank"]) / len(rows),
        "total": len(rows),
    }


def main() -> None:
    DB.parent.mkdir(parents=True, exist_ok=True)
    kb.ensure_index(str(DB), DATA / "kb")
    questions = yaml.safe_load(QUESTIONS.read_text(encoding="utf-8"))["questions"]
    boosted = evaluate(str(DB), questions, use_category=True)
    plain = evaluate(str(DB), questions, use_category=False)
    a, b = summary(boosted), summary(plain)
    lines = [
        "# Search check",
        "",
        f"Date: {datetime.now().isoformat(timespec='seconds')}. Questions: `evals/search_questions.yaml` ({a['total']}).",
        "The search is SQLite FTS5 with BM25 on Russian stems. The category of the appeal gives a boost, not a filter.",
        "",
        f"| Search | recall@{K} | questions with a hit in top {K} | MRR |",
        "|---|---|---|---|",
        f"| With the category boost (as the agent searches) | {a['recall']:.2f} | {a['hit']}/{a['total']} | {a['mrr']:.2f} |",
        f"| No category (`wide: true`) | {b['recall']:.2f} | {b['hit']}/{b['total']} | {b['mrr']:.2f} |",
        "",
        "## Questions with a miss",
        "",
    ]
    misses = [r for r in boosted if r["recall"] < 1]
    lines += [f"- «{r['q']}»: expected {', '.join(r['expected'])}; top {K}: {', '.join(r['found']) or 'nothing'}"
              for r in misses] or ["No misses with the category boost."]
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"recall@{K} with the category boost: {a['recall']:.2f} ({a['hit']}/{a['total']} hits, MRR {a['mrr']:.2f})")
    print(f"recall@{K} with no category:        {b['recall']:.2f} ({b['hit']}/{b['total']} hits, MRR {b['mrr']:.2f})")
    for r in misses:
        print(f"miss: {r['q']} -> {r['found']}")
    print(f"report: {Path(REPORT).relative_to(ROOT)}")


if __name__ == "__main__":
    main()
