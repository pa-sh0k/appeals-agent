import hashlib
import re
from pathlib import Path

import snowballstemmer

from .store import connect

CHUNK_CHARS = 700
SHOWN = 5
BOOST = 1.5
EMPTY_HINT = (
    "Ничего не найдено. Измените запрос: назовите налог или процедуру другими словами, "
    "уберите номера и даты. Или повторите поиск с wide=true."
)
STOP = set(
    "и в во на не ни что как по за для при о об от до из или ли же бы это этот эта эти я мне мой меня мы вы "
    "он она они а но к ко с со у то так уже ещё был была были быть есть нет да мою моя свой".split()
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS kb_meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS kb_chunks (
    doc_id TEXT PRIMARY KEY, title TEXT, source TEXT, url TEXT, category TEXT, updated TEXT, text TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(doc_id UNINDEXED, title, body);
"""
_stemmer = snowballstemmer.stemmer("russian")


def stems(text: str) -> list[str]:
    words = re.findall(r"[а-яa-z0-9]+", text.lower().replace("ё", "е"))
    return [_stemmer.stemWord(w) for w in words if w not in STOP and len(w) > 1]


def _front_matter(raw: str) -> tuple[dict, str]:
    _, head, body = raw.split("---", 2)
    meta = {}
    for line in head.strip().splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip().strip('"')
    return meta, body.strip()


def _split(paragraph: str) -> list[str]:
    """Cut a long paragraph at the end of a sentence or a clause, so each piece fits in one chunk."""
    pieces = []
    while len(paragraph) > CHUNK_CHARS:
        cut = max(paragraph.rfind(". ", 0, CHUNK_CHARS), paragraph.rfind("; ", 0, CHUNK_CHARS))
        if cut < CHUNK_CHARS // 2:
            cut = paragraph.rfind(", ", 0, CHUNK_CHARS)
        if cut < CHUNK_CHARS // 2:
            cut = paragraph.rfind(" ", 0, CHUNK_CHARS)
        if cut < 1:
            cut = CHUNK_CHARS - 1  # no space at all: cut the text hard
        pieces.append(paragraph[:cut + 1].strip())
        paragraph = paragraph[cut + 1:].strip()
    return pieces + [paragraph]


def _pack(paragraphs: list[str]) -> list[str]:
    """Join paragraphs into chunks of up to CHUNK_CHARS characters."""
    chunks, current = [], ""
    for p in [piece for paragraph in paragraphs for piece in _split(paragraph)]:
        if current and len(current) + len(p) + 1 > CHUNK_CHARS:
            chunks.append(current)
            current = ""
        current = f"{current}\n{p}" if current else p
    return chunks + [current] if current else chunks


def _law_chunks(meta: dict, body: str) -> list[dict]:
    chunks = []
    for article in re.split(r"^## ", body, flags=re.MULTILINE)[1:]:
        heading, _, text = article.partition("\n")
        number = re.match(r"Статья (\d+(?:\.\d+)?)", heading).group(1)
        parts = _pack([p.strip() for p in text.split("\n\n") if p.strip()])
        for i, part in enumerate(parts, 1):
            title = heading.strip() + (f" (фрагмент {i} из {len(parts)})" if len(parts) > 1 else "")
            chunks.append({
                "doc_id": f"{meta['doc']}-st{number}-{i}", "title": title,
                "source": f"{meta['title']}, статья {number}", "url": meta.get("source", ""),
                "category": meta.get("category", "general"), "updated": meta.get("updated", ""), "text": part,
            })
    return chunks


def load_chunks(kb_dir) -> list[dict]:
    """Read the laws (one chunk per article fragment) and the notes (one chunk per note)."""
    kb_dir = Path(kb_dir)
    chunks = []
    for path in sorted(kb_dir.glob("*.md")):
        chunks += _law_chunks(*_front_matter(path.read_text(encoding="utf-8")))
    for path in sorted(kb_dir.glob("notes/*.md")):
        meta, body = _front_matter(path.read_text(encoding="utf-8"))
        chunks.append({
            "doc_id": meta["id"], "title": meta["title"], "source": meta.get("source", ""),
            "url": meta.get("source_url", ""), "category": meta["category"],
            "updated": meta.get("updated", ""), "text": body,
        })
    return chunks


def ensure_index(db: str, kb_dir) -> int:
    """Build the search index if the KB files changed. Return the number of chunks."""
    files = sorted(Path(kb_dir).rglob("*.md"))
    digest = hashlib.sha256(b"".join(p.read_bytes() for p in files)).hexdigest()
    with connect(db) as conn:
        conn.executescript(SCHEMA)
        row = conn.execute("SELECT value FROM kb_meta WHERE key = 'digest'").fetchone()
        if row and row["value"] == digest:
            return conn.execute("SELECT count(*) FROM kb_chunks").fetchone()[0]
        chunks = load_chunks(kb_dir)
        conn.execute("DELETE FROM kb_chunks")
        conn.execute("DELETE FROM kb_fts")
        for c in chunks:
            conn.execute(
                "INSERT INTO kb_chunks VALUES (:doc_id, :title, :source, :url, :category, :updated, :text)", c
            )
            conn.execute(
                "INSERT INTO kb_fts VALUES (?, ?, ?)",
                (c["doc_id"], " ".join(stems(c["title"])), " ".join(stems(c["text"]))),
            )
        conn.execute("INSERT OR REPLACE INTO kb_meta VALUES ('digest', ?)", (digest,))
    return len(chunks)


def search(db: str, query: str, category: str | None = None) -> dict:
    """Full-text search on stems. Chunks with the given category tag or the tag `general` get a boost."""
    terms = list(dict.fromkeys(stems(query)))
    rows = []
    if terms:
        match = " OR ".join(f'"{t}"' for t in terms)
        with connect(db) as conn:
            rows = conn.execute(
                "SELECT c.*, -bm25(kb_fts, 0.0, 3.0, 1.0) AS score FROM kb_fts"
                " JOIN kb_chunks c ON c.doc_id = kb_fts.doc_id WHERE kb_fts MATCH ?",
                (match,),
            ).fetchall()
    if not rows:
        return {"found": 0, "shown": 0, "results": [], "hint": EMPTY_HINT}

    def score(row):
        boosted = category and row["category"] in (category, "general")
        return row["score"] * (BOOST if boosted else 1)

    top = sorted(rows, key=score, reverse=True)[:SHOWN]
    results = [
        {"doc_id": r["doc_id"], "title": r["title"], "source": r["source"], "category": r["category"],
         "updated": r["updated"], "text": _cut(r["text"])}
        for r in top
    ]
    hint = ""
    if len(rows) > len(results):
        hint = f"Показано {len(results)} из {len(rows)}. Если нужной нормы нет, уточните запрос."
    return {"found": len(rows), "shown": len(results), "results": results, "hint": hint}


def _cut(text: str) -> str:
    return text if len(text) <= CHUNK_CHARS else text[: CHUNK_CHARS - 1] + "…"


def get_chunks(db: str, doc_ids: list[str]) -> list[dict]:
    if not doc_ids:
        return []
    marks = ",".join("?" * len(doc_ids))
    with connect(db) as conn:
        rows = conn.execute(f"SELECT * FROM kb_chunks WHERE doc_id IN ({marks})", doc_ids).fetchall()
    by_id = {r["doc_id"]: dict(r) for r in rows}
    return [by_id[d] for d in doc_ids if d in by_id]
