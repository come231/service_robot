-- SQLite; dedicated runtime database, schema version 1.
CREATE TABLE IF NOT EXISTS assistant_runs (
    id TEXT NOT NULL CONSTRAINT pk_assistant_runs PRIMARY KEY,
    project_id TEXT NOT NULL,
    assistant_id TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    runtime_key TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_json TEXT NOT NULL,
    request_sha256 TEXT NOT NULL,
    status TEXT NOT NULL CONSTRAINT ck_assistant_runs_status CHECK (status IN ('queued', 'running', 'waiting_input', 'waiting_approval', 'succeeded', 'failed', 'cancelled')),
    version INTEGER NOT NULL CONSTRAINT ck_assistant_runs_version CHECK (version >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CONSTRAINT uq_assistant_runs_scope_key UNIQUE (project_id, assistant_id, subject_id, conversation_id, idempotency_key)
);
CREATE TABLE IF NOT EXISTS run_events (
    id TEXT NOT NULL CONSTRAINT pk_run_events PRIMARY KEY,
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL CONSTRAINT ck_run_events_seq CHECK (seq >= 1),
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CONSTRAINT fk_run_events_run_id FOREIGN KEY (run_id) REFERENCES assistant_runs(id) ON DELETE RESTRICT,
    CONSTRAINT uq_run_events_run_id_seq UNIQUE (run_id, seq)
);
PRAGMA user_version = 1;
