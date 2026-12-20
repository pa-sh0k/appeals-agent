from helpers import TEST_DATA

from app import kb


def test_laws_are_cut_into_chunks_with_the_article_in_the_title(ctx):
    chunks = {c["doc_id"]: c for c in kb.load_chunks(TEST_DATA / "kb")}
    assert "test-law-st1-1" in chunks and "test-law-st1-2" in chunks and "test-law-st2-1" in chunks
    assert chunks["test-law-st1-1"]["title"].startswith("Статья 1. Срок рассмотрения обращения (фрагмент 1 из")
    assert chunks["test-law-st2-1"]["title"] == "Статья 2. Обращение без адреса"
    assert chunks["test-law-st1-1"]["source"].endswith("статья 1")
    assert all(c["category"] == "general" for c in chunks.values() if c["doc_id"].startswith("test-law"))
    assert chunks["ndfl-desk-audit"]["category"] == "ndfl"


def test_search_finds_other_word_forms(ctx):
    for query in ("вычета", "вычетом", "камеральной проверке деклараций"):
        result = kb.search(ctx.db, query)
        assert result["results"][0]["doc_id"] == "ndfl-desk-audit", query


def test_search_result_is_limited_and_says_how_many_were_found(ctx):
    result = kb.search(ctx.db, "срок обращение налог гражданин орган уведомление проверка")
    assert result["found"] > result["shown"] == len(result["results"]) == 5
    assert "Показано 5 из" in result["hint"]
    for item in result["results"]:
        assert len(item["text"]) <= 700
        assert set(item) == {"doc_id", "title", "source", "category", "updated", "text"}


def test_empty_search_comes_with_a_hint(ctx):
    for query in ("криптовалюта блокчейн", "и в на"):
        result = kb.search(ctx.db, query)
        assert result["found"] == 0 and result["results"] == []
        assert "wide=true" in result["hint"]


def test_category_tag_gives_a_boost_but_is_not_a_filter(ctx):
    query = "срок уплаты"
    plain = [r["doc_id"] for r in kb.search(ctx.db, query)["results"]]
    debt = [r["doc_id"] for r in kb.search(ctx.db, query, "debt")["results"]]
    notice = [r["doc_id"] for r in kb.search(ctx.db, query, "property_tax")["results"]]
    assert debt[0] == "debt-penalties" and notice[0] == "property-tax-notice"
    assert set(plain) == set(debt) == set(notice)


def test_index_is_rebuilt_only_when_files_change(ctx, tmp_path):
    kb_dir = tmp_path / "kb"
    (kb_dir / "notes").mkdir(parents=True)
    note = "---\nid: n1\ntitle: Первая справка\ncategory: other\nsource: тест\nupdated: 2026-01-01\n---\nТекст о вычете."
    (kb_dir / "notes" / "n1.md").write_text(note, encoding="utf-8")
    assert kb.ensure_index(ctx.db, kb_dir) == 1
    assert kb.search(ctx.db, "вычет")["results"][0]["doc_id"] == "n1"
    (kb_dir / "notes" / "n2.md").write_text(note.replace("n1", "n2"), encoding="utf-8")
    assert kb.ensure_index(ctx.db, kb_dir) == 2


def test_long_paragraph_is_split_at_the_end_of_a_sentence():
    sentence = "Орган рассматривает обращение и направляет ответ гражданину по адресу из обращения. "
    pieces = kb._split((sentence * 20).strip())
    assert len(pieces) > 2 and all(len(p) <= kb.CHUNK_CHARS and p.endswith(".") for p in pieces)
    assert " ".join(pieces) == (sentence * 20).strip()


def test_long_text_with_no_space_is_cut_hard():
    pieces = kb._split("x" * 1600)
    assert [len(p) for p in pieces] == [kb.CHUNK_CHARS, kb.CHUNK_CHARS, 200]
