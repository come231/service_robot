"""Atomic, scoped SQLite run records and append-only event history."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import uuid

from ..domain.runs import (InvalidTransition, RunConflict, RunEvent, RunNotFound, RunRecord,
                           RunRequest, RunScope, identifier, json_object)

TRANSITIONS = {
    'queued': {'running', 'failed', 'cancelled'},
    'running': {'waiting_input', 'waiting_approval', 'succeeded', 'failed', 'cancelled'},
    'waiting_input': {'running', 'failed', 'cancelled'},
    'waiting_approval': {'running', 'failed', 'cancelled'},
    'succeeded': set(), 'failed': set(), 'cancelled': set(),
}
BUSINESS_EVENTS = {'message.delta', 'message.completed', 'evidence.added', 'artifact.created', 'progress.updated'}


class SqliteRunStore:
    def __init__(self, path: str | Path) -> None:
        if str(path) == ':memory:':
            raise ValueError('Run storage requires a persistent SQLite file')
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        schema = Path(__file__).with_name('run_store.sql')
        if not schema.is_file():
            schema = Path(__file__).resolve().parents[4] / 'docs/func/F28-run-event-store/schema.sql'
        con = self._open()
        try:
            con.execute('PRAGMA journal_mode = WAL')
            if con.execute('PRAGMA user_version').fetchone()[0] not in (0, 1):
                raise ValueError('Unsupported run database schema version')
            con.executescript('BEGIN IMMEDIATE;\n' + schema.read_text(encoding='utf-8') + '\nCOMMIT;')
        finally:
            con.close()

    def _open(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute('PRAGMA foreign_keys = ON')
        return con

    @contextmanager
    def _connection(self, *, write=False):
        con = self._open()
        try:
            con.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield con
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()

    @staticmethod
    def _record(row):
        scope = RunScope(*(row[key] for key in ('project_id', 'assistant_id', 'subject_id', 'conversation_id')))
        return RunRecord(row['id'], scope, RunRequest(**json.loads(row['request_json'])),
                         row['status'], row['version'], row['created_at'], row['updated_at'])

    @staticmethod
    def _find(con, scope, run_id):
        identifier(run_id)
        row = con.execute('SELECT * FROM assistant_runs WHERE id=? AND project_id=? AND assistant_id=? AND subject_id=? AND conversation_id=?',
                          (run_id, *scope.values())).fetchone()
        if row is None:
            raise RunNotFound('Run not found')
        return row

    def create(self, scope: RunScope, request: RunRequest, idempotency_key: str) -> tuple[RunRecord, bool]:
        identifier(idempotency_key)
        context = json.loads(json_object(request.context))
        request_json = json.dumps({'message': request.message, 'runtime_key': request.runtime_key, 'context': context},
                                  ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
        digest = hashlib.sha256(request_json.encode('utf-8')).hexdigest()
        with self._connection(write=True) as con:
            existing = con.execute('SELECT * FROM assistant_runs WHERE project_id=? AND assistant_id=? AND subject_id=? AND conversation_id=? AND idempotency_key=?',
                                   (*scope.values(), idempotency_key)).fetchone()
            if existing:
                if existing['request_sha256'] != digest:
                    raise RunConflict('Idempotency key is already bound to different input')
                return self._record(existing), False
            run_id = uuid.uuid4().hex
            now = datetime.now(timezone.utc).isoformat()
            con.execute('INSERT INTO assistant_runs (id, project_id, assistant_id, subject_id, conversation_id, runtime_key, idempotency_key, request_json, request_sha256, status, version, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                        (run_id, *scope.values(), request.runtime_key, idempotency_key, request_json, digest, 'queued', 1, now, now))
            self._insert_event(con, run_id, 1, 'run.created', {'status': 'queued', 'runtime_key': request.runtime_key}, now)
            return self._record(self._find(con, scope, run_id)), True

    @staticmethod
    def _insert_event(con, run_id, seq, event_type, payload, now):
        event_id = uuid.uuid4().hex
        encoded = json_object(payload)
        con.execute('INSERT INTO run_events (id, run_id, seq, event_type, payload_json, created_at) VALUES (?, ?, ?, ?, ?, ?)',
                    (event_id, run_id, seq, event_type, encoded, now))
        return RunEvent(event_id, run_id, seq, event_type, json.loads(encoded), now)

    def get(self, scope: RunScope, run_id: str) -> RunRecord:
        with self._connection() as con:
            return self._record(self._find(con, scope, run_id))

    @staticmethod
    def _check_version(row, expected_version):
        if type(expected_version) is not int or expected_version < 1:
            raise ValueError('Expected version must be a positive integer')
        if row['version'] != expected_version:
            raise RunConflict('Run version changed; reload before retrying')

    @staticmethod
    def _advance(con, row, status, now):
        updated = con.execute('UPDATE assistant_runs SET status=?, version=version+1, updated_at=? WHERE id=? AND version=?',
                              (status, now, row['id'], row['version']))
        if updated.rowcount != 1:
            raise RunConflict('Run version changed')

    def transition(self, scope: RunScope, run_id: str, status: str, *, expected_version: int) -> RunRecord:
        with self._connection(write=True) as con:
            row = self._find(con, scope, run_id)
            self._check_version(row, expected_version)
            if not isinstance(status, str) or status not in TRANSITIONS[row['status']]:
                raise InvalidTransition('Run state transition is not allowed')
            now = datetime.now(timezone.utc).isoformat()
            self._advance(con, row, status, now)
            self._insert_event(con, run_id, row['version'] + 1, 'run.status_changed',
                               {'previous': row['status'], 'status': status}, now)
            return self._record(self._find(con, scope, run_id))

    def append_event(self, scope: RunScope, run_id: str, event_type: str, payload: dict, *, expected_version: int) -> RunEvent:
        if not isinstance(event_type, str) or event_type not in BUSINESS_EVENTS:
            raise ValueError('Unknown or reserved business event type')
        snapshot = json.loads(json_object(payload))
        with self._connection(write=True) as con:
            row = self._find(con, scope, run_id)
            self._check_version(row, expected_version)
            if row['status'] != 'running':
                raise InvalidTransition('Business events require a running run')
            now = datetime.now(timezone.utc).isoformat()
            self._advance(con, row, row['status'], now)
            return self._insert_event(con, run_id, row['version'] + 1, event_type, snapshot, now)

    def events(self, scope: RunScope, run_id: str, *, after_seq: int = 0, limit: int = 100) -> list[RunEvent]:
        if type(after_seq) is not int or after_seq < 0 or type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError('Invalid event cursor or page limit')
        with self._connection() as con:
            row = self._find(con, scope, run_id)
            if after_seq > row['version']:
                raise ValueError('Event cursor is ahead of the run')
            rows = con.execute('SELECT * FROM run_events WHERE run_id=? AND seq>? ORDER BY seq LIMIT ?',
                               (run_id, after_seq, limit)).fetchall()
            return [RunEvent(r['id'], r['run_id'], r['seq'], r['event_type'], json.loads(r['payload_json']), r['created_at']) for r in rows]
