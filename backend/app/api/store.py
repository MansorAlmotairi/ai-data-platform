"""SQLite store for the web app: projects, uploaded files, jobs + progress events, conversations,
report archive and settings. (Data itself lives in each project's DuckDB file.)"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, status TEXT NOT NULL, error TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS files (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, filename TEXT NOT NULL, stored_name TEXT,
    size INTEGER NOT NULL, received INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL,
    params TEXT, result TEXT, error TEXT, progress REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL, finished_at TEXT);
CREATE TABLE IF NOT EXISTS job_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL, ts TEXT NOT NULL,
    step TEXT, message TEXT, progress REAL);
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, title TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL, question TEXT NOT NULL,
    answer TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reports (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, lang TEXT NOT NULL, kind TEXT NOT NULL,
    file TEXT NOT NULL, size INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS feedback (
    message_id INTEGER PRIMARY KEY, project_id TEXT NOT NULL, verdict TEXT NOT NULL, comment TEXT,
    status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_events_job ON job_events(job_id, id);
CREATE INDEX IF NOT EXISTS ix_messages_conv ON messages(conversation_id, id);
"""

JSON_FIELDS = {"params", "result", "answer", "period"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._con = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._con.row_factory = sqlite3.Row
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.execute("PRAGMA foreign_keys=ON")
        self._con.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        cols = {r[1] for r in self._con.execute("PRAGMA table_info(reports)").fetchall()}
        if "period" not in cols:  # added in version 0.7: the report's period (JSON) or NULL for all data
            self._con.execute("ALTER TABLE reports ADD COLUMN period TEXT")

    def close(self) -> None:
        self._con.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._con.execute("BEGIN")
            try:
                yield self._con
                self._con.execute("COMMIT")
            except BaseException:
                self._con.execute("ROLLBACK")
                raise

    def q(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            return [self._row(r) for r in self._con.execute(sql, args).fetchall()]

    def one(self, sql: str, args: tuple = ()) -> dict | None:
        rows = self.q(sql, args)
        return rows[0] if rows else None

    def run(self, sql: str, args: tuple = ()) -> int:
        with self._lock:
            return self._con.execute(sql, args).rowcount

    @staticmethod
    def _row(r: sqlite3.Row) -> dict:
        d = dict(r)
        for k in JSON_FIELDS & d.keys():
            if d[k] is not None:
                d[k] = json.loads(d[k])
        return d

    # ------------------------------------------------------------- projects
    def create_project(self, pid: str, name: str) -> dict:
        t = now()
        self.run("INSERT INTO projects VALUES (?,?,?,?,?,?)", (pid, name, "new", None, t, t))
        return self.project(pid)

    def project(self, pid: str) -> dict | None:
        return self.one("SELECT * FROM projects WHERE id = ?", (pid,))

    def projects(self) -> list[dict]:
        return self.q("SELECT * FROM projects ORDER BY created_at DESC")

    def set_project(self, pid: str, **fields: Any) -> None:
        fields["updated_at"] = now()
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.run(f"UPDATE projects SET {cols} WHERE id = ?", (*fields.values(), pid))

    def delete_project(self, pid: str) -> None:
        with self.tx() as con:
            convs = [r[0] for r in con.execute("SELECT id FROM conversations WHERE project_id = ?", (pid,))]
            for c in convs:
                con.execute("DELETE FROM messages WHERE conversation_id = ?", (c,))
            jobs = [r[0] for r in con.execute("SELECT id FROM jobs WHERE project_id = ?", (pid,))]
            for j in jobs:
                con.execute("DELETE FROM job_events WHERE job_id = ?", (j,))
            for table in ("conversations", "jobs", "files", "reports"):
                con.execute(f"DELETE FROM {table} WHERE project_id = ?", (pid,))
            con.execute("DELETE FROM projects WHERE id = ?", (pid,))

    # ------------------------------------------------------------------ files
    def files(self, pid: str) -> list[dict]:
        return self.q("SELECT * FROM files WHERE project_id = ? ORDER BY created_at", (pid,))

    # ------------------------------------------------------------------- jobs
    def create_job(self, pid: str, kind: str, params: dict) -> dict:
        jid = new_id()
        self.run("INSERT INTO jobs (id, project_id, kind, status, params, created_at) VALUES (?,?,?,?,?,?)",
                 (jid, pid, kind, "queued", json.dumps(params, ensure_ascii=False), now()))
        return self.job(jid)

    def job(self, jid: str) -> dict | None:
        return self.one("SELECT * FROM jobs WHERE id = ?", (jid,))

    def jobs(self, pid: str) -> list[dict]:
        return self.q("SELECT * FROM jobs WHERE project_id = ? ORDER BY created_at DESC", (pid,))

    def set_job(self, jid: str, **fields: Any) -> None:
        for k in JSON_FIELDS & fields.keys():
            fields[k] = json.dumps(fields[k], ensure_ascii=False, default=str)
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.run(f"UPDATE jobs SET {cols} WHERE id = ?", (*fields.values(), jid))

    def add_event(self, jid: str, step: str, message: str, progress: float) -> None:
        self.run("INSERT INTO job_events (job_id, ts, step, message, progress) VALUES (?,?,?,?,?)",
                 (jid, now(), step, message, progress))

    def events(self, jid: str, after: int = 0) -> list[dict]:
        return self.q("SELECT * FROM job_events WHERE job_id = ? AND id > ? ORDER BY id", (jid, after))

    def fail_interrupted(self) -> None:
        """Jobs that were running when the server stopped can never finish."""
        self.run("UPDATE jobs SET status = 'failed', error = 'interrupted (server restarted)', finished_at = ? "
                 "WHERE status IN ('queued', 'running')", (now(),))
        self.run("UPDATE projects SET status = 'failed', error = 'analysis interrupted (server restarted)' "
                 "WHERE status = 'analyzing'")

    # ---------------------------------------------------------- conversations
    def conversations(self, pid: str) -> list[dict]:
        return self.q("SELECT * FROM conversations WHERE project_id = ? ORDER BY updated_at DESC", (pid,))

    def conversation(self, cid: str) -> dict | None:
        return self.one("SELECT * FROM conversations WHERE id = ?", (cid,))

    def create_conversation(self, pid: str, title: str | None) -> dict:
        cid, t = new_id(), now()
        self.run("INSERT INTO conversations VALUES (?,?,?,?,?)", (cid, pid, title, t, t))
        return self.conversation(cid)

    def messages(self, cid: str) -> list[dict]:
        return self.q("SELECT * FROM messages WHERE conversation_id = ? ORDER BY id", (cid,))

    def add_message(self, cid: str, question: str, answer: dict) -> dict:
        with self.tx() as con:
            cur = con.execute("INSERT INTO messages (conversation_id, question, answer, created_at) VALUES (?,?,?,?)",
                              (cid, question, json.dumps(answer, ensure_ascii=False, default=str), now()))
            con.execute("UPDATE conversations SET updated_at = ?, title = COALESCE(title, ?) WHERE id = ?",
                        (now(), question[:80], cid))
            mid = cur.lastrowid
        return self.one("SELECT * FROM messages WHERE id = ?", (mid,))

    # ---------------------------------------------------------------- feedback
    def set_feedback(self, pid: str, mid: int, verdict: str, comment: str | None) -> dict:
        t = now()
        self.run("INSERT INTO feedback (message_id, project_id, verdict, comment, status, created_at, updated_at) "
                 "VALUES (?,?,?,?, 'open', ?, ?) ON CONFLICT(message_id) DO UPDATE SET verdict = excluded.verdict, "
                 "comment = excluded.comment, status = 'open', updated_at = excluded.updated_at",
                 (mid, pid, verdict, comment, t, t))
        return self.one("SELECT * FROM feedback WHERE message_id = ?", (mid,))

    def feedback_list(self, pid: str | None = None, verdict: str | None = None) -> list[dict]:
        sql = ("SELECT f.*, m.question, m.answer, m.conversation_id, p.name AS project_name FROM feedback f "
               "JOIN messages m ON m.id = f.message_id LEFT JOIN projects p ON p.id = f.project_id WHERE 1=1")
        args: list = []
        if pid:
            sql += " AND f.project_id = ?"
            args.append(pid)
        if verdict:
            sql += " AND f.verdict = ?"
            args.append(verdict)
        return self.q(sql + " ORDER BY f.updated_at DESC", tuple(args))

    def set_feedback_status(self, mid: int, status: str) -> None:
        self.run("UPDATE feedback SET status = ?, updated_at = ? WHERE message_id = ?", (status, now(), mid))

    def message_feedback(self, cid: str) -> dict:
        rows = self.q("SELECT f.message_id, f.verdict, f.comment FROM feedback f JOIN messages m ON m.id = f.message_id "
                      "WHERE m.conversation_id = ?", (cid,))
        return {r["message_id"]: {"verdict": r["verdict"], "comment": r["comment"]} for r in rows}

    def delete_conversation(self, cid: str) -> None:
        with self.tx() as con:
            con.execute("DELETE FROM feedback WHERE message_id IN (SELECT id FROM messages WHERE conversation_id = ?)", (cid,))
            con.execute("DELETE FROM messages WHERE conversation_id = ?", (cid,))
            con.execute("DELETE FROM conversations WHERE id = ?", (cid,))

    # ---------------------------------------------------------------- settings
    def setting(self, key: str) -> str | None:
        row = self.one("SELECT value FROM settings WHERE key = ?", (key,))
        return row["value"] if row else None

    def set_setting(self, key: str, value: str | None) -> None:
        if value is None:
            self.run("DELETE FROM settings WHERE key = ?", (key,))
        else:
            self.run("INSERT INTO settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
