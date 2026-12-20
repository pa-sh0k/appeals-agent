import argparse

from . import store
from .config import load_settings
from .harness import Harness

STRING_CHARS = 300


def _short(text: str, full: bool) -> str:
    text = text.replace("\n", " ")
    if full or len(text) <= STRING_CHARS:
        return text
    return f"{text[:STRING_CHARS]}… (+{len(text) - STRING_CHARS} characters)"


def format_row(row: dict, full: bool = False) -> str:
    head = [f"── step {row['step']}", f"{row['kind']} {row['name']}", f"{row['duration_ms']} ms"]
    if row["kind"] == "model":
        head += [f"tokens in {row['tokens_in']}, out {row['tokens_out']}", f"${row['cost_usd']:.6f}"]
    lines = [" │ ".join(head)]
    for key in ("reasoning", "input", "output", "error"):
        if row[key]:
            lines.append(f"   {key}: {_short(row[key], full)}")
    return "\n".join(lines)


def chat(harness: Harness, operator: str, appeal_id: str) -> None:
    session_id = harness.create_session(operator, appeal_id)
    print(f"session {session_id} │ appeal {appeal_id} │ operator {operator} │ model {harness.settings.llm_model}")
    while True:
        try:
            message = input("operator> ").strip()
        except EOFError:
            break
        if message in ("", "exit", "quit"):
            break
        result = harness.handle_message(session_id, operator, message)
        print(f"\nagent [{result['status']}]: {result['text']}\n")
        if result["status"] == "needs_confirmation":
            card = result["pending"]["card"]
            print(f"   recipient: {card['recipient']}\n   draft:\n{card['draft']}\n")
            decision = "approve" if input("Send the reply? [y/n] ").strip().lower() == "y" else "reject"
            result = harness.confirm(session_id, operator, result["pending"]["action_id"], decision)
            print(f"\nagent [{result['status']}]: {result['text']}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Terminal chat for the appeals agent. It prints the trace.")
    parser.add_argument("command", choices=["chat", "trace"])
    parser.add_argument("session", nargs="?", help="session id for the trace command (default: the last session)")
    parser.add_argument("--appeal", default="A-001")
    parser.add_argument("--operator", default="op-1")
    parser.add_argument("--full", action="store_true", help="print long texts in full")
    args = parser.parse_args()
    settings = load_settings()
    if args.command == "chat":
        harness = Harness(settings, on_trace=lambda row: print(format_row(row, args.full), flush=True))
        chat(harness, args.operator, args.appeal)
        return
    store.init(settings.db_path)
    session_id = args.session or store.last_session_id(settings.db_path)
    rows = store.get_trace(settings.db_path, session_id) if session_id else []
    print(f"trace of session {session_id}: {len(rows)} rows")
    for row in rows:
        print(format_row(row, args.full))


if __name__ == "__main__":
    main()
