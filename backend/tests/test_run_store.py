import pytest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import sqlite3

from cs_framework.domain.runs import InvalidTransition, RunConflict, RunNotFound, RunRequest, RunScope
from cs_framework.persistence.run_store import SqliteRunStore


def test_created_run_and_initial_event_survive_store_restart(tmp_path):
    path = tmp_path / 'runs.sqlite3'
    scope = RunScope('shop', 'support', 'user-1', 'conversation-1')
    store = SqliteRunStore(path)
    run, created = store.create(scope, RunRequest('Where is my order?', 'builtin'), 'request-1')
    assert created and run.status == 'queued' and run.version == 1
    reopened = SqliteRunStore(path)
    assert reopened.get(scope, run.id) == run
    events = reopened.events(scope, run.id)
    assert [(e.seq, e.event_type) for e in events] == [(1, 'run.created')]


def test_run_lifecycle_and_events_can_be_replayed_without_restarting_work(tmp_path):
    store = SqliteRunStore(tmp_path / 'runs.sqlite3')
    scope = RunScope('shop', 'support', 'user-1', 'conversation-1')
    run, _ = store.create(scope, RunRequest('hello', 'builtin'), 'request-1')
    running = store.transition(scope, run.id, 'running', expected_version=run.version)
    event = store.append_event(scope, run.id, 'message.delta', {'text': 'hello'}, expected_version=running.version)
    done = store.transition(scope, run.id, 'succeeded', expected_version=event.seq)
    assert done.status == 'succeeded' and done.version == 4
    assert [(e.seq, e.event_type) for e in store.events(scope, run.id)] == [
        (1, 'run.created'), (2, 'run.status_changed'), (3, 'message.delta'), (4, 'run.status_changed')]
    assert [e.seq for e in store.events(scope, run.id, after_seq=1, limit=2)] == [2, 3]
    assert [e.seq for e in store.events(scope, run.id, after_seq=3)] == [4]
    with pytest.raises(InvalidTransition):
        store.transition(scope, run.id, 'running', expected_version=done.version)
    with pytest.raises(InvalidTransition):
        store.append_event(scope, run.id, 'message.delta', {'text': 'late'}, expected_version=done.version)
    assert store.get(scope, run.id) == done
    assert len(store.events(scope, run.id)) == 4


@pytest.fixture
def task(tmp_path):
    store = SqliteRunStore(tmp_path / 'runs.sqlite3')
    scope = RunScope('shop', 'support', 'user-1', 'conversation-1')
    request = RunRequest('hello', 'builtin', {'locale': 'zh', 'order': {'id': '42'}})
    return store, scope, request


def test_idempotent_retry_keeps_original_run_even_after_progress(task):
    store, scope, request = task
    run, _ = store.create(scope, request, 'key')
    running = store.transition(scope, run.id, 'running', expected_version=1)
    reordered = RunRequest('hello', 'builtin', {'order': {'id': '42'}, 'locale': 'zh'})
    retried, created = store.create(scope, reordered, 'key')
    assert not created and retried == running
    assert len(store.events(scope, run.id)) == 2


@pytest.mark.parametrize('changed_request', [RunRequest('different', 'builtin'), RunRequest('hello', 'external'),
                                    RunRequest('hello', 'builtin', {'locale': 'en'})])
def test_idempotency_key_cannot_be_reused_with_different_input(task, changed_request):
    store, scope, original = task
    run, _ = store.create(scope, original, 'key')
    with pytest.raises(RunConflict):
        store.create(scope, changed_request, 'key')
    assert store.get(scope, run.id) == run
    assert len(store.events(scope, run.id)) == 1


@pytest.mark.parametrize('field', ['project_id', 'assistant_id', 'subject_id', 'conversation_id'])
def test_scope_isolation_covers_reads_writes_and_idempotency(task, field):
    store, scope, request = task
    run, _ = store.create(scope, request, 'key')
    other_scope = replace(scope, **{field: 'other'})
    for action in (lambda: store.get(other_scope, run.id), lambda: store.events(other_scope, run.id),
                   lambda: store.transition(other_scope, run.id, 'running', expected_version=1),
                   lambda: store.append_event(other_scope, run.id, 'message.delta', {}, expected_version=1)):
        with pytest.raises(RunNotFound, match='Run not found'):
            action()
    other, created = store.create(other_scope, request, 'key')
    assert created and other.id != run.id


def test_concurrent_idempotent_creates_return_one_run_and_one_initial_event(task):
    store, scope, request = task
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: store.create(scope, request, 'key'), range(16)))
    assert len({run.id for run, _ in results}) == 1
    assert sum(created for _, created in results) == 1
    assert len(store.events(scope, results[0][0].id)) == 1


def test_concurrent_writers_cannot_commit_with_the_same_version(task):
    store, scope, request = task
    run, _ = store.create(scope, request, 'key')
    store.transition(scope, run.id, 'running', expected_version=1)
    def append(text):
        try:
            return store.append_event(scope, run.id, 'message.delta', {'text': text}, expected_version=2)
        except RunConflict:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(append, ['a', 'b']))
    assert sum(result is not None for result in results) == 1
    assert store.get(scope, run.id).version == 3
    assert [e.seq for e in store.events(scope, run.id)] == [1, 2, 3]
    assert store.events(scope, run.id, after_seq=2)[0].payload['text'] in {'a', 'b'}


