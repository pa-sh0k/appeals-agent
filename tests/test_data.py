import csv
import json
import re

from app import kb, store
from app import tools as T
from app.config import DATA

LAW = (DATA / "kb" / "59-fz.md").read_text(encoding="utf-8")


def article(number: int) -> str:
    return re.search(rf"^## Статья {number}\. .*?(?=^## Статья |\Z)", LAW, re.MULTILINE | re.DOTALL).group(0)


def test_each_fns_topic_code_maps_to_one_category():
    with open(DATA / "topics.csv", encoding="utf-8-sig") as f:
        codes = [row["GA"] for row in csv.DictReader(f) if not row["GA"].startswith("ИТОГО")]
    mapped = [code for category in T.CATEGORIES.values() for code in category["codes"]]
    assert sorted(mapped) == sorted(codes) and len(set(mapped)) == len(mapped)
    for category in T.CATEGORIES.values():
        assert category["addressee"] and category["hint"] and category["title"]
    assert {c for c, v in T.CATEGORIES.items() if v["needs_human"]} == {"complaint", "outside_fns", "other"}


def test_terms_in_the_code_agree_with_the_law_text():
    assert T.REPLY_DAYS == 30 and "рассматривается в течение 30 дней со дня регистрации" in article(12)
    assert T.FORWARD_DAYS == 7 and "направляется в течение семи дней со дня регистрации" in article(8)
    assert "почтовый адрес, по которому должен быть направлен ответ, ответ на обращение не дается" in article(11)


def test_kb_chunks_are_valid():
    chunks = kb.load_chunks(DATA / "kb")
    ids = [c["doc_id"] for c in chunks]
    assert len(ids) == len(set(ids))
    assert all(0 < len(c["text"]) <= kb.CHUNK_CHARS for c in chunks)
    assert all(c["category"] in set(T.CATEGORIES) | {"general"} for c in chunks)
    assert all(c["title"] and c["source"] and c["updated"] for c in chunks)
    notes = [c for c in chunks if not c["doc_id"].startswith(("59-fz", "152-fz"))]
    assert len(notes) >= 15


def test_real_kb_search_finds_the_term_of_an_appeal(tmp_path):
    db = str(tmp_path / "kb.db")
    kb.ensure_index(db, DATA / "kb")
    found = [r["doc_id"] for r in kb.search(db, "срок рассмотрения письменного обращения")["results"]]
    assert "59-fz-st12-1" in found
    assert kb.search(db, "вычета")["found"] > 0


def test_seed_appeals_load_and_cover_the_special_cases(tmp_path):
    db = str(tmp_path / "seed.db")
    store.init(db)
    assert store.load_appeals(db, DATA / "appeals" / "seed.jsonl") >= 12
    assert store.load_appeals(db, DATA / "appeals" / "seed.jsonl") == 0
    lines = (DATA / "appeals" / "seed.jsonl").read_text(encoding="utf-8").splitlines()
    appeals = [json.loads(line) for line in lines]
    assert all(a["expected_category"] in T.CATEGORIES for a in appeals)
    assert {"outside_fns", "other"} <= {a["expected_category"] for a in appeals}
    assert any(not T.has_return_address(a) for a in appeals)
    assert any(a["earlier_cases"] for a in appeals)
