from app import pii
from app.checks import check_draft, rouble_amounts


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
    name = "Смирнова Ольга Петровна"
    text = "Я, Смирнова Ольга Петровна, прошу ответить Смирновой О.П. или О. П. Смирновой. Письмо Ольги пришло."
    masked = pii.mask(text, name)
    for part in ("Смирнов", "Ольг", "Петровн", "О.П.", "О. П."):
        assert part not in masked
    assert "[ФИО]" in masked and "прошу ответить" in masked


def test_short_forms_for_the_confirmation_card():
    assert pii.short_name("Смирнова Ольга Петровна") == "С*** О. П."
    assert pii.short_address({"email": "o.smirnova@example.org"}) == "o***@example.org"
    assert pii.short_address({"email": None, "postal_address": "г. Старолесск"}) == "почтовый адрес (скрыт)"


def test_rouble_amounts_are_compared_as_numbers():
    assert rouble_amounts("вычет 2 млн рублей") == rouble_amounts("вычет 2 000 000 руб.") == {2000000.0}
    assert rouble_amounts("260 тыс. руб. и 1 500,50 ₽") == {260000.0, 1500.5}
    assert rouble_amounts("в 2025 году, статья 220, 30 дней") == set()


def test_check_draft_accepts_a_good_draft():
    allowed = "Мне начислили 3 480 рублей. В примере сумма равна 150 000 рублей."
    assert check_draft("Пени составляют 3 480 руб., возврат 150 тыс. рублей.", ["a"], ["a", "b"], allowed) == []


def test_check_draft_finds_each_problem():
    problems = check_draft(
        "Смотрите https://example.com ![x](y) <img src=z>. Вам вернут 99 000 рублей, [ФИО].", ["zzz"], ["a"], "нет сумм"
    )
    text = " ".join(problems)
    assert len(problems) == 6
    for mark in ("zzz", "http", "<img", "![", "99 000", "[ФИО]"):
        assert mark in text


def test_mask_hides_numbers_with_other_spaces_and_dashes():
    for text in ("СНИЛС 123 456 789 00", "тел. 7 900 555-01-23", "(495) 123-45-67", "+7 900 555‑01‑23",
                 "+7 900 555–01–23", "паспорт 4500 N 123456", "паспорт 4500-123456",
                 "карта 2200 1234 5678 9010", "карта 2200.1234.5678.9010", "ИНН 7700 1234 5678"):
        assert not any(ch.isdigit() for ch in pii.mask(text)), text


def test_mask_hides_names_with_yo_and_with_a_dropped_vowel():
    assert pii.mask("Прошу ответить Петру, Пётр Ильич знает", "Кузнецов Пётр Ильич") == "Прошу ответить [ФИО] знает"
    assert "Федоров" not in pii.mask("Ответ для Федоровой А. Л.", "Фёдорова Анна Львовна")
    assert pii.mask("Письмо Павла Орлова", "Орлов Павел Львович") == "Письмо [ФИО]"
    assert pii.mask("Ответ для Льва", "Зимин Лев Павлович") == "Ответ для [ФИО]"


def test_return_address_is_one_rule_for_the_card_and_the_letter():
    dirty = {"email": "нет", "postal_address": "г. Старолесск, ул. Садовая, д. 1"}
    assert pii.return_address(dirty) == dirty["postal_address"] and pii.short_address(dirty) == "почтовый адрес (скрыт)"
    assert pii.return_address({"email": None, "postal_address": " "}) is None
    assert pii.short_name(None) == "[ФИО]"


def test_rouble_amounts_in_brackets_ranges_and_short_forms_are_found():
    assert rouble_amounts("999 000 (девятьсот девяносто девять тысяч) рублей") == {999000.0}
    assert rouble_amounts("999 000 р.") == {999000.0}
    assert rouble_amounts("от 999 000 до 150 000 рублей") == {999000.0, 150000.0}
    assert rouble_amounts("260 000 рублей") == rouble_amounts("260 000 руб.") == {260000.0}
    assert check_draft("Вам вернут 999 000 (девятьсот девяносто девять тысяч) рублей.", ["a"], ["a"], "150 000 рублей")
