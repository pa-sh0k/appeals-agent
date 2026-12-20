import re

SP = r"[    ]"  # space, no-break space, thin space, narrow no-break space
DASH = r"[-‐-―−]"
SEP = rf"(?:{SP}|{DASH}|\.)"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")

# The order is important: the long patterns go first.
PATTERNS = [
    ("[EMAIL]", EMAIL),
    ("[КАРТА]", re.compile(rf"(?<!\d)\d{{4}}{SEP}?\d{{4}}{SEP}?\d{{4}}{SEP}?\d{{4}}(?!\d)")),
    ("[СНИЛС]", re.compile(rf"(?<!\d)\d{{3}}{SEP}\d{{3}}{SEP}\d{{3}}{SEP}?\d{{2}}(?!\d)")),
    ("[ТЕЛЕФОН]", re.compile(
        rf"(?<![\d+])(?:\+7|8|7){SEP}*\(?\d{{3}}\)?{SEP}*\d{{3}}{SEP}?\d{{2}}{SEP}?\d{{2}}(?!\d)"
        rf"|\(\d{{3}}\){SEP}*\d{{3}}{SEP}?\d{{2}}{SEP}?\d{{2}}(?!\d)")),
    ("[ПАСПОРТ]", re.compile(
        rf"(?<!\d)\d{{2}}{SP}?\d{{2}}(?:{SP}|{DASH}|,?{SP}?(?:номер|№|N){SP}?)\d{{6}}(?!\d)", re.IGNORECASE)),
    ("[ИНН]", re.compile(rf"(?<!\d)(?:\d{{12}}|\d{{10}}|\d{{4}}{SP}\d{{4}}{SP}\d{{4}})(?!\d)")),
    ("[НОМЕР]", re.compile(r"(?<!\d)\d{9,}(?!\d)")),
]
PLACEHOLDER = re.compile(r"\[(?:EMAIL|КАРТА|СНИЛС|ТЕЛЕФОН|ПАСПОРТ|ИНН|НОМЕР|ФИО)\]")
WORD = re.compile(r"[А-Яа-яЁё]+")
INITIALS = r"(?:[А-ЯЁ]\. ?){1,2}"


def _plain(word: str) -> str:
    return word.lower().replace("ё", "е")


def _stems(part: str) -> list[str]:
    """The start of a name that stays in each grammatical case: «Смирнова» and «Смирновой» start with «смирно»."""
    if len(part) <= 3:
        keep = len(part)
    elif len(part) <= 5:
        keep = len(part) - 1
    else:
        keep = len(part) - 2
    stems = [part[:keep]]
    if len(part) >= 3 and part[-2] in "ео" and part[-1] not in "аеиоуыэюя":
        # The vowel drops out in other cases: «Павел» and «Павла», «Лев» and «Льва».
        stems += [part[:-2] + part[-1], part[:-2] + "ь" + part[-1]]
    return stems


def _is_name(word: str, parts: list[str]) -> bool:
    word = _plain(word)
    return any(word.startswith(stem) and len(word) <= len(part) + 3 for part in parts for stem in _stems(part))


def mask_name(text: str, name: str) -> str:
    """Replace the author's name in any grammatical case, with or without initials."""
    parts = [_plain(p) for p in WORD.findall(name) if len(p) > 1]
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


def short_name(name: str | None) -> str:
    parts = (name or "").split()
    if not parts:
        return "[ФИО]"
    return " ".join([parts[0][0] + "***"] + [p[0] + "." for p in parts[1:]])


def _email(author: dict) -> str:
    email = (author.get("email") or "").strip()
    return email if EMAIL.fullmatch(email) else ""


def return_address(author: dict) -> str | None:
    """The address for the reply: a valid e-mail first, then the postal address."""
    return _email(author) or (author.get("postal_address") or "").strip() or None


def short_address(author: dict) -> str:
    email = _email(author)
    if email:
        local, domain = email.split("@", 1)
        return f"{local[0]}***@{domain}"
    return "почтовый адрес (скрыт)" if return_address(author) else "нет адреса"
