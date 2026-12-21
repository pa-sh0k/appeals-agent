"""На какие статьи законов ссылается текст и есть ли они в базе знаний."""
import re

ACTS = {"НК": r"НК\s*РФ|Налогов\w*\s+кодекс\w*", "ГК": r"ГК\s*РФ|Гражданск\w*\s+кодекс\w*",
        "КоАП": r"КоАП|Кодекс\w*\s+(?:Российской\s+Федерации\s+)?об\s+административных",
        "ТК": r"ТК\s*РФ|Трудов\w*\s+кодекс\w*", "ЖК": r"ЖК\s*РФ|Жилищн\w*\s+кодекс\w*",
        "СК": r"СК\s*РФ|Семейн\w*\s+кодекс\w*", "БК": r"БК\s*РФ|Бюджетн\w*\s+кодекс\w*"}
ACT_RE = re.compile("|".join(f"(?P<{k}>{v})" for k, v in ACTS.items()) + r"|(?P<fz>\d{1,4})-ФЗ", re.IGNORECASE)
ARTICLE_RE = re.compile(r"стать[а-яё]*\s*(\d+(?:\.\d+)?(?:\s*(?:,|и|-|–)\s*\d+(?:\.\d+)?)*)", re.IGNORECASE)
SHORT = [(r"\bст\.\s*", "статья "), (r"\bпп\.\s*", "подпункт "), (r"\bп\.\s*", "пункт "), (r"\bч\.\s*", "часть ")]


def numbers(text: str) -> list[str]:
    """Номера статей из перечисления «88, 89» или из короткого диапазона «217–220»."""
    found = []
    for part in re.split(r"\s*(?:,|и)\s*", text):
        bounds = [b for b in re.split(r"\s*[-–]\s*", part) if b]
        if len(bounds) == 2 and all(b.isdigit() for b in bounds) and int(bounds[0]) < int(bounds[1]) <= int(bounds[0]) + 20:
            found += [str(n) for n in range(int(bounds[0]), int(bounds[1]) + 1)]
        else:
            found += bounds
    return found


def citations(text: str) -> set[tuple[str, str]]:
    """Пары (акт, статья) из текста. Статья относится к ближайшему акту в своей фразе; акт без статьи даёт (акт, "*")."""
    text = text or ""
    for pattern, word in SHORT:
        text = re.sub(pattern, word, text)
    found = set()
    for clause in re.split(r"[.;!?\n]\s+|\)\s*[,.]?\s*", text):
        acts = [(m.start(), f"{m.group('fz')}-ФЗ" if m.group("fz") else m.lastgroup) for m in ACT_RE.finditer(clause)]
        found |= {(act, "*") for _, act in acts}
        for m in ARTICLE_RE.finditer(clause) if acts else []:
            after = [act for start, act in acts if start >= m.start()]
            found |= {(after[0] if after else acts[-1][1], n) for n in numbers(m.group(1))}
    return found


def sources_ok(draft: str, declared: list[str], kb_pairs: set, kb_ids: set) -> bool:
    """Каждый заявленный источник и каждая статья, названная в черновике, есть в базе знаний."""
    named = citations(draft)
    for source in declared:
        if source not in kb_ids:
            if not citations(source):
                return False
            named |= citations(source)
    return named <= kb_pairs