@pytest.mark.parametrize('waiting', ['waiting_input', 'waiting_approval'])
@pytest.mark.parametrize('terminal', ['succeeded', 'failed', 'cancelled'])
def test_wait_resume_and_terminal_state_guards(task, waiting, terminal):
    store, scope, request = task
    run, _ = store.create(scope, request, 'key')
    for expected, status in enumerate(['running', waiting, 'running', terminal], start=1):
        run = store.transition(scope, run.id, status, expected_version=expected)
    with pytest.raises(InvalidTransition):
        store.transition(scope, run.id, 'running', expected_version=5)
    assert store.get(scope, run.id).status == terminal
    assert len(store.events(scope, run.id)) == 5


def test_event_failure_rolls_back_state_version_and_sequence(task):
    store, scope, request = task
    run, _ = store.create(scope, request, 'key')
    running = store.transition(scope, run.id, 'running', expected_version=1)
    # SQLite fault injection after the UPDATE but before the event INSERT commits.
    with sqlite3.connect(store.path) as con:
        con.execute("CREATE TRIGGER reject_delta BEFORE INSERT ON run_events WHEN NEW.event_type='message.delta' BEGIN SELECT RAISE(ABORT, 'injected event write failure'); END")
    with pytest.raises(sqlite3.IntegrityError):
        store.append_event(scope, run.id, 'message.delta', {'text': 'lost'}, expected_version=2)
    assert store.get(scope, run.id) == running
    assert [e.seq for e in store.events(scope, run.id)] == [1, 2]
    recovered = store.append_event(scope, run.id, 'progress.updated', {'step': 'ready'}, expected_version=2)
    assert recovered.seq == 3


def test_context_and_event_payloads_are_snapshots(task):
    store, scope, request = task
    run, _ = store.create(scope, request, 'key')
    request.context['order']['id'] = 'changed'
    assert store.get(scope, run.id).request.context['order']['id'] == '42'
    store.transition(scope, run.id, 'running', expected_version=1)
    payload = {'nested': {'text': 'original'}}
    event = store.append_event(scope, run.id, 'message.delta', payload, expected_version=2)
    payload['nested']['text'] = 'changed'
    event.payload['nested']['text'] = 'also changed'
    assert store.events(scope, run.id, after_seq=2)[0].payload['nested']['text'] == 'original'


@pytest.mark.parametrize('payload', [[], {'value': float('nan')}, {'value': object()}, {'text': 'x' * 32769}])
def test_invalid_payload_cannot_change_run_state(task, payload):
    store, scope, request = task
    run, _ = store.create(scope, request, 'key')
    running = store.transition(scope, run.id, 'running', expected_version=1)
    with pytest.raises(ValueError):
        store.append_event(scope, run.id, 'message.delta', payload, expected_version=2)
    assert store.get(scope, run.id) == running
    assert len(store.events(scope, run.id)) == 2


@pytest.mark.parametrize('context', [{1: 'value'}, {'nested': {False: 'value'}}, {'tuple': (1, 2)}])
def test_context_accepts_only_json_objects_without_lossy_key_or_tuple_conversion(context):
    with pytest.raises(ValueError):
        RunRequest('hello', 'builtin', context)


@pytest.mark.parametrize('kwargs', [{'after_seq': -1}, {'after_seq': True}, {'after_seq': 99},
                                   {'limit': 0}, {'limit': 201}, {'limit': True}])
def test_invalid_replay_bounds_are_rejected(task, kwargs):
    store, scope, request = task
    run, _ = store.create(scope, request, 'key')
    with pytest.raises(ValueError):
        store.events(scope, run.id, **kwargs)


def test_stale_versions_reserved_events_and_illegal_transitions_are_rejected(task):
    store, scope, request = task
    run, _ = store.create(scope, request, 'key')
    with pytest.raises(InvalidTransition):
        store.transition(scope, run.id, 'succeeded', expected_version=1)
    with pytest.raises(ValueError):
        store.transition(scope, run.id, 'running', expected_version=True)
    running = store.transition(scope, run.id, 'running', expected_version=1)
    with pytest.raises(RunConflict):
        store.transition(scope, run.id, 'failed', expected_version=1)
    with pytest.raises(RunConflict):
        store.append_event(scope, run.id, 'message.delta', {}, expected_version=1)
    for name in ['run.created', 'run.status_changed', 'unknown']:
        with pytest.raises(ValueError):
            store.append_event(scope, run.id, name, {}, expected_version=2)
    assert store.get(scope, run.id) == running


def test_unknown_database_version_is_not_downgraded(tmp_path):
    path = tmp_path / 'future.sqlite3'
    with sqlite3.connect(path) as con:
        con.execute('PRAGMA user_version=99')
    with pytest.raises(ValueError, match='schema version'):
        SqliteRunStore(path)


@pytest.mark.parametrize('values', [('', 'builtin', {}), ('x' * 16001, 'builtin', {}),
                                    ('hello', '../runtime', {}), ('hello', 'builtin', {'key': float('inf')})])
def test_invalid_requests_are_rejected(values):
    with pytest.raises(ValueError):
        RunRequest(*values)
