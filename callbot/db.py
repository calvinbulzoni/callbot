"""Tiny SQLite store. One file in data/callbot.db."""
import json
import sqlite3
import threading
import time
import uuid

from .config import DATA_DIR

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    task TEXT NOT NULL,
    company TEXT,
    goal TEXT,
    phone TEXT,
    brief_json TEXT,            -- sensitive values are redacted once the call is placed
    status TEXT NOT NULL,       -- draft | dialing | in_progress | done | failed
    rehearsal INTEGER DEFAULT 0,
    to_number TEXT,
    conversation_id TEXT,
    call_sid TEXT,
    summary TEXT,
    transcript_json TEXT,
    error TEXT,
    ended_at REAL
);
CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id TEXT NOT NULL,
    question TEXT NOT NULL,
    answer TEXT,
    asked_at REAL NOT NULL,
    answered_at REAL
);
CREATE INDEX IF NOT EXISTS idx_calls_conv ON calls(conversation_id);
"""

JSON_FIELDS = ("brief_json", "transcript_json")


class DB:
    def __init__(self, path=None):
        self.path = str(path or DATA_DIR / "callbot.db")
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def _row(self, r):
        if r is None:
            return None
        d = dict(r)
        for f in JSON_FIELDS:
            if d.get(f):
                d[f.removesuffix("_json")] = json.loads(d.pop(f))
            else:
                d.pop(f, None)
        return d

    # ----- calls -----
    def create_call(self, task: str, brief: dict) -> dict:
        cid = uuid.uuid4().hex[:12]
        with self.lock, self.conn:
            self.conn.execute(
                "INSERT INTO calls (id, created_at, task, company, goal, phone, brief_json, status) "
                "VALUES (?,?,?,?,?,?,?, 'draft')",
                (cid, time.time(), task, brief.get("company"), brief.get("goal"),
                 brief.get("phone_number"), json.dumps(brief)),
            )
        return self.get_call(cid)

    def update_call(self, cid: str, **fields):
        if not fields:
            return
        for f in ("brief", "transcript"):
            if f in fields:
                fields[f + "_json"] = json.dumps(fields.pop(f))
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.lock, self.conn:
            self.conn.execute(f"UPDATE calls SET {cols} WHERE id=?", (*fields.values(), cid))

    def get_call(self, cid: str) -> dict | None:
        return self._row(self.conn.execute("SELECT * FROM calls WHERE id=?", (cid,)).fetchone())

    def get_call_by_conversation(self, conv: str) -> dict | None:
        return self._row(self.conn.execute("SELECT * FROM calls WHERE conversation_id=?", (conv,)).fetchone())

    def list_calls(self, limit=50) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, created_at, task, company, goal, status, rehearsal, summary, ended_at "
            "FROM calls ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    def delete_call(self, cid: str):
        with self.lock, self.conn:
            self.conn.execute("DELETE FROM questions WHERE call_id=?", (cid,))
            self.conn.execute("DELETE FROM calls WHERE id=?", (cid,))

    # ----- questions -----
    def add_question(self, call_id: str, question: str) -> int:
        with self.lock, self.conn:
            cur = self.conn.execute(
                "INSERT INTO questions (call_id, question, asked_at) VALUES (?,?,?)",
                (call_id, question, time.time()),
            )
            return cur.lastrowid

    def answer_question(self, qid: int, answer: str) -> bool:
        with self.lock, self.conn:
            cur = self.conn.execute(
                "UPDATE questions SET answer=?, answered_at=? WHERE id=? AND answer IS NULL",
                (answer, time.time(), qid),
            )
            return cur.rowcount == 1

    def get_question(self, qid: int) -> dict | None:
        r = self.conn.execute("SELECT * FROM questions WHERE id=?", (qid,)).fetchone()
        return dict(r) if r else None

    def latest_question(self, call_id: str) -> dict | None:
        r = self.conn.execute(
            "SELECT * FROM questions WHERE call_id=? ORDER BY id DESC LIMIT 1", (call_id,)
        ).fetchone()
        return dict(r) if r else None

    def latest_open_question(self) -> dict | None:
        r = self.conn.execute(
            "SELECT q.* FROM questions q JOIN calls c ON c.id = q.call_id "
            "WHERE q.answer IS NULL AND c.status IN ('dialing', 'in_progress') "
            "ORDER BY q.id DESC LIMIT 1"
        ).fetchone()
        return dict(r) if r else None

    def questions_for(self, call_id: str) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM questions WHERE call_id=? ORDER BY id", (call_id,)).fetchall()
        return [dict(r) for r in rows]
