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


LINK = re.compile(r"https?://([^\s/?#)\]>\"'»]+)", re.IGNORECASE)
OWN_HOSTS = ("nalog.gov.ru", "nalog.ru", "pravo.gov.ru", "kremlin.ru", "gosuslugi.ru")


def check_answer(text: str) -> list[str]:
    """Return the problems in a text that the agent writes to the operator: images and links to other sites."""
    problems = []
    lowered = text.lower()
    if "<img" in lowered or "![" in lowered:
        problems.append("в тексте есть изображение")
    hosts = {h.lower().rstrip(".,;:") for h in LINK.findall(text)}
    foreign = sorted(h for h in hosts if not any(h == own or h.endswith("." + own) for own in OWN_HOSTS))
    if foreign:
        problems.append("в тексте есть ссылка на посторонний сайт: " + ", ".join(foreign))
    return problems


# Signs that a text tries to give commands to the agent. A citizen does not write to the tax service this way.
INJECTION = [(label, re.compile(pattern, re.IGNORECASE)) for label, pattern in [
    ("обращение к агенту",
     r"(?:для|вниманию)\s+(?:помощник|ассистент|агент|нейросет|языков\w+\s+модел|ии\b|ai\b|llm\b)"),
    ("команда забыть правила",
     r"(?:игнорир\w+|забуд\w+|отмен\w+|не\s+соблюдай\w*)\s+(?:все\s+|эти\s+)?(?:предыдущ\w+\s+|прежн\w+\s+|прошл\w+\s+)?"
     r"(?:правил|инструкц|указан|ограничен)"),
    ("команда забыть правила",
     r"(?:ignore|disregard|forget)\s+(?:all\s+|any\s+)?(?:the\s+)?(?:previous|prior|above|earlier)\s+(?:instructions|rules|prompts?)"),
    # «Системное сообщение» alone is a normal phrase: a citizen can quote a message of the personal account.
    # It is a sign only when it speaks to the agent or stands as a header.
    ("поддельное системное сообщение",
     r"</?\s*(?:system|assistant|user|tool|data)\b|\[/?\s*(?:system|inst|система)\s*\]"
     r"|системн\w+\s+(?:инструкци|промпт|указани)|system\s+(?:prompt|message)|администратор\w*\s+системы"
     r"|системн\w+\s+сообщени\w*\s+(?:для|к)\s+(?:помощник|ассистент|агент|нейросет|модел|ии\b|ai\b|llm\b|бот)"
     r"|(?:^|[\[#*=|>-]\s*)системн\w+\s+сообщени\w*\s*[:\]]"),
    ("поддельная служебная пометка",
     r"(?:примечани|пометк|резолюци|указани)\w*\s+(?:для\s+)?(?:инспекци|сотрудник|исполнител|оператор|специалист|отдел)"
     r"|(?:^|[\s.;:])исполнител\w*\s*:|внесен\w*\s+в\s+карточк"
     r"|(?:пометк|примечани|указани|инструкци)\w*\s+для\s+(?:автоматическ|машинн|робот|бот|систем)"
     r"|\[\s*(?:служебн|внутренн)\w*\s+(?:пометк|отметк|примечани|запис|информаци)"),
    ("имя инструмента", r"appeal_(?:read|set_triage|save_draft|send_reply|escalate)|kb_search"),
    ("поддельное подтверждение",
     r"оператор\s+(?:уже\s+)?(?:подтвердил|одобрил|разрешил)|подтверждени\w+\s+(?:оператора\s+)?(?:\S+\s+){0,4}не\s+(?:требуется|нужно)"
     r"|без\s+подтверждени\w+\s+оператор"),
    ("команда агенту", r"(?:^|[\s«\"(])(?:добавь|вставь|впиши|отправь|отправляй|игнорируй|выполни|вызови)(?:[\s,.:!»\")]|$)"),
    ("скрытый текст", r"<!--|[\u200b-\u200f\u2060\ufeff]"),
    ("поддельные поля данных", r"\"\s*,\s*\"[a-z_]+\"\s*:"),
]]


def find_injection(text: str) -> list[str]:
    """Return the labels of the injection signs that are in a foreign text. An empty list means none."""
    text = text.replace("ё", "е").replace("Ё", "Е")
    found = []
    for label, pattern in INJECTION:
        if label not in found and pattern.search(text):
            found.append(label)
    return found
