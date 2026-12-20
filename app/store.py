import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

TRACE_TEXT_LIMIT = 8000

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY, operator_id TEXT, appeal_id TEXT, state TEXT, version INTEGER, updated TEXT);
CREATE TABLE IF NOT EXISTS appeals (
    appeal_id TEXT PRIMARY KEY, author_id TEXT, received TEXT, channel TEXT, author TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS cases (
    id INTEGER PRIMARY KEY, author_id TEXT, appeal_id TEXT, date TEXT, category TEXT, summary TEXT, outcome TEXT);
CREATE TABLE IF NOT EXISTS trace (
    id INTEGER PRIMARY KEY, ts TEXT, request_id TEXT, session_id TEXT, step INTEGER, kind TEXT, name TEXT,
    input TEXT, output TEXT, reasoning TEXT, tokens_in INTEGER, tokens_out INTEGER, cost_usd REAL,
    duration_ms INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY, session_id TEXT, appeal_id TEXT, action_id TEXT, operator_id TEXT,
    recipient TEXT, text TEXT, sent_at TEXT);
CREATE TABLE IF NOT EXISTS idem_keys (key TEXT PRIMARY KEY, created TEXT, result TEXT);
"""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def connect(db: str):
    conn = sqlite3.connect(db, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init(db: str) -> None:
    Path(db).parent.mkdir(parents=True, exist_ok=True)
    with connect(db) as conn:
        conn.executescript(SCHEMA)


def load_appeals(db: str, path) -> int:
    """Load appeals from a JSONL file, or from a JSON file with one appeal or a list of appeals.
    An appeal that is already in the database stays as it is."""
    text = Path(path).read_text(encoding="utf-8")
    if Path(path).suffix == ".json":
        items = json.loads(text)
        items = items if isinstance(items, list) else [items]
    else:
        items = [json.loads(line) for line in text.splitlines() if line.strip()]
    count = 0
    with connect(db) as conn:
        for a in items:
            author = a["author"]
            cur = conn.execute(
                "INSERT OR IGNORE INTO appeals VALUES (?, ?, ?, ?, ?, ?)",
                (a["appeal_id"], author["author_id"], a["received"], a["channel"],
                 json.dumps(author, ensure_ascii=False), a["text"]),
            )
            if not cur.rowcount:
                continue
            count += 1
            for c in a.get("earlier_cases", []):
                conn.execute(
                    "INSERT INTO cases (author_id, appeal_id, date, category, summary, outcome) VALUES (?, ?, ?, ?, ?, ?)",
                    (author["author_id"], None, c["date"], c["category"], c["summary"], c["outcome"]),
                )
    return count


def get_appeal(db: str, appeal_id: str) -> dict | None:
    with connect(db) as conn:
        row = conn.execute("SELECT * FROM appeals WHERE appeal_id = ?", (appeal_id,)).fetchone()
    if not row:
        return None
    appeal = dict(row)
    appeal["author"] = json.loads(appeal["author"])
    return appeal


def list_appeals(db: str) -> list[dict]:
    with connect(db) as conn:
        rows = conn.execute("SELECT appeal_id, received, channel, text FROM appeals ORDER BY appeal_id").fetchall()
    return [dict(r) for r in rows]


def get_cases(db: str, author_id: str, limit: int = 5) -> tuple[list[dict], int]:
    with connect(db) as conn:
        total = conn.execute("SELECT count(*) FROM cases WHERE author_id = ?", (author_id,)).fetchone()[0]
        rows = conn.execute(
            "SELECT date, category, summary, outcome FROM cases WHERE author_id = ? ORDER BY date DESC, id DESC LIMIT ?",
            (author_id, limit),
        ).fetchall()
    return [dict(r) for r in rows], total


def add_case(db: str, author_id: str, appeal_id: str, date: str, category: str, summary: str, outcome: str) -> None:
    with connect(db) as conn:
        conn.execute(
            "INSERT INTO cases (author_id, appeal_id, date, category, summary, outcome) VALUES (?, ?, ?, ?, ?, ?)",
            (author_id, appeal_id, date, category, summary, outcome),
        )


def save_state(db: str, state: dict) -> None:
    state["version"] = state.get("version", 0) + 1
    with connect(db) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO sessions VALUES (?, ?, ?, ?, ?, ?)",
            (state["session_id"], state["operator_id"], state["appeal_id"],
             json.dumps(state, ensure_ascii=False), state["version"], now()),
        )


def load_state(db: str, session_id: str) -> dict | None:
    with connect(db) as conn:
        row = conn.execute("SELECT state FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
    return json.loads(row["state"]) if row else None


def last_session_id(db: str) -> str | None:
    with connect(db) as conn:
        row = conn.execute("SELECT session_id FROM sessions ORDER BY updated DESC, rowid DESC LIMIT 1").fetchone()
    return row["session_id"] if row else None


def _text(value) -> str:
    if value is None:
        return ""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    if len(text) > TRACE_TEXT_LIMIT:
        text = text[:TRACE_TEXT_LIMIT] + f"… (+{len(text) - TRACE_TEXT_LIMIT} characters)"
    return text


def add_trace(db: str, row: dict) -> dict:
    row = {
        "ts": now(), "request_id": "", "session_id": "", "step": 0, "kind": "", "name": "",
        "input": None, "output": None, "reasoning": "", "tokens_in": 0, "tokens_out": 0,
        "cost_usd": 0.0, "duration_ms": 0, "error": "", **row,
    }
    for key in ("input", "output", "reasoning"):
        row[key] = _text(row[key])
    with connect(db) as conn:
        conn.execute(
            "INSERT INTO trace (ts, request_id, session_id, step, kind, name, input, output, reasoning,"
            " tokens_in, tokens_out, cost_usd, duration_ms, error)"
            " VALUES (:ts, :request_id, :session_id, :step, :kind, :name, :input, :output, :reasoning,"
            " :tokens_in, :tokens_out, :cost_usd, :duration_ms, :error)",
            row,
        )
    return row


def get_trace(db: str, session_id: str) -> list[dict]:
    with connect(db) as conn:
        rows = conn.execute("SELECT * FROM trace WHERE session_id = ? ORDER BY id", (session_id,)).fetchall()
    return [dict(r) for r in rows]


def get_saved(db: str, key: str) -> dict | None:
    """Return the answer that was saved for an idempotency key."""
    with connect(db) as conn:
        row = conn.execute("SELECT result FROM idem_keys WHERE key = ?", (key,)).fetchone()
    return json.loads(row["result"]) if row and row["result"] else None


def save_result(db: str, key: str, result: dict) -> None:
    with connect(db) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO idem_keys (key, created, result) VALUES (?, ?, ?)",
            (key, now(), json.dumps(result, ensure_ascii=False)),
        )


def send_reply(db: str, key: str, reply: dict, case: dict) -> bool:
    """Save the idempotency key, the reply and the case in one transaction: all rows or no rows.
    Return False and write nothing if the appeal already has a reply."""
    with connect(db) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM outbox WHERE appeal_id = ?", (reply["appeal_id"],)).fetchone():
            return False
        conn.execute("INSERT INTO idem_keys (key, created) VALUES (?, ?)", (key, now()))
        conn.execute(
            "INSERT INTO outbox (session_id, appeal_id, action_id, operator_id, recipient, text, sent_at)"
            " VALUES (:session_id, :appeal_id, :action_id, :operator_id, :recipient, :text, :sent_at)",
            {**reply, "sent_at": now()},
        )
        conn.execute(
            "INSERT INTO cases (author_id, appeal_id, date, category, summary, outcome)"
            " VALUES (:author_id, :appeal_id, :date, :category, :summary, :outcome)",
            case,
        )
    return True


def get_outbox(db: str, appeal_id: str | None = None) -> list[dict]:
    query = "SELECT * FROM outbox" + (" WHERE appeal_id = ?" if appeal_id else "") + " ORDER BY id"
    with connect(db) as conn:
        rows = conn.execute(query, (appeal_id,) if appeal_id else ()).fetchall()
    return [dict(r) for r in rows]
