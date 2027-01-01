"""SQLite storage with versioned, additive migrations."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

MIGRATIONS = [
    """
    CREATE TABLE conversations(
        id TEXT PRIMARY KEY, title TEXT NOT NULL, model TEXT,
        system_prompt TEXT NOT NULL DEFAULT '', pinned INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL, updated_at REAL NOT NULL,
        deleted_at REAL, source TEXT NOT NULL DEFAULT 'studio');
    CREATE TABLE messages(
        id TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        seq INTEGER NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL DEFAULT '',
        reasoning TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'complete',
        created_at REAL NOT NULL, turn_id TEXT, active INTEGER NOT NULL DEFAULT 1);
    CREATE INDEX ix_messages_conv ON messages(conversation_id, active, seq);
    -- Telemetry is a ledger: it has no foreign key, so editing, regenerating or
    -- deleting a chat never erases the record of work the model actually did.
    CREATE TABLE turns(
        id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, conversation_title TEXT,
        model TEXT, started_at REAL NOT NULL, first_token_at REAL, ended_at REAL,
        duration_ms REAL, ttft_ms REAL, prefill_ms REAL,
        prompt_tokens INTEGER, completion_tokens INTEGER, reasoning_tokens INTEGER,
        cached_tokens INTEGER, total_tokens INTEGER,
        tok_per_sec REAL, decode_tok_per_sec REAL, estimated_completion_tokens INTEGER,
        status TEXT NOT NULL, finish_reason TEXT, error TEXT, provenance TEXT NOT NULL,
        context_limit INTEGER, cold_start INTEGER, params TEXT, fingerprint TEXT UNIQUE,
        gpu_util_avg REAL, gpu_mem_used_max REAL, gpu_temp_max REAL, gpu_power_avg REAL,
        ram_used_max REAL, hw_samples INTEGER NOT NULL DEFAULT 0,
        source TEXT NOT NULL DEFAULT 'studio');
    CREATE INDEX ix_turns_started ON turns(started_at);
    CREATE INDEX ix_turns_conv ON turns(conversation_id);
    CREATE TABLE models(id TEXT PRIMARY KEY, max_ctx INTEGER, owned_by TEXT, last_seen REAL);
    CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE achievements(id TEXT PRIMARY KEY, unlocked_at REAL NOT NULL);
    """,
]
TABLES = ["conversations", "messages", "turns", "models", "settings", "achievements"]


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self._open()

    def _open(self) -> None:
        self.conn = sqlite3.connect(self.path, check_same_thread=False, timeout=10, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.migrate()

    def migrate(self) -> None:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise RuntimeError("The database was created by a newer EXTENSA STUDIO. Update the app.")
        if version and version < len(MIGRATIONS):
            self.backup_to(self.path.with_name(f"pre-upgrade-v{version}-{int(time.time())}.db"))
        for n in range(version, len(MIGRATIONS)):
            self.conn.executescript(f"BEGIN;{MIGRATIONS[n]};PRAGMA user_version={n + 1};COMMIT;")

    @contextmanager
    def tx(self):
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise

    def all(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args)]

    def one(self, sql: str, args=()) -> dict | None:
        rows = self.all(sql, args)
        return rows[0] if rows else None

    def run(self, sql: str, args=()) -> int:
        with self.lock:
            return self.conn.execute(sql, args).rowcount

    def insert(self, table: str, row: dict, conn=None, ignore=False) -> int:
        cols = ",".join(row)
        marks = ",".join("?" * len(row))
        sql = f"INSERT {'OR IGNORE ' if ignore else ''}INTO {table}({cols}) VALUES({marks})"
        if conn is not None:
            return conn.execute(sql, list(row.values())).rowcount
        return self.run(sql, list(row.values()))

    def get_setting(self, key: str, default=None):
        row = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return json.loads(row["value"]) if row else default

    def set_setting(self, key: str, value) -> None:
        self.run("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, json.dumps(value)))

    def backup_to(self, target: Path) -> None:
        dst = sqlite3.connect(target)
        try:
            with self.lock:
                self.conn.backup(dst)
        finally:
            dst.close()

    def restore_from(self, source: Path) -> Path:
        """Replace all data with a backup, after saving a safety copy of the current data."""
        src = sqlite3.connect(source)
        try:
            try:
                ok = src.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                ver = src.execute("PRAGMA user_version").fetchone()[0]
                names = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            except sqlite3.DatabaseError:
                raise ValueError("That file is not a readable EXTENSA STUDIO backup.")
            if not ok or not set(TABLES) <= names or not 1 <= ver <= len(MIGRATIONS):
                raise ValueError("That file is not a compatible EXTENSA STUDIO backup.")
            safety = self.path.with_name(f"before-restore-{int(time.time())}-{uuid.uuid4().hex[:6]}.db")
            with self.lock:
                self.backup_to(safety)
                src.backup(self.conn)
                self.migrate()
            return safety
        finally:
            src.close()

    def close(self) -> None:
        with self.lock:
            self.conn.close()
