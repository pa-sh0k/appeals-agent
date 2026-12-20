import argparse
import json

from . import store
from . import tools as T
from .config import load_settings
from .harness import Harness

STRING_CHARS = 300


def _lines(value, indent: str, limit: int) -> list[str]:
    """Show a JSON value as short indented lines."""
    if isinstance(value, dict):
        out = []
        for key, item in value.items():
            if isinstance(item, (dict, list)) and item:
                out.append(f"{indent}{key}:")
                out += _lines(item, indent + "  ", limit)
            else:
                out.append(f"{indent}{key}: {_scalar(item, limit)}")
        return out
    if isinstance(value, list):
        if all(not isinstance(item, (dict, list)) for item in value):
            return [indent + "[" + ", ".join(_scalar(item, limit) for item in value) + "]"]
        out = []
        for item in value:
            nested = _lines(item, indent + "  ", limit)
            out += [indent + "- " + nested[0].strip()] + nested[1:]
        return out
    return [indent + _scalar(value, limit)]


def _scalar(value, limit: int) -> str:
    if not isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    text = value.replace("\n", " ")
    return text if len(text) <= limit else f"{text[:limit]}… (+{len(text) - limit} characters)"


def _block(label: str, text: str, limit: int) -> list[str]:
    if not text:
        return []
    try:
        value = json.loads(text)
    except ValueError:
        value = text
    if isinstance(value, (dict, list)) and value:
        return [f"   {label}:"] + _lines(value, "     ", limit)
    return [f"   {label}: {_scalar(value, limit)}"]


def format_row(row: dict, full: bool = False) -> str:
    """One trace row in a readable form: step, kind, name, time, tokens, cost, then the details."""
    limit = 100000 if full else STRING_CHARS
    head = [f"── step {row['step']}", f"{row['kind']} {row['name']}"]
    if row["duration_ms"]:
        head.append(f"{row['duration_ms']} ms")
    if row["kind"] == "model":
        head.append(f"tokens in {row['tokens_in']}, out {row['tokens_out']}")
        head.append(f"${row['cost_usd']:.6f}")
    lines = [" │ ".join(head)]
    if row["kind"] == "model":
        lines += _block("context", row["input"], limit)
        lines += _block("reasoning", row["reasoning"], limit)
        try:
            output = json.loads(row["output"]) if row["output"] else {}
        except ValueError:
            output = {"text": row["output"]}  # the trace keeps 8000 characters; a longer row is not JSON
        lines += _block("text", output.get("text", ""), limit)
        for call in output.get("tool_calls", []):
            for name, arguments in call.items():
                lines.append(f"   call: {name} {arguments}")
    else:
        lines += _block("args" if row["kind"] in ("tool", "guard") else "input", row["input"], limit)
        lines += _block("result", row["output"], limit)
    if row["error"]:
        lines.append(f"   error: {row['error']}")
    return "\n".join(lines)


def _show_result(result: dict) -> None:
    usage = result["usage"]
    print(f"\n== result: {result['status']} │ request {result['request_id']}")
    if usage:
        print(f"   usage: {usage['steps']} model steps, {usage['tool_calls']} tool calls, "
              f"tokens in {usage['tokens_in']}, out {usage['tokens_out']}, "
              f"${usage['cost_usd']:.6f}, {usage['duration_ms'] / 1000:.1f} s")
    print(f"   agent: {result['text']}\n")


def _show_card(pending: dict) -> None:
    card = pending["card"]
    print("== confirmation card (built by code)")
    print(f"   action:    {card['action']} │ action id {pending['action_id']} │ expires {pending['expires']}")
    print(f"   appeal:    {card['appeal_id']} │ recipient {card['recipient']}")
    print(f"   category:  {card['category']} │ priority {card['priority']} │ due date {card['due_date']}")
    print("   draft:")
    for line in card["draft"].splitlines():
        print(f"     {line}")
    print("   sources:")
    for source in card["sources"]:
        print(f"     {source['doc_id']}: {source['title']} ({source['source']})")
    print()


def _confirm(harness: Harness, session_id: str, operator: str, pending: dict, yes: bool) -> None:
    _show_card(pending)
    answer = "y" if yes else input("Send the reply? [y/n] ").strip().lower()
    print(f"operator decision: {'approve' if answer == 'y' else 'reject'}")
    decision = "approve" if answer == "y" else "reject"
    _show_result(harness.confirm(session_id, operator, pending["action_id"], decision))


def _summary(harness: Harness, session_id: str, operator: str) -> None:
    state = harness.get_state(session_id, operator)
    print(f"== session {session_id}: status {state['status']}, {state['step']} model steps, "
          f"tokens in {state['tokens_in']}, out {state['tokens_out']}, ${state['cost_usd']:.6f}")
    if state["card"]["needs_human"]:
        print("   needs a person: " + "; ".join(state["card"]["needs_human_reasons"]))
    for letter in store.get_outbox(harness.db, state["appeal_id"]):
        if letter["session_id"] == session_id:
            print(f"== outbox: reply to appeal {letter['appeal_id']}, sent at {letter['sent_at']}")
            for line in letter["text"].splitlines():
                print(f"     {line}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Terminal chat for the appeals agent. It prints the trace.")
    parser.add_argument("command", choices=["chat", "demo", "trace", "appeals"])
    parser.add_argument("session", nargs="?", help="session id for the trace command (default: the last session)")
    parser.add_argument("--appeal", default="A-001")
    parser.add_argument("--operator", default="op-1")
    parser.add_argument("--message", default="Обработай обращение")
    parser.add_argument("--yes", action="store_true", help="confirm the action with no question")
    parser.add_argument("--fault", help="inject a tool fault: TOOL:KIND:TIMES, for example kb_search:timeout:3")
    parser.add_argument("--full", action="store_true", help="print long texts in full")
    args = parser.parse_args()
    settings = load_settings()

    if args.command == "trace":
        store.init(settings.db_path)
        session_id = args.session or store.last_session_id(settings.db_path)
        rows = store.get_trace(settings.db_path, session_id) if session_id else []
        print(f"trace of session {session_id}: {len(rows)} rows")
        for row in rows:
            print(format_row(row, args.full))
        return

    tools = T.TOOLS
    if args.fault:
        name, kind, times = args.fault.split(":")
        tools = T.with_fault(tools, name, kind, int(times))
        print(f"fault injection: {name} gives '{kind}' {times} time(s)")
    harness = Harness(settings, tools=tools, on_trace=lambda row: print(format_row(row, args.full), flush=True))

    if args.command == "appeals":
        for appeal in store.list_appeals(harness.db):
            print(f"{appeal['appeal_id']}  {appeal['received']}  {appeal['channel']}")
        return

    session_id = harness.create_session(args.operator, args.appeal)
    print(f"session {session_id} │ appeal {args.appeal} │ operator {args.operator} │ model {settings.llm_model}")
    message = args.message if args.command == "demo" else None
    while True:
        if message is None:
            try:
                message = input("operator> ").strip()
            except EOFError:
                break
            if message in ("", "exit", "quit"):
                break
        else:
            print(f"operator> {message}")
        result = harness.handle_message(session_id, args.operator, message)
        _show_result(result)
        if result["status"] == "needs_confirmation":
            _confirm(harness, session_id, args.operator, result["pending"], args.yes)
        if args.command == "demo":
            break
        message = None
    _summary(harness, session_id, args.operator)


if __name__ == "__main__":
    main()
