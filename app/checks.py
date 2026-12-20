import re

from .pii import PLACEHOLDER

FORBIDDEN = ("http", "<img", "![")
SP = r"[^\S\r\n]"  # any space in one line, also a no-break or a thin space
NUM = rf"(\d{{1,3}}(?:{SP}\d{{3}})+|\d+)(?:[.,](\d+))?"
NUM_ANY = rf"\d{{1,3}}(?:{SP}\d{{3}})+|\d+"
SCALE_WORD = rf"(?:{SP}*(тыс|млн|млрд|тысяч|миллион|миллиард)[а-я]*\.?)?"
# After the number: a scale word, words in brackets «(сто тысяч)», then the rouble sign.
TAIL = rf"{SCALE_WORD}{SP}*(?:\([^()\d]{{0,80}}\){SP}*)?(?:руб|₽|р\.)"
TAIL_ANY = TAIL.replace("(тыс|", "(?:тыс|")
AMOUNT = re.compile(rf"(?<![\d.,]){NUM}{TAIL}", re.IGNORECASE)
# The first number of a range: «от 100 000 до 150 000 рублей», «100–150 тыс. руб.».
RANGE_START = re.compile(
    rf"(?<![\d.,]){NUM}{SCALE_WORD}{SP}*(?:до|-|–|—){SP}*(?=(?:{NUM_ANY})(?:[.,]\d+)?{TAIL_ANY})", re.IGNORECASE)
SCALE = {"тыс": 1e3, "тысяч": 1e3, "млн": 1e6, "миллион": 1e6, "млрд": 1e9, "миллиард": 1e9}


def rouble_amounts(text: str) -> set[float]:
    """Find rouble amounts and return them as numbers: «2 млн рублей» and «2 000 000 руб.» are equal."""
    amounts = set()
    for pattern in (AMOUNT, RANGE_START):
        for whole, fraction, scale in pattern.findall(text):
            number = float(re.sub(r"\s", "", whole) + "." + (fraction or "0"))
            amounts.add(round(number * SCALE.get(scale.lower(), 1), 2))
    return amounts


def _number(value: float) -> str:
    return f"{value:,.2f}".replace(",", " ").removesuffix(".00")


def check_draft(text: str, source_ids: list[str], retrieved_ids: list[str], allowed_text: str) -> list[str]:
    """Return the list of problems in a draft reply. An empty list means that the draft is good."""
    problems = []
    unknown = [s for s in source_ids if s not in retrieved_ids]
    if unknown:
        allowed = ", ".join(retrieved_ids) or "нет, сначала вызовите kb_search"
        problems.append(
            f"источников {', '.join(unknown)} нет в результатах kb_search этой сессии (допустимые: {allowed})"
        )
    lowered = text.lower()
    for mark in FORBIDDEN:
        if mark in lowered:
            problems.append(f"в тексте есть «{mark}»: ссылки и изображения запрещены")
    extra = rouble_amounts(text) - rouble_amounts(allowed_text)
    if extra:
        listed = ", ".join(_number(a) for a in sorted(extra))
        problems.append(f"сумм в рублях ({listed}) нет ни в обращении, ни в найденных нормах")
    if PLACEHOLDER.search(text):
        problems.append("в тексте есть метки персональных данных вида [ФИО]: уберите их")
    return problems
