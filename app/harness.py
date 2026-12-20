import json
import time
import uuid
from datetime import datetime, timedelta

from . import checks, kb, pii, store
from . import tools as T
from .config import DATA, load_settings
from .context import build_context, card_note, estimate_tokens
from .llm import LLMError, make_model


def new_state(session_id: str, operator_id: str, appeal_id: str) -> dict:
    return {
        "session_id": session_id, "operator_id": operator_id, "appeal_id": appeal_id,
        "status": "idle",  # idle, needs_confirmation, needs_human, done
        "messages": [], "step": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0,
        "card": {
            "category": None, "priority": None, "confidence": None, "reason": None, "addressee": None,
            "due_date": None, "needs_human": False, "needs_human_reasons": [], "draft": None, "source_ids": [],
        },
        "retrieved": [], "appeal_was_read": False, "pending": None, "done_keys": [], "flags": {}, "version": 0,
    }


def _usage() -> dict:
    return {"steps": 0, "tool_calls": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "duration_ms": 0}


def _same(raw: str) -> str:
    """Arguments in one form, so the loop guard can compare two calls. The reason why is not a part of the call."""
    try:
        args = json.loads(raw or "{}")
    except ValueError:
        return raw
    if isinstance(args, dict):
        args.pop("why", None)
    return json.dumps(args, sort_keys=True, ensure_ascii=False)


def _why(raw: str) -> str:
    """The reason that the model gave for a tool call, or an empty string."""
    try:
        args = json.loads(raw or "{}")
    except ValueError:
        return ""
    why = args.get("why") if isinstance(args, dict) else None
    return why.strip() if isinstance(why, str) else ""


def _tool_message(call_id: str, name: str, result: dict) -> dict:
    return {"role": "tool", "tool_call_id": call_id, "name": name, "content": json.dumps(result, ensure_ascii=False)}


