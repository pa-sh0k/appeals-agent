from app import kb, pii
from app.checks import rouble_amounts


def test_mask_hides_each_kind_of_personal_data():
    text = (
        "Почта o.smirnova@example.org, телефон +7 900 555-01-23 или 8 (900) 555-01-23, ИНН 770012345678, "
        "СНИЛС 123-456-789 00, паспорт 4500 123456, карта 2200 0000 0000 1234, счёт 40817810000000000001."
    )
    masked = pii.mask(text)
    for label in ("[EMAIL]", "[ТЕЛЕФОН]", "[ИНН]", "[СНИЛС]", "[ПАСПОРТ]", "[КАРТА]", "[НОМЕР]"):
        assert label in masked
    assert not any(ch.isdigit() for ch in masked)


def test_mask_keeps_amounts_dates_and_article_numbers():
    text = "Пени 3 480 рублей начислены 9 ноября 2026 года по статье 75, вычет 2 000 000 руб."
    assert pii.mask(text) == text


def test_mask_hides_the_author_name_in_other_cases_and_with_initials():
    text = "Я, Смирнова Ольга Петровна, прошу ответить Смирновой О.П. или О. П. Смирновой. Письмо Ольги пришло."
    masked = pii.mask(text, "Смирнова Ольга Петровна")
    assert not any(part in masked for part in ("Смирнов", "Ольг", "Петровн", "О.П.", "О. П."))
    assert "прошу ответить" in masked


def test_rouble_amounts_are_compared_as_numbers():
    assert rouble_amounts("2 млн рублей") == rouble_amounts("2 000 000 руб.") == {2000000.0}
    assert rouble_amounts("от 999 000 до 150 000 рублей") == {999000.0, 150000.0}
    assert rouble_amounts("в 2025 году, статья 220, 30 дней") == set()


def test_search_finds_other_word_forms(ctx):
    for query in ("вычета", "вычетом", "камеральной проверке деклараций"):
        assert kb.search(ctx.db, query)["results"][0]["doc_id"] == "ndfl-desk-audit", query


def test_category_gives_a_boost_but_is_not_a_filter(ctx):
    plain = [r["doc_id"] for r in kb.search(ctx.db, "срок уплаты")["results"]]
    debt = [r["doc_id"] for r in kb.search(ctx.db, "срок уплаты", "debt")["results"]]
    notice = [r["doc_id"] for r in kb.search(ctx.db, "срок уплаты", "property_tax")["results"]]
    assert debt[0] == "debt-penalties" and notice[0] == "property-tax-notice"
    assert set(plain) == set(debt) == set(notice)


def test_empty_search_comes_with_a_hint(ctx):
    result = kb.search(ctx.db, "криптовалюта блокчейн")
    assert result["found"] == 0 and "wide=true" in result["hint"]
