"""Plain functions for two read-only views: the queue of appeals and the trace of a session with its cost."""
import json
import sys
from datetime import date

from . import kb, pii, store
from . import tools as T

PREVIEW_CHARS = 160
PRIORITY_ORDER = {"high": 0, "normal": 1, "low": 2, None: 3}


def _latest_states(db: str) -> dict:
    """The newest session state for each appeal."""
    with store.connect(db) as conn:
        rows = conn.execute("SELECT appeal_id, state FROM sessions ORDER BY updated, rowid").fetchall()
    return {row["appeal_id"]: json.loads(row["state"]) for row in rows}


def queue_rows(db: str, today: date | None = None) -> list[dict]:
    """One row for each appeal: the card from its newest session, or `new` if no session has started.

    Order: appeals that need a person, then by priority, then by the due date."""
    today = today or date.today()
    states = _latest_states(db)
    with store.connect(db) as conn:
        appeals = [dict(r) for r in conn.execute("SELECT * FROM appeals ORDER BY appeal_id").fetchall()]
    rows = []
    for appeal in appeals:
        author = json.loads(appeal["author"])
        state = states.get(appeal["appeal_id"])
        card = state["card"] if state else {}
        due = card.get("due_date") or T.due_date(appeal["received"], None).isoformat()
        preview = pii.mask(appeal["text"], author.get("name")).replace("\n", " ")
        category = card.get("category")
        rows.append({
            "appeal_id": appeal["appeal_id"],
            "received": appeal["received"],
            "channel": appeal["channel"],
            "preview": preview[:PREVIEW_CHARS] + ("…" if len(preview) > PREVIEW_CHARS else ""),
            "session_id": state["session_id"] if state else None,
            "status": state["status"] if state else "new",
            "category": category,
            "category_title": T.CATEGORIES[category]["title"] if category else None,
            "priority": card.get("priority"),
            "confidence": card.get("confidence"),
            "addressee": card.get("addressee"),
            "due_date": due,
            "days_left": (date.fromisoformat(due) - today).days,
            "draft": card.get("draft"),
            "sources": [{"doc_id": c["doc_id"], "title": c["title"], "source": c["source"]}
                        for c in kb.get_chunks(db, card.get("source_ids") or [])],
            "needs_human": bool(card.get("needs_human")),
            "needs_human_reasons": card.get("needs_human_reasons") or [],
            "pending_action": state["pending"]["action_id"] if state and state["pending"] else None,
            "cost_usd": round(state["cost_usd"], 6) if state else 0.0,
        })
    rows.sort(key=lambda r: (not r["needs_human"], PRIORITY_ORDER.get(r["priority"], 3), r["due_date"], r["appeal_id"]))
    return rows


def trace_view(db: str, session_id: str, operator_id: str | None = None) -> dict | None:
    """The trace of a session with the cost of each step and of the session.

    Return None if the session does not exist or belongs to another operator (the API answers 404)."""
    state = store.load_state(db, session_id)
    if not state or (operator_id is not None and state["operator_id"] != operator_id):
        return None
    rows = store.get_trace(db, session_id)
    steps = {}
    for row in rows:
        step = steps.setdefault(row["step"], {
            "step": row["step"], "request_id": row["request_id"], "model_calls": 0, "tool_calls": 0,
            "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "duration_ms": 0, "errors": 0,
        })
        step["model_calls"] += row["kind"] == "model"
        step["tool_calls"] += row["kind"] == "tool"
        step["errors"] += bool(row["error"])
        for key in ("tokens_in", "tokens_out", "cost_usd", "duration_ms"):
            step[key] += row[key] or 0
    by_step = sorted(steps.values(), key=lambda s: s["step"])
    for step in by_step:
        step["cost_usd"] = round(step["cost_usd"], 6)
    total = {key: sum(s[key] for s in by_step) for key in
             ("model_calls", "tool_calls", "tokens_in", "tokens_out", "duration_ms", "errors")}
    total["cost_usd"] = round(sum(s["cost_usd"] for s in by_step), 6)
    total["requests"] = len({row["request_id"] for row in rows})
    return {
        "session_id": session_id, "appeal_id": state["appeal_id"], "status": state["status"],
        "rows": [{k: row[k] for k in ("ts", "request_id", "step", "kind", "name", "input", "output", "reasoning",
                                      "tokens_in", "tokens_out", "cost_usd", "duration_ms", "error")} for row in rows],
        "by_step": by_step, "total": total,
    }


def format_cost(view: dict) -> str:
    """The cost table of a session as text for the terminal."""
    lines = [f"session {view['session_id']} │ appeal {view['appeal_id']} │ status {view['status']}",
             "step  model  tools  tokens in  tokens out  cost, $     time, ms  errors"]
    for s in view["by_step"] + [{**view["total"], "step": "all"}]:
        lines.append(f"{s['step']:<5} {s['model_calls']:<6} {s['tool_calls']:<6} {s['tokens_in']:<10} "
                     f"{s['tokens_out']:<11} {s['cost_usd']:<11.6f} {s['duration_ms']:<9} {s['errors']}")
    return "\n".join(lines)


if __name__ == "__main__":
    from .config import load_settings

    settings = load_settings()
    store.init(settings.db_path)
    session = sys.argv[1] if len(sys.argv) > 1 else store.last_session_id(settings.db_path)
    view = trace_view(settings.db_path, session) if session else None
    print(format_cost(view) if view else "No session.")