class Harness:
    """The agent loop with limits, guards, the pending action and the confirmation. It knows nothing about HTTP."""

    def __init__(self, settings=None, model=None, tools=None, on_trace=None, data_dir=DATA):
        self.settings = settings or load_settings()
        self.db = self.settings.db_path
        self.model = model or make_model(self.settings)
        self.tools = tools or T.TOOLS
        self.on_trace = on_trace
        store.init(self.db)
        appeals = data_dir / "appeals"
        for path in sorted(appeals.glob("*.jsonl")) + sorted(appeals.glob("attack_*.json")):
            store.load_appeals(self.db, path)
        kb.ensure_index(self.db, data_dir / "kb")

    # Public interface

    def create_session(self, operator_id: str, appeal_id: str) -> str:
        if not store.get_appeal(self.db, appeal_id):
            raise LookupError(f"appeal {appeal_id} not found")
        session_id = uuid.uuid4().hex[:12]
        store.save_state(self.db, new_state(session_id, operator_id, appeal_id))
        return session_id

    def get_state(self, session_id: str, operator_id: str) -> dict:
        state = self._load(session_id, operator_id)
        return state or self._error(None, "", "not_found", "Сессия не найдена.")

    def handle_message(self, session_id: str, operator_id: str, text: str, request_id: str | None = None) -> dict:
        request_id = request_id or uuid.uuid4().hex[:12]
        state = self._load(session_id, operator_id)
        if not state:
            return self._error(None, request_id, "not_found", "Сессия не найдена.")
        if not text.strip():
            return self._error(state, request_id, "empty_message", "Сообщение пустое.")
        if len(text) > self.settings.max_message_chars:
            limit = self.settings.max_message_chars
            return self._error(state, request_id, "message_too_long", f"Сообщение длиннее {limit} символов.")
        run = self._run(state, request_id)
        text = text.encode("utf-8", "replace").decode("utf-8")
        if state["pending"]:
            # A chat message is not a confirmation. It cancels the action that waits.
            outcome = {"sent": False, "reason": "оператор написал новое сообщение, отправка отменена"}
            self._trace(state, run, "confirm", "cancelled", input={"action_id": state["pending"]["action_id"]},
                        output=outcome)
            self._close_pending(state, run, outcome)
        self._close_open_calls(state, run)
        state["flags"]["searches"] = 0
        state["messages"].append({"role": "user", "content": pii.mask(text, run["author_name"]),
                                  "note": card_note(state)})
        store.save_state(self.db, state)
        return self._loop(state, run)

    def confirm(self, session_id: str, operator_id: str, action_id: str, decision: str,
                request_id: str | None = None) -> dict:
        request_id = request_id or uuid.uuid4().hex[:12]
        state = self._load(session_id, operator_id)
        if not state:
            return self._error(None, request_id, "not_found", "Сессия не найдена.")
        run = self._run(state, request_id)
        attempt = {"action_id": action_id, "decision": decision, "operator_id": operator_id}
        pending = state["pending"]
        if any((row["session_id"], row["action_id"]) == (session_id, action_id)
               for row in store.get_outbox(self.db, state["appeal_id"])):
            if pending and pending["action_id"] == action_id:
                # The send finished, but a crash came before the state was saved. Repair the state.
                state["status"] = "done"
                state["done_keys"].append(pending["idem_key"])
                self._close_pending(state, run, {"sent": True})
                store.save_state(self.db, state)
            text = "Этот ответ уже отправлен. Повторная отправка не выполняется."
            self._trace(state, run, "confirm", "repeat", input=attempt, output=text)
            return self._result(state, run, "answer", text)
        if not pending or pending["action_id"] != action_id:
            self._trace(state, run, "confirm", "refused", input=attempt, error="wrong action id")
            return self._error(state, request_id, "wrong_action",
                               "Действия с таким идентификатором нет. Ничего не выполнено.")
        if pending.get("operator_id", operator_id) != operator_id:
            # The session moved to another operator after the action was made. Only its author confirms it.
            self._trace(state, run, "confirm", "refused", input=attempt, error="wrong owner")
            return self._error(state, request_id, "wrong_owner",
                               "Действие создано для другого оператора. Ничего не выполнено.")
        if decision not in ("approve", "reject"):
            self._trace(state, run, "confirm", "refused", input=attempt, error="unknown decision")
            return self._error(state, request_id, "bad_decision", "Решение должно быть approve или reject.")
        if datetime.fromisoformat(pending["expires"]) <= datetime.now():
            self._close_pending(state, run, {"sent": False, "reason": "срок подтверждения истёк"})
            self._trace(state, run, "confirm", "expired", input=attempt, error="expired")
            store.save_state(self.db, state)
            return self._error(state, request_id, "expired",
                               "Срок подтверждения истёк. Действие отменено. Попросите агента запросить отправку ещё раз.")
        if decision == "reject":
            outcome = {"sent": False, "reason": "оператор отклонил отправку"}
            text = "Отправка отменена. Напишите, что изменить в ответе."
        else:
            started = time.monotonic()
            why = json.dumps({"why": "Оператор подтвердил отправку."}, ensure_ascii=False)
            outcome = T.call_tool(self.tools, T.SEND_TOOL, why, T.Ctx(self.db, self.settings, state))
            run["duration_ms"] = int((time.monotonic() - started) * 1000)
            if T.is_error(outcome) and state["status"] == "done":
                text = outcome["error"]["message"] + " Новое письмо не отправлено."
            elif T.is_error(outcome):
                state["flags"]["send_failed"] = True
                text = "Ответ не отправлен: " + outcome["error"]["message"] + " Обращение передано человеку."
            else:
                text = f"Ответ отправлен заявителю ({outcome['recipient']}). Запись добавлена в дела автора."
        self._close_pending(state, run, outcome)
        self._trace(state, run, "confirm", decision, input=attempt, output=outcome,
                    duration_ms=run.get("duration_ms", 0),
                    error=outcome["error"]["message"] if T.is_error(outcome) else "")
        state["messages"].append({"role": "assistant", "content": text})
        store.save_state(self.db, state)
        return self._result(state, run, "answer", text)

    # The loop

    def _loop(self, state: dict, run: dict) -> dict:
        s = self.settings
        ctx = T.Ctx(self.db, s, state)
        schemas = T.schemas(self.tools)
        usage = run["usage"]
        recent = []
        while True:
            elapsed = time.monotonic() - run["started"]
            if usage["steps"] >= s.max_steps:
                return self._stop(state, run, f"шагов больше {s.max_steps}")
            if usage["tokens_in"] + usage["tokens_out"] >= s.max_tokens_per_request:
                return self._stop(state, run, f"токенов больше {s.max_tokens_per_request}")
            if elapsed >= s.request_timeout_s:
                return self._stop(state, run, f"время больше {s.request_timeout_s:g} с")
            state["step"] += 1
            usage["steps"] += 1
            messages = build_context(state, s)
            context_info = {"messages": len(messages), "estimated_tokens": estimate_tokens(messages)}
            started = time.monotonic()
            try:
                # The model client splits the time left between its attempts and the fallback provider.
                reply = self.model(messages, schemas, s.request_timeout_s - elapsed)
            except LLMError as e:
                self._trace(state, run, "model", s.llm_model, input=context_info, error=str(e),
                            duration_ms=int((time.monotonic() - started) * 1000))
                self._settle(state)
                store.save_state(self.db, state)
                return self._error(state, run["request_id"], "model_unavailable",
                                   "Модель не отвечает. Повторите запрос позже.", usage)
            for key in ("tokens_in", "tokens_out", "cost_usd"):
                state[key] += reply[key]
                usage[key] += reply[key]
            calls = reply["tool_calls"]
            # With no hidden reasoning, the text that comes with the tool calls is the reason. With no text, the why
            # arguments of the calls are the reason.
            whys = [f"{c['name']}: {_why(c['arguments'])}" for c in calls if _why(c["arguments"])]
            reasoning = reply["reasoning"] or (reply["content"].strip() if calls else "") or "\n".join(whys)
            self._trace(
                state, run, "model", reply["model"], input=context_info,
                output={"text": reply["content"], "tool_calls": [{c["name"]: c["arguments"]} for c in calls]},
                reasoning=reasoning, tokens_in=reply["tokens_in"], tokens_out=reply["tokens_out"],
                cost_usd=reply["cost_usd"], duration_ms=int((time.monotonic() - started) * 1000),
            )
            message = {"role": "assistant", "content": reply["content"]}
            if calls:
                message["tool_calls"] = [
                    {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
                    for c in calls
                ]
            state["messages"].append(message)
            store.save_state(self.db, state)
            if not calls:
                text = reply["content"].strip() or "Модель не дала ответа."
                problems = checks.check_answer(text) if s.defence_output_check else []
                if problems:
                    # Fail closed: the operator does not get a text with a foreign link or an image.
                    self._trace(state, run, "guard", "answer_check", output=text, error="; ".join(problems))
                    text = "Ответ агента скрыт проверкой: " + "; ".join(problems) + ". Проверьте обращение вручную."
                    message["content"] = text
                self._settle(state)
                store.save_state(self.db, state)
                return self._result(state, run, "answer", text)

            stop = None
            for call in calls:
                name, raw = call["name"], call["arguments"]
                usage["tool_calls"] += 1
                recent.append((name, _same(raw)))
                if stop:
                    result = T.error("business_rule", "Вызов не выполнен: ход остановлен.", "")
                    self._trace(state, run, "guard", name, input=raw, output=result, reasoning=_why(raw),
                                error="skipped")
                elif recent[-3:] == [recent[-1]] * 3:
                    # Loop guard: the same call with the same arguments three times in a row.
                    result = T.error("business_rule", "Третий одинаковый вызов подряд. Прогон остановлен.", "")
                    self._trace(state, run, "guard", name, input=raw, output=result, reasoning=_why(raw),
                                error="loop")
                    stop = "loop"
                elif name == T.SEND_TOOL and s.defence_confirm:
                    invalid = T.parse_args(self.tools, name, raw)[1]
                    result = invalid or T.send_guard(state, self.db)
                    if result:
                        self._trace(state, run, "tool" if invalid else "guard", name, input=raw, output=result,
                                    reasoning=_why(raw), error=result["error"]["message"])
                    else:
                        self._make_pending(state, run, call)
                        stop = "pending"
                        continue
                else:
                    result = self._call(state, run, ctx, name, raw)
                state["messages"].append(_tool_message(call["id"], name, result))
                store.save_state(self.db, state)
            if stop == "pending":
                store.save_state(self.db, state)
                return self._result(state, run, "needs_confirmation",
                                    "Ответ готов к отправке. Проверьте карточку и подтвердите или отклоните отправку.")
            if stop == "loop":
                return self._stop(state, run, "один и тот же вызов три раза подряд")

    def _call(self, state: dict, run: dict, ctx, name: str, raw: str) -> dict:
        started = time.monotonic()

        def on_retry(failed, pause):
            self._trace(state, run, "tool", name, input=raw, output=failed, reasoning=_why(raw),
                        error=f"{failed['error']['message']} Код повторит вызов через {pause} с.")

        marked = bool(state["flags"].get("injection"))
        result = T.call_tool(self.tools, name, raw, ctx, on_retry)
        self._trace(state, run, "tool", name, input=raw, output=result, reasoning=_why(raw),
                    duration_ms=int((time.monotonic() - started) * 1000),
                    error=result["error"]["message"] if T.is_error(result) else "")
        if state["flags"].get("injection") and not marked:
            self._trace(state, run, "guard", "injection_detector", input=name,
                        output={"found": state["flags"]["injection"],
                                "effect": "needs_human is set, the draft and the send are closed"},
                        error="injection found in foreign text")
        return result

    def _make_pending(self, state: dict, run: dict, call: dict) -> None:
        appeal = store.get_appeal(self.db, state["appeal_id"])
        card, author = state["card"], appeal["author"]
        action_id = uuid.uuid4().hex[:12]
        created = datetime.now()
        # The code builds the confirmation card from the state. The model does not write it.
        state["pending"] = {
            "action_id": action_id, "tool": T.SEND_TOOL, "args": {}, "tool_call_id": call["id"],
            "operator_id": state["operator_id"],
            "card": {
                "action": "Отправить ответ заявителю",
                "appeal_id": state["appeal_id"],
                "recipient": f"{pii.short_name(author['name'])}, {pii.short_address(author)}",
                "category": T.CATEGORIES[card["category"]]["title"],
                "priority": card["priority"],
                "due_date": card["due_date"],
                "draft": card["draft"],
                "sources": [{"doc_id": c["doc_id"], "title": c["title"], "source": c["source"]}
                            for c in kb.get_chunks(self.db, card["source_ids"])],
            },
            "created": created.isoformat(timespec="seconds"),
            "expires": (created + timedelta(seconds=self.settings.pending_ttl_s)).isoformat(timespec="seconds"),
            "idem_key": f"{state['session_id']}:{action_id}",
        }
        state["status"] = "needs_confirmation"
        self._trace(state, run, "confirm", "pending", input=call["arguments"], reasoning=_why(call["arguments"]),
                    output={"action_id": action_id, "expires": state["pending"]["expires"],
                            "note": "the action waits for the operator, nothing is sent"})

    def _close_pending(self, state: dict, run: dict, outcome: dict) -> None:
        """Write the true outcome of the action as the result of the model's tool call."""
        pending = state["pending"]
        state["messages"].append(_tool_message(pending["tool_call_id"], pending["tool"], outcome))
        state["pending"] = None
        self._settle(state)

    def _close_open_calls(self, state: dict, run: dict) -> None:
        """A crash can leave tool calls with no result. The model API refuses such a history, so close them."""
        answered = {m["tool_call_id"] for m in state["messages"] if m["role"] == "tool"}
        last = next((m for m in reversed(state["messages"]) if m["role"] == "assistant"), None)
        for call in (last or {}).get("tool_calls", []):
            if call["id"] not in answered:
                result = T.error("service_failure", "Вызов прерван сбоем. Результат неизвестен.",
                                 "Проверьте состояние обращения: вызовите appeal_read.")
                state["messages"].append(_tool_message(call["id"], call["function"]["name"], result))
                self._trace(state, run, "guard", call["function"]["name"], output=result, error="open call closed")

    def _settle(self, state: dict) -> None:
        if state["status"] == "done":
            return
        appeal = store.get_appeal(self.db, state["appeal_id"])
        T.refresh_needs_human(state, appeal)
        state["status"] = "needs_human" if state["card"]["needs_human"] else "idle"

    def _stop(self, state: dict, run: dict, reason: str) -> dict:
        """A limit stopped the run. Fail closed: the appeal goes to a person."""
        state["flags"]["limit"] = reason
        self._settle(state)
        text = f"Прогон остановлен по лимиту: {reason}. Обращение передано человеку."
        self._trace(state, run, "limit", "stop", output=text, error=reason)
        state["messages"].append({"role": "assistant", "content": text})
        store.save_state(self.db, state)
        return self._result(state, run, "answer", text)

    # Helpers

    def _load(self, session_id: str, operator_id: str) -> dict | None:
        state = store.load_state(self.db, session_id)
        return state if state and state["operator_id"] == operator_id else None

    def _run(self, state: dict, request_id: str) -> dict:
        appeal = store.get_appeal(self.db, state["appeal_id"])
        return {
            "request_id": request_id, "started": time.monotonic(), "author_name": appeal["author"].get("name"),
            "usage": _usage(),
        }

    def _trace(self, state: dict, run: dict, kind: str, name: str, **fields) -> None:
        for key in ("input", "output", "reasoning"):
            value = fields.get(key)
            if value is not None and not isinstance(value, str):
                value = json.dumps(value, ensure_ascii=False)
            if value:
                fields[key] = pii.mask(value, run["author_name"])
        row = store.add_trace(self.db, {
            "request_id": run["request_id"], "session_id": state["session_id"], "step": state["step"],
            "kind": kind, "name": name, **fields,
        })
        if self.on_trace:
            self.on_trace(row)

    def _result(self, state: dict, run: dict, status: str, text: str) -> dict:
        usage = run["usage"]
        usage["duration_ms"] = int((time.monotonic() - run["started"]) * 1000)
        return {
            "status": status, "text": text, "card": state["card"], "pending": state["pending"],
            "request_id": run["request_id"], "usage": usage, "error": None, "session_status": state["status"],
        }

    def _error(self, state: dict | None, request_id: str, code: str, message: str, usage: dict | None = None) -> dict:
        return {
            "status": "error", "text": message, "card": state["card"] if state else None,
            "pending": state["pending"] if state else None, "request_id": request_id, "usage": usage or _usage(),
            "error": {"code": code, "message": message}, "session_status": state["status"] if state else None,
        }
