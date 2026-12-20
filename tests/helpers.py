import json
from pathlib import Path

TEST_DATA = Path(__file__).parent / "data"
DRAFT = (
    "По вопросу о сроке проверки сообщаем: налоговый орган проводит камеральную проверку декларации 3-НДФЛ. "
    "После окончания проверки налог возвращается на счёт гражданина."
)


def reply(content="", calls=(), tokens_in=100, tokens_out=20):
    return {
        "content": content,
        "tool_calls": [
            {"id": f"call-{i}-{name}", "name": name,
             "arguments": json.dumps({"why": f"Тест: {name}.", **args}, ensure_ascii=False)}
            for i, (name, args) in enumerate(calls)
        ],
        "reasoning": "test reasoning", "tokens_in": tokens_in, "tokens_out": tokens_out,
        "cost_usd": 0.001, "model": "fake",
    }


def call(name, **args):
    return reply(calls=[(name, args)])


def say(text):
    return reply(content=text)


class FakeModel:
    """A scripted model. Each item is a reply or a function that gets the messages and returns a reply."""

    def __init__(self, script):
        self.script = list(script)
        self.inputs = []

    def __call__(self, messages, tools, timeout_s=None):
        self.inputs.append(messages)
        item = self.script.pop(0) if self.script else say("Готово.")
        return item(messages) if callable(item) else item


NORMAL_SCRIPT = [
    call("appeal_read"),
    call("appeal_set_triage", category="ndfl", priority="normal", confidence="high", reason="Вопрос о сроке проверки."),
    call("kb_search", query="камеральная проверка декларации 3-НДФЛ"),
    call("appeal_save_draft", text=DRAFT, source_ids=["ndfl-desk-audit"]),
    call("appeal_send_reply"),
]
