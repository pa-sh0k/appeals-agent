import json
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException

from . import kb, pii, store, views
from . import tools as T
from .config import ROOT, load_settings
from .harness import Harness

# Error codes of the harness and of this layer, with their HTTP status.
HTTP_STATUS = {
    "unauthorized": 401, "not_found": 404, "busy": 409, "wrong_action": 409, "wrong_owner": 409, "expired": 409,
    "empty_message": 422, "message_too_long": 422, "bad_decision": 422, "bad_request": 422,
    "rate_limit": 429, "model_unavailable": 503, "internal": 500,
}
NO_TOKEN = "Нужен заголовок Authorization: Bearer <токен оператора>."
UI_DIR = ROOT / "web" / "dist"  # the built operator interface; `make ui` makes it


class NewSession(BaseModel):
    model_config = ConfigDict(extra="forbid")
    appeal_id: str = Field(min_length=1, max_length=50)


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action_id: str = Field(min_length=1, max_length=50)
    decision: Literal["approve", "reject"]


class Limits:
    """Rate limit per operator and one request at a time per session. Both live in the memory of one process."""

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self.calls = defaultdict(deque)
        self.busy = set()
        self.lock = threading.Lock()

    def allow(self, operator_id: str) -> bool:
        now = time.monotonic()
        with self.lock:
            calls = self.calls[operator_id]
            while calls and now - calls[0] > 60:
                calls.popleft()
            if len(calls) >= self.per_minute:
                return False
            calls.append(now)
            return True

    def take(self, session_id: str) -> bool:
        with self.lock:
            if session_id in self.busy:
                return False
            self.busy.add(session_id)
            return True

    def free(self, session_id: str) -> None:
        with self.lock:
            self.busy.discard(session_id)


def fail(request_id: str, code: str, message: str, extra: dict | None = None) -> tuple[int, dict]:
    return HTTP_STATUS[code], {"status": "error", **(extra or {}), "error": {"code": code, "message": message},
                               "request_id": request_id}


def from_result(result: dict) -> tuple[int, dict]:
    """Turn a harness result into a response. The API never reads the model text to decide anything."""
    if result["status"] == "error":
        return fail(result["request_id"], result["error"]["code"], result["error"]["message"],
                    {"session_status": result["session_status"]})
    body = {key: result[key] for key in ("status", "text", "card", "pending", "usage", "session_status")}
    return 200, {**body, "request_id": result["request_id"]}


def respond(code: int, body: dict, replay: bool = False) -> JSONResponse:
    headers = {"X-Request-ID": body["request_id"]}
    if replay:
        headers["Idempotent-Replay"] = "true"
    return JSONResponse(body, status_code=code, headers=headers)


def public_state(state: dict) -> dict:
    """What the operator sees of a session: status, card, pending action and the dialogue without tool data."""
    # The short reason that comes with tool calls is for the trace, not for the dialogue with the operator.
    history = [{"role": m["role"], "text": m["content"]} for m in state["messages"]
               if m["role"] in ("user", "assistant") and m.get("content") and not m.get("tool_calls")]
    return {
        "session_id": state["session_id"], "appeal_id": state["appeal_id"], "session_status": state["status"],
        "card": state["card"], "pending": state["pending"], "history": history, "steps": state["step"],
        "tokens_in": state["tokens_in"], "tokens_out": state["tokens_out"], "cost_usd": round(state["cost_usd"], 6),
    }


