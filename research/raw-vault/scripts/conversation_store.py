"""SQLite adapter for durable local conversation history and explicit user notes."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from conversation import Memory, Turn

MAX_TURN_CHARS = 8192
MAX_MEMORY_CHARS = 4096


class ConversationStore:
    def __init__(self, path: Path | str):
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS turns (
                id INTEGER PRIMARY KEY,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                basis TEXT NOT NULL DEFAULT 'user_requested'
            );
        """)
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(memories)")}
        if "basis" not in columns:
            self.db.execute("ALTER TABLE memories ADD COLUMN basis TEXT NOT NULL DEFAULT 'user_requested'")
        self.db.commit()

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def add_turn(self, role: str, content: str) -> None:
        if role not in ("user", "assistant"):
            raise ValueError("Turn role must be user or assistant.")
        if not isinstance(content, str) or len(content) > MAX_TURN_CHARS:
            raise ValueError(f"A conversation turn must be text no longer than {MAX_TURN_CHARS} characters.")
        self.db.execute("INSERT INTO turns(role, content, created_at) VALUES (?, ?, ?)",
                        (role, content, self._now()))
        self.db.commit()

    def history(self, limit: int = 40) -> list[Turn]:
        rows = self.db.execute(
            "SELECT role, content FROM (SELECT id, role, content FROM turns ORDER BY id DESC LIMIT ?) ORDER BY id",
            (limit,),
        )
        return [Turn(row["role"], row["content"]) for row in rows]

    def add_memory(self, content: str) -> int:
        text = content.strip()
        if not text:
            raise ValueError("A memory cannot be empty.")
        if len(text) > MAX_MEMORY_CHARS:
            raise ValueError(f"A saved note cannot exceed {MAX_MEMORY_CHARS} characters.")
        cursor = self.db.execute("INSERT INTO memories(content, created_at, basis) VALUES (?, ?, ?)",
                                 (text, self._now(), "user_requested"))
        self.db.commit()
        return int(cursor.lastrowid)

    def memories(self) -> list[Memory]:
        rows = self.db.execute("SELECT id, content, created_at, basis FROM memories ORDER BY id")
        return [Memory(row["id"], row["content"], row["created_at"], row["basis"]) for row in rows]

    def forget(self, memory_id: int) -> bool:
        cursor = self.db.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        self.db.commit()
        return cursor.rowcount > 0

    def forget_all(self) -> int:
        cursor = self.db.execute("DELETE FROM memories")
        self.db.commit()
        return cursor.rowcount

    def clear_history(self) -> int:
        cursor = self.db.execute("DELETE FROM turns")
        self.db.commit()
        return cursor.rowcount

    def close(self) -> None:
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
