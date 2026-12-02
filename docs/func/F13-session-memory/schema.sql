-- F13 当前SQLite结构留存，2026-11-28按impl/memory_sqlite.py抄录。
-- 用于理解现状，不作为本轮迁移；现有源码仍执行建表。
-- 后续变更必须设计有序迁移，并统一运行期SQL与功能设计来源。
CREATE TABLE IF NOT EXISTS session_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at REAL NOT NULL,
    metadata TEXT DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_session_thread
    ON session_messages(thread_id, id);
CREATE TABLE IF NOT EXISTS sessions (
    thread_id TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    last_active_at REAL NOT NULL,
    message_count INTEGER DEFAULT 0,
    handoff_count INTEGER DEFAULT 0,
    refusal_count INTEGER DEFAULT 0,
    title TEXT DEFAULT ''
);