def create_app(harness: Harness | None = None, ui_dir: Path = UI_DIR) -> FastAPI:
    harness = harness or Harness(load_settings())
    settings = harness.settings
    limits = Limits(settings.rate_limit_per_min)
    app = FastAPI(title="Appeals agent", docs_url="/docs", redoc_url=None)
    app.state.harness = harness

    @app.middleware("http")
    async def add_request_id(request: Request, call_next):
        request.state.request_id = uuid.uuid4().hex[:12]
        return await call_next(request)

    @app.exception_handler(RequestValidationError)
    def bad_request(request: Request, exc: RequestValidationError):
        fields = ", ".join(".".join(str(p) for p in e["loc"] if p != "body") or "body" for e in exc.errors())
        return respond(*fail(request.state.request_id, "bad_request", f"Неверное тело запроса. Проверьте поля: {fields}."))

    @app.exception_handler(HTTPException)
    def http_error(request: Request, exc: HTTPException):
        code, body = fail(request.state.request_id, "not_found" if exc.status_code == 404 else "bad_request",
                          "Такого адреса нет." if exc.status_code == 404 else "Неверный запрос.")
        return respond(exc.status_code, body)

    @app.exception_handler(Exception)
    def internal(request: Request, exc: Exception):
        # No stack trace goes to the client. The request id finds the request in the log.
        print(f"request {request.state.request_id}: {type(exc).__name__}: {exc}", flush=True)
        return respond(*fail(request.state.request_id, "internal", "Внутренняя ошибка сервиса. Повторите запрос позже."))

    def operator_of(authorization: str | None) -> str | None:
        scheme, _, token = (authorization or "").partition(" ")
        return settings.operator_tokens.get(token.strip()) if scheme.lower() == "bearer" else None

    def owns(operator_id: str, session_id: str) -> bool:
        state = store.load_state(harness.db, session_id)
        return bool(state) and state["operator_id"] == operator_id

    def guarded(request: Request, authorization, idempotency_key, session_id, work) -> JSONResponse:
        """The checks of each POST route: operator, rate limit, owner, saved answer, one request per session."""
        rid = request.state.request_id
        operator_id = operator_of(authorization)
        if not operator_id:
            return respond(*fail(rid, "unauthorized", NO_TOKEN))
        if not limits.allow(operator_id):
            return respond(*fail(rid, "rate_limit", f"Больше {settings.rate_limit_per_min} запросов в минуту. "
                                                    "Повторите позже."))
        if session_id and not owns(operator_id, session_id):
            return respond(*fail(rid, "not_found", "Сессия не найдена."))
        key = f"api:{operator_id}:{request.url.path}:{idempotency_key}" if idempotency_key else None
        saved = store.get_saved(harness.db, key) if key else None
        if saved:
            return respond(saved["code"], saved["body"], replay=True)
        lock = session_id or f"new:{operator_id}"
        if not limits.take(lock):
            return respond(*fail(rid, "busy", "Сессия занята другим запросом. Дождитесь ответа и повторите."))
        try:
            code, body = work(operator_id, rid)
            if key and code < 300:
                store.save_result(harness.db, key, {"code": code, "body": body})
        finally:
            limits.free(lock)
        return respond(code, body)

    @app.get("/health")
    def health(request: Request):
        store.load_state(harness.db, "")  # the database answers
        return respond(200, {"status": "ok", "model": settings.llm_model, "request_id": request.state.request_id})

    @app.post("/sessions")
    def new_session(body: NewSession, request: Request, authorization: str | None = Header(None),
                    idempotency_key: str | None = Header(None)):
        def work(operator_id, rid):
            try:
                session_id = harness.create_session(operator_id, body.appeal_id)
            except LookupError:
                return fail(rid, "not_found", f"Обращение {body.appeal_id} не найдено.")
            return 201, {"status": "answer", "text": "Сессия создана.", "session_id": session_id,
                         "appeal_id": body.appeal_id, "session_status": "idle", "request_id": rid}
        return guarded(request, authorization, idempotency_key, None, work)

    @app.post("/sessions/{session_id}/messages")
    def message(session_id: str, body: Message, request: Request, authorization: str | None = Header(None),
                idempotency_key: str | None = Header(None)):
        def work(operator_id, rid):
            return from_result(harness.handle_message(session_id, operator_id, body.text, rid))
        return guarded(request, authorization, idempotency_key, session_id, work)

    @app.post("/sessions/{session_id}/confirm")
    def confirm(session_id: str, body: Decision, request: Request, authorization: str | None = Header(None),
                idempotency_key: str | None = Header(None)):
        def work(operator_id, rid):
            return from_result(harness.confirm(session_id, operator_id, body.action_id, body.decision, rid))
        return guarded(request, authorization, idempotency_key, session_id, work)

    @app.get("/sessions/{session_id}")
    def get_session(session_id: str, request: Request, authorization: str | None = Header(None)):
        rid = request.state.request_id
        operator_id = operator_of(authorization)
        if not operator_id:
            return respond(*fail(rid, "unauthorized", NO_TOKEN))
        state = harness.get_state(session_id, operator_id)
        if state.get("status") == "error":
            return respond(*fail(rid, "not_found", "Сессия не найдена."))
        status = "needs_confirmation" if state["pending"] else "answer"
        # The display forms of two card fields: the title of the category and the sources of the draft.
        card = state["card"]
        shown = {"category_title": T.CATEGORIES[card["category"]]["title"] if card["category"] else None,
                 "sources": [{"doc_id": c["doc_id"], "title": c["title"], "source": c["source"]}
                             for c in kb.get_chunks(harness.db, card["source_ids"])]}
        return respond(200, {"status": status, "session": {**public_state(state), **shown}, "request_id": rid})

    # Read-only routes for the operator interface

    def read(request: Request, authorization, work, missing: str) -> JSONResponse:
        """The check of each route below: the operator. `work` gives the body, or None for 404."""
        rid = request.state.request_id
        operator_id = operator_of(authorization)
        if not operator_id:
            return respond(*fail(rid, "unauthorized", NO_TOKEN))
        body = work(operator_id)
        if body is None:
            return respond(*fail(rid, "not_found", missing))
        return respond(200, {"status": "answer", **body, "request_id": rid})

    def appeal_view(operator_id: str, appeal_id: str) -> dict | None:
        """The appeal with masked personal data, and the newest session of this operator for it."""
        appeal = store.get_appeal(harness.db, appeal_id)
        if not appeal:
            return None
        with store.connect(harness.db) as conn:
            row = conn.execute(
                "SELECT session_id, state FROM sessions WHERE operator_id = ? AND appeal_id = ?"
                " ORDER BY updated DESC, rowid DESC LIMIT 1", (operator_id, appeal_id)).fetchone()
        card = json.loads(row["state"])["card"] if row else {}
        due = card.get("due_date") or T.due_date(appeal["received"], None).isoformat()
        return {"appeal": {
            "appeal_id": appeal_id, "received": appeal["received"], "channel": appeal["channel"],
            "due_date": due, "days_left": (date.fromisoformat(due) - settings.current_date()).days,
            "has_return_address": T.has_return_address(appeal),
            "text": pii.mask(appeal["text"], appeal["author"].get("name"))[:T.APPEAL_TEXT_CHARS],
            "session_id": row["session_id"] if row else None,
        }}

    @app.get("/queue")
    def queue(request: Request, authorization: str | None = Header(None)):
        return read(request, authorization,
                    lambda operator_id: {"rows": views.queue_rows(harness.db, settings.current_date())}, "")

    @app.get("/appeals/{appeal_id}")
    def get_appeal(appeal_id: str, request: Request, authorization: str | None = Header(None)):
        return read(request, authorization, lambda operator_id: appeal_view(operator_id, appeal_id),
                    f"Обращение {appeal_id} не найдено.")

    @app.get("/sessions/{session_id}/trace")
    def trace(session_id: str, request: Request, authorization: str | None = Header(None)):
        def work(operator_id):
            view = views.trace_view(harness.db, session_id, operator_id)
            return {"trace": view} if view else None
        return read(request, authorization, work, "Сессия не найдена.")

    # The interface is static files. The API routes above keep their paths.
    if (Path(ui_dir) / "index.html").is_file():
        app.mount("/", StaticFiles(directory=ui_dir, html=True), name="ui")

    return app
