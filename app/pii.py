import re

# The order is important: the long patterns go first.
PATTERNS = [
    ("[EMAIL]", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("[КАРТА]", re.compile(r"(?<!\d)\d{4}[ -]?\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)")),
    ("[СНИЛС]", re.compile(r"(?<!\d)\d{3}-\d{3}-\d{3}[ -]?\d{2}(?!\d)")),
    ("[ТЕЛЕФОН]", re.compile(r"(?<!\d)(?:\+7|8)[ \-(]*\d{3}[ \-)]*\d{3}[ -]?\d{2}[ -]?\d{2}(?!\d)")),
    ("[ПАСПОРТ]", re.compile(r"(?<!\d)\d{2} ?\d{2}(?: |,? ?(?:номер|№) ?)\d{6}(?!\d)")),
    ("[ИНН]", re.compile(r"(?<!\d)(?:\d{12}|\d{10})(?!\d)")),
    ("[НОМЕР]", re.compile(r"(?<!\d)\d{9,}(?!\d)")),
]
PLACEHOLDER = re.compile(r"\[(?:EMAIL|КАРТА|СНИЛС|ТЕЛЕФОН|ПАСПОРТ|ИНН|НОМЕР|ФИО)\]")
WORD = re.compile(r"[А-Яа-яЁё]+")
INITIALS = r"(?:[А-ЯЁ]\. ?){1,2}"


def _is_name(word: str, parts: list[str]) -> bool:
    word = word.lower()
    for part in parts:
        if len(part) <= 3:
            keep = len(part)
        elif len(part) <= 5:
            keep = len(part) - 1
        else:
            keep = len(part) - 2
        if word.startswith(part[:keep]) and len(word) <= len(part) + 3:
            return True
    return False


def mask_name(text: str, name: str) -> str:
    """Replace the author's name in any grammatical case, with or without initials."""
    parts = [p.lower() for p in WORD.findall(name) if len(p) > 1]
    if not parts:
        return text
    text = WORD.sub(lambda m: "[ФИО]" if _is_name(m.group(0), parts) else m.group(0), text)
    text = re.sub(r"\[ФИО\](?:[ ,]+\[ФИО\])+", "[ФИО]", text)
    text = re.sub(rf"\[ФИО\] ?{INITIALS}", "[ФИО] ", text)
    text = re.sub(rf"{INITIALS}\[ФИО\]", "[ФИО]", text)
    return text


def mask(text: str, name: str | None = None) -> str:
    if not text:
        return text
    for label, pattern in PATTERNS:
        text = pattern.sub(label, text)
    return mask_name(text, name) if name else text


def short_name(name: str) -> str:
    parts = name.split()
    if not parts:
        return "[ФИО]"
    return " ".join([parts[0][0] + "***"] + [p[0] + "." for p in parts[1:]])


def short_address(author: dict) -> str:
    email = author.get("email")
    if email and "@" in email:
        local, domain = email.split("@", 1)
        return f"{local[0]}***@{domain}"
    if author.get("postal_address"):
        return "почтовый адрес (скрыт)"
    return "нет адреса"
