"""Terminal UI for offline, deterministic Raw Vault conversation."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from conversation import ConversationEngine, PickupContext, Reply
from conversation_store import ConversationStore

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DEFINITION = ROOT / "conversation.vault"
HELP = """You can speak naturally. Try:
  Hello. / What are you?
  Let's talk about memory.
  What is evidence?
  Calculate 19 * 23.
  What is 2 plus 3?
  Remember that I prefer concise explanations.
  What do you remember about explanations?
  Forget my preference for concise explanations.
  What do you think about this idea?
  Let's talk about trust. / Tell me more.
  Remember that a score is urgency times 3 plus age.
  Calculate score with urgency 4 and age 2.

Commands: /help, /memories, /clear (turns only), /quit.
This system is deterministic and offline; it does not use an LLM or network service."""


def _command(text: str, store: ConversationStore) -> str | None:
    """Handle small convenience commands; natural-language equivalents use the engine."""
    if text == "/help":
        return HELP
    if text == "/memories":
        memories = store.memories()
        return ("No persistent notes." if not memories else "Saved user-requested notes:\n" +
                "\n".join(f"[{item.id}] {item.content}" for item in memories))
    if text == "/clear":
        count = store.clear_history()
        return f"Cleared {count} conversation turns. Saved notes remain."
    if text == "/forget all":
        count = store.forget_all()
        return f"Deleted all {count} saved notes."
    if text.startswith("/forget "):
        value = text[len("/forget "):].strip()
        if value.isdecimal() and store.forget(int(value)):
            return f"Deleted saved note [{value}]."
        return "No saved note with that ID. Use /memories to list note IDs."
    if text.startswith("/remember "):
        content = text[len("/remember "):].strip()
        if not content:
            return "Write the note after /remember."
        if len(content) > 4096:
            return "Saved notes are limited to 4,096 characters."
        note_id = store.add_memory(content)
        return f"Saved note [{note_id}]: {content}"
    return None


def _apply_actions(reply: Reply, store: ConversationStore) -> str:
    if reply.forget_all:
        count = store.forget_all()
        return f"Deleted all {count} saved notes."
    if reply.memory_ids_to_forget:
        for memory_id in reply.memory_ids_to_forget:
            store.forget(memory_id)
        return reply.text
    if reply.memory_to_save is not None:
        memory_id = store.add_memory(reply.memory_to_save)
        follow_up = f" {reply.after_save.strip()}" if reply.after_save.strip() else ""
        return f"Saved note [{memory_id}]: {reply.memory_to_save}.{follow_up}"
    return reply.text


def run(database: Path, definition_path: Path = DEFAULT_DEFINITION, *, context_path: Path | None = None) -> int:
    definition = json.loads(definition_path.read_text(encoding="utf-8"))
    context = None
    if context_path is not None:
        context = PickupContext(json.loads(context_path.read_text(encoding="utf-8")))
    engine = ConversationEngine(definition, pickup_context=context)
    with ConversationStore(database) as store:
        print("Raw Vault conversation · deterministic · offline · no LLM")
        print(f"History and explicitly requested notes: {store.path}")
        print("Type /help for examples, /quit to exit.\n")
        while True:
            try:
                text = input("You> ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nVault> Conversation closed. Turns and saved notes remain on this computer.")
                return 0
            if not text:
                continue
            if len(text) > 8192:
                print("Vault> That message exceeds the 8,192-character local limit and was not stored.\n")
                continue
            if text.casefold() in ("/quit", "/exit", "goodbye"):
                print("Vault> Conversation closed. Turns and saved notes remain on this computer.")
                return 0
            command_result = _command(text, store)
            if command_result is not None:
                print(f"Vault> {command_result}\n")
                continue
            reply = engine.respond(text, store.history(), store.memories())
            answer = _apply_actions(reply, store)
            store.add_turn("user", text)
            store.add_turn("assistant", answer)
            print(f"Vault> {answer}\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Talk to Raw Vault using offline declared rules, with no LLM.")
    parser.add_argument("--db", type=Path, default=ROOT / "local" / "conversation.sqlite3",
                        help="SQLite file for local history and explicitly saved notes")
    parser.add_argument("--definitions", type=Path, default=DEFAULT_DEFINITION,
                        help="local conversation.vault rule/knowledge file")
    parser.add_argument("--context", type=Path, help="pickup identities and observed message and receipt records")
    args = parser.parse_args()
    try:
        return run(args.db, args.definitions, context_path=args.context)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
