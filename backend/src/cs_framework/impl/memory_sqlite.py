"""SQLite 会话记忆实现 —— 满足 H1（状态不得停在进程内存）。

替换 InProcMemory：重启后历史仍在，可查询、可管理。
含审计留痕表，独立于 LangGraph checkpointer（满足 NFR 全量留痕可回放）。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path

from ..interfaces.ports import MemoryStore


class SqliteMemory:
    """基于 SQLite 的会话记忆。生产可换成 PostgreSQL。

    线程安全：每个线程用自己的 connection（SQLite 要求同线程使用）。
    连接在第一次访问时懒创建，存储在 thread-local 里。
    """

    maxlen: int = 200

    def __init__(self, db_path: str | None = None, maxlen: int = 200):
        self._db_path = str(Path(db_path or os.getenv("CS_MEMORY_DB", "cs_memory.sqlite3")).resolve())
        Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self.maxlen = maxlen
        self._local = threading.local()
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        if not hasattr(self._local, "conn") or self._local.conn is None:
            conn = sqlite3.connect(self._db_path)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            self._local.conn = conn
        return self._local.conn

    def _init_db(self) -> None:
        conn = self._conn()
        conn.execute("""
            CREATE TABLE IF NOT EXISTS session_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at REAL NOT NULL,
                metadata TEXT DEFAULT '{}'
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_session_thread
            ON session_messages(thread_id, id)
        """)
        # 会话元信息：创建时间、最新活动、消息计数
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                thread_id TEXT PRIMARY KEY,
                created_at REAL NOT NULL,
                last_active_at REAL NOT NULL,
                message_count INTEGER DEFAULT 0,
                handoff_count INTEGER DEFAULT 0,
                refusal_count INTEGER DEFAULT 0,
                title TEXT DEFAULT ''
            )
        """)
        conn.commit()

    def append(self, thread_id: str, role: str, content: str, **meta) -> None:
        conn = self._conn()
        now = time.time()
        conn.execute(
            "INSERT INTO session_messages (thread_id, role, content, created_at, metadata) "
            "VALUES (?, ?, ?, ?, ?)",
            (thread_id, role, content, now, "{}"),
        )
        # UPSERT 会话元信息
        conn.execute(
            "INSERT INTO sessions (thread_id, created_at, last_active_at, message_count) "
            "VALUES (?, ?, ?, 1) "
            "ON CONFLICT(thread_id) DO UPDATE SET "
            "last_active_at = ?, message_count = message_count + 1",
            (thread_id, now, now, now),
        )
        conn.commit()

    def history(self, thread_id: str, limit: int = 20) -> list[tuple[str, str]]:
        conn = self._conn()
        rows = conn.execute(
            "SELECT role, content FROM session_messages "
            "WHERE thread_id = ? ORDER BY id DESC LIMIT ?",
            (thread_id, limit),
        ).fetchall()
        return [(r[0], r[1]) for r in reversed(rows)]

    # ── 管理端用的查询方法 ────────────────────────────────────────────

    def list_sessions(self, *, offset: int = 0, limit: int = 20,
                      search: str = "") -> list[dict]:
        """列出会话（管理端用）。"""
        conn = self._conn()
        where = ""
        params: list = []
        if search:
            where = ("WHERE s.thread_id LIKE ? OR "
                     "EXISTS (SELECT 1 FROM session_messages m "
                     "WHERE m.thread_id = s.thread_id AND m.content LIKE ?)")
            params = [f"%{search}%", f"%{search}%"]
        params.extend([limit, offset])
        rows = conn.execute(
            f"SELECT s.thread_id, s.created_at, s.last_active_at, s.message_count, "
            f"s.handoff_count, s.refusal_count, s.title "
            f"FROM sessions s {where} "
            f"ORDER BY s.last_active_at DESC LIMIT ? OFFSET ?",
            params,
        ).fetchall()
        return [
            {
                "thread_id": r[0],
                "created_at": r[1],
                "last_active_at": r[2],
                "message_count": r[3],
                "handoff_count": r[4],
                "refusal_count": r[5],
                "title": r[6] or "",
            }
            for r in rows
        ]

    def session_count(self, *, search: str = "") -> int:
        conn = self._conn()
        if search:
            row = conn.execute(
                "SELECT COUNT(*) FROM sessions s WHERE s.thread_id LIKE ?",
                (f"%{search}%",),
            ).fetchone()
        else:
            row = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()
        return row[0] if row else 0

    def session_detail(self, thread_id: str) -> dict | None:
        """单会话详情含消息列表。"""
        conn = self._conn()
        row = conn.execute(
            "SELECT thread_id, created_at, last_active_at, message_count, "
            "handoff_count, refusal_count, title FROM sessions WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
        if not row:
            return None
        msgs = conn.execute(
            "SELECT id, role, content, created_at FROM session_messages "
            "WHERE thread_id = ? ORDER BY id ASC",
            (thread_id,),
        ).fetchall()
        return {
            "thread_id": row[0],
            "created_at": row[1],
            "last_active_at": row[2],
            "message_count": row[3],
            "handoff_count": row[4],
            "refusal_count": row[5],
            "title": row[6] or "",
            "messages": [
                {"id": m[0], "role": m[1], "content": m[2], "created_at": m[3]}
                for m in msgs
            ],
        }

    def delete_session(self, thread_id: str) -> bool:
        conn = self._conn()
        cur = conn.execute("DELETE FROM sessions WHERE thread_id = ?", (thread_id,))
        conn.execute("DELETE FROM session_messages WHERE thread_id = ?", (thread_id,))
        conn.commit()
        return cur.rowcount > 0

    def update_title(self, thread_id: str, title: str) -> None:
        conn = self._conn()
        conn.execute(
            "UPDATE sessions SET title = ? WHERE thread_id = ?",
            (title, thread_id),
        )
        conn.commit()

    # ── 统计 ──────────────────────────────────────────────────────────

    def stats(self) -> dict:
        """仪表盘聚合数据。"""
        conn = self._conn()
        total = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        total_msgs = conn.execute(
            "SELECT COUNT(*) FROM session_messages"
        ).fetchone()[0]
        handoffs = conn.execute(
            "SELECT COALESCE(SUM(handoff_count),0) FROM sessions"
        ).fetchone()[0]
        refusals = conn.execute(
            "SELECT COALESCE(SUM(refusal_count),0) FROM sessions"
        ).fetchone()[0]
        # 近 7 天活跃会话
        cutoff = time.time() - 7 * 86400
        active_7d = conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE last_active_at > ?", (cutoff,)
        ).fetchone()[0]
        return {
            "total_sessions": total,
            "total_messages": total_msgs,
            "total_handoffs": handoffs,
            "total_refusals": refusals,
            "active_sessions_7d": active_7d,
            "handoff_rate": round(handoffs / total * 100, 1) if total else 0.0,
            "refusal_rate": round(refusals / total * 100, 1) if total else 0.0,
        }

    def analytics(self, *, days: int = 7) -> dict:
        """从审计记录计算在线运营指标；Recall@K 由标注评测单独计算。"""
        self._ensure_audit_table()
        conn = self._conn()
        cutoff = time.time() - max(1, days) * 86400
        rows = conn.execute(
            "SELECT event_type, detail_json FROM audit_trail WHERE timestamp >= ?",
            (cutoff,),
        ).fetchall()
        totals: dict[str, int] = {}
        retrievals = hits = cited = 0
        for event_type, raw in rows:
            totals[event_type] = totals.get(event_type, 0) + 1
            if event_type == "retrieval":
                retrievals += 1
                detail = json.loads(raw or "{}")
                found = detail.get("hits") or []
                if found:
                    hits += 1
                    if any(item.get("source") for item in found if isinstance(item, dict)):
                        cited += 1
        daily = []
        for offset in range(days - 1, -1, -1):
            start = time.time() - (offset + 1) * 86400
            end = start + 86400
            count = conn.execute(
                "SELECT COUNT(*) FROM sessions WHERE created_at >= ? AND created_at < ?",
                (start, end),
            ).fetchone()[0]
            daily.append({"timestamp": start, "sessions": count})
        return {
            "window_days": days,
            "events": totals,
            "retrieval_queries": retrievals,
            "knowledge_hits": hits,
            "knowledge_hit_rate": round(hits / retrievals * 100, 1) if retrievals else 0.0,
            "citation_coverage": round(cited / hits * 100, 1) if hits else 0.0,
            "daily_sessions": daily,
        }

    def record_handoff(self, thread_id: str) -> None:
        conn = self._conn()
        conn.execute(
            "UPDATE sessions SET handoff_count = handoff_count + 1 "
            "WHERE thread_id = ?",
            (thread_id,),
        )
        conn.commit()

    def record_refusal(self, thread_id: str) -> None:
        conn = self._conn()
        conn.execute(
            "UPDATE sessions SET refusal_count = refusal_count + 1 "
            "WHERE thread_id = ?",
            (thread_id,),
        )
        conn.commit()

    # ── 审计留痕（独立于 LangGraph checkpointer） ─────────────────────

    def _ensure_audit_table(self) -> None:
        conn = self._conn()
        conn.execute("""
            CREATE TABLE IF NOT EXISTS audit_trail (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id TEXT NOT NULL,
                timestamp REAL NOT NULL,
                event_type TEXT NOT NULL,
                detail_json TEXT NOT NULL DEFAULT '{}'
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_audit_thread
            ON audit_trail(thread_id, id)
        """)
        conn.commit()

    def record_event(self, thread_id: str, event_type: str, **detail) -> None:
        """写入审计事件。event_type: retrieval | decision | handoff | refusal | generation | tool_call"""
        self._ensure_audit_table()
        conn = self._conn()
        conn.execute(
            "INSERT INTO audit_trail (thread_id, timestamp, event_type, detail_json) "
            "VALUES (?, ?, ?, ?)",
            (thread_id, time.time(), event_type, json.dumps(detail, ensure_ascii=False, default=str)),
        )
        conn.commit()

    def audit_trail(self, thread_id: str, *, limit: int = 100) -> list[dict]:
        """查询某个会话的审计记录。"""
        conn = self._conn()
        rows = conn.execute(
            "SELECT id, timestamp, event_type, detail_json "
            "FROM audit_trail WHERE thread_id = ? "
            "ORDER BY id ASC LIMIT ?",
            (thread_id, limit),
        ).fetchall()
        return [
            {"id": r[0], "timestamp": r[1], "event_type": r[2],
             "detail": json.loads(r[3])}
            for r in rows
        ]
