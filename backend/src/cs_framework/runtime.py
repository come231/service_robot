"""Durable framework workflow state, independent of any business database.

Sensitive calls are claimed once. An uncertain external outcome is never retried
automatically; adapters must persist the supplied idempotency key themselves.
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path


class WorkflowConflict(ValueError):
    pass


class WorkflowStore:
    def __init__(self, path: str = "cs_workflows.sqlite3"):
        self.path = str(Path(path).resolve())
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS workflow_threads (
                    id TEXT PRIMARY KEY, user_id TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active',
                    lease TEXT, lease_until REAL NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS workflow_operations (
                    id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, name TEXT NOT NULL,
                    arguments TEXT NOT NULL, identity TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                    result TEXT, created_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS workflow_deliveries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, thread_id TEXT NOT NULL,
                    role TEXT NOT NULL, content TEXT NOT NULL, created_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS workflow_delivery_thread ON workflow_deliveries(thread_id, id);
            """)
            if "active_skill" not in {row[1] for row in db.execute("PRAGMA table_info(workflow_threads)")}:
                db.execute("ALTER TABLE workflow_threads ADD COLUMN active_skill TEXT")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA journal_mode=WAL")
            with db:
                yield db
        finally:
            db.close()

    def bind(self, thread_id: str, user_id: str):
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO workflow_threads(id,user_id) VALUES (?,?)", (thread_id, user_id))
            row = db.execute("SELECT * FROM workflow_threads WHERE id=?", (thread_id,)).fetchone()
            if row["user_id"] != user_id:
                raise PermissionError("Session belongs to another visitor")
            return dict(row)

    def thread(self, thread_id: str):
        with self.connect() as db:
            row = db.execute("SELECT * FROM workflow_threads WHERE id=?", (thread_id,)).fetchone()
            return dict(row) if row else None

    def acquire(self, thread_id: str):
        lease = uuid.uuid4().hex
        with self.connect() as db:
            cur = db.execute("UPDATE workflow_threads SET lease=?,lease_until=? WHERE id=? AND lease_until<?",
                             (lease, time.time() + 600, thread_id, time.time()))
            if cur.rowcount != 1:
                raise WorkflowConflict("Session is busy; retry after the current request completes")
        return lease

    def release(self, thread_id: str, lease: str):
        with self.connect() as db:
            db.execute("UPDATE workflow_threads SET lease=NULL,lease_until=0 WHERE id=? AND lease=?", (thread_id, lease))

    def set_status(self, thread_id: str, status: str):
        with self.connect() as db:
            db.execute("UPDATE workflow_threads SET status=? WHERE id=?", (status, thread_id))

    def set_skill(self, thread_id: str, name: str | None):
        with self.connect() as db:
            db.execute("UPDATE workflow_threads SET active_skill=? WHERE id=?", (name, thread_id))

    def handoffs(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT id AS thread_id,user_id,status FROM workflow_threads WHERE status='handoff' LIMIT 200")]

    def publish(self, thread_id: str, role: str, content: str):
        with self.connect() as db:
            cur = db.execute("INSERT INTO workflow_deliveries(thread_id,role,content,created_at) VALUES (?,?,?,?)",
                             (thread_id, role, content, time.time()))
            return cur.lastrowid

    def deliveries(self, thread_id: str, after: int = 0):
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT id,role,content,created_at FROM workflow_deliveries WHERE thread_id=? AND id>? ORDER BY id LIMIT 100", (thread_id, after))]

    def pending(self, thread_id: str, name: str, arguments: dict, identity: dict):
        operation_id = uuid.uuid4().hex
        with self.connect() as db:
            if db.execute("SELECT 1 FROM workflow_operations WHERE thread_id=? AND status IN ('pending','executing','unknown')", (thread_id,)).fetchone():
                raise WorkflowConflict("Resolve the existing operation before creating another")
            db.execute("INSERT INTO workflow_operations(id,thread_id,name,arguments,identity,created_at) VALUES (?,?,?,?,?,?)",
                       (operation_id, thread_id, name, json.dumps(arguments), json.dumps(identity), time.time()))
        return operation_id

    def operation(self, operation_id: str):
        with self.connect() as db:
            row = db.execute("SELECT * FROM workflow_operations WHERE id=?", (operation_id,)).fetchone()
            if not row:
                return None
            result = dict(row)
            for key in ("arguments", "identity", "result"):
                result[key] = json.loads(result[key]) if result[key] else None
            return result

    def operations(self):
        with self.connect() as db:
            ids = [r[0] for r in db.execute("SELECT id FROM workflow_operations ORDER BY created_at DESC LIMIT 200")]
        return [self.operation(i) for i in ids]

    def blocking_operation(self, thread_id: str):
        with self.connect() as db:
            return db.execute("SELECT id FROM workflow_operations WHERE thread_id=? AND status IN ('pending','executing','unknown')", (thread_id,)).fetchone() is not None

    def cancel_pending(self, thread_id: str):
        with self.connect() as db:
            if db.execute("SELECT 1 FROM workflow_operations WHERE thread_id=? AND status IN ('executing','unknown')", (thread_id,)).fetchone():
                raise WorkflowConflict("An executing or uncertain operation cannot be cancelled")
            db.execute("UPDATE workflow_operations SET status='cancelled' WHERE thread_id=? AND status='pending'", (thread_id,))

    def claim_operation(self, operation_id: str, approve: bool):
        status = "executing" if approve else "rejected"
        with self.connect() as db:
            cur = db.execute("UPDATE workflow_operations SET status=? WHERE id=? AND status='pending'", (status, operation_id))
            return cur.rowcount == 1

    def finish_operation(self, operation_id: str, status: str, result: dict):
        with self.connect() as db:
            db.execute("UPDATE workflow_operations SET status=?,result=? WHERE id=?", (status, json.dumps(result, ensure_ascii=False), operation_id))
