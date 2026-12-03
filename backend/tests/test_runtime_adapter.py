import asyncio
from dataclasses import replace
import pytest

from cs_framework.domain.runs import RunRequest, RunScope
from cs_framework.runtimes.contracts import (RuntimeAdapter, RuntimeEvent, RuntimeInvocation,
                                           UnsupportedRuntimeCapability, bind_runtime)
from cs_framework.runtimes.mock import MockRuntime
from cs_framework.runtimes import contracts
from cs_framework.persistence.run_store import SqliteRunStore


def invocation():
    return RuntimeInvocation('run-1', RunScope('project', 'assistant', 'user', 'conversation'),
                             RunRequest('hello', 'mock'))


def test_mock_emits_incremental_text_and_one_success_terminal():
    async def check():
        stream = MockRuntime(('a', 'b')).stream(invocation())
        first = await anext(stream)
        assert first.event_type == 'message.delta' and first.payload == {'text': 'a'}
        rest = [event async for event in stream]
        assert [e.event_type for e in rest] == ['message.delta', 'message.completed', 'run.succeeded']
        assert rest[-2].payload == {'text': 'ab'}
        assert [first.seq, *[e.seq for e in rest]] == [1, 2, 3, 4]
    asyncio.run(check())


@pytest.mark.parametrize('position', [0, 1, 2])
def test_failure_emits_only_one_terminal_without_completed_message(position):
    async def check():
        events = [e async for e in MockRuntime(('a', 'b'), fail_after=position).stream(invocation())]
        assert [e.event_type for e in events] == ['message.delta'] * position + ['run.failed']
        assert events[-1].payload == {'code': 'mock_failure'}
        assert [e.seq for e in events] == list(range(1, position + 2))
    asyncio.run(check())


def test_capabilities_are_explicit_and_unsupported_operations_do_not_claim_success():
    adapter = MockRuntime()
    assert isinstance(adapter, RuntimeAdapter)
    assert adapter.capabilities == frozenset({'text_streaming'})
    assert bind_runtime(adapter, invocation(), {'text_streaming'}) is adapter
    for capability in ['cancellation', 'resumption', 'approval']:
        with pytest.raises(UnsupportedRuntimeCapability):
            bind_runtime(adapter, invocation(), {capability})
    async def check():
        with pytest.raises(UnsupportedRuntimeCapability):
            await adapter.cancel(invocation())
        with pytest.raises(UnsupportedRuntimeCapability):
            await adapter.resume(invocation(), {'answer': 'yes'})
    asyncio.run(check())


def test_wrong_runtime_is_rejected_before_any_output():
    task = replace(invocation(), request=RunRequest('hello', 'builtin'))
    with pytest.raises(ValueError, match='different runtime'):
        bind_runtime(MockRuntime(), task)
    async def check():
        with pytest.raises(ValueError, match='different runtime'):
            await anext(MockRuntime().stream(task))
    asyncio.run(check())


def test_close_stops_iteration_and_a_new_stream_remains_independent():
    async def check():
        adapter = MockRuntime(('a', 'b'))
        stream = adapter.stream(invocation())
        ticks = []
        async def tick():
            ticks.append('tick')
        concurrent = asyncio.create_task(tick())
        first = await anext(stream)
        assert ticks == ['tick']
        first.payload['text'] = 'caller change'
        await stream.aclose()
        assert [e async for e in stream] == []
        another = [e async for e in adapter.stream(invocation())]
        assert another[0].payload == {'text': 'a'}
        await concurrent
    asyncio.run(check())


def test_concurrent_invocations_do_not_share_stream_state():
    async def check():
        adapter = MockRuntime(('a', 'b'))
        async def collect(run_id):
            return [e async for e in adapter.stream(replace(invocation(), run_id=run_id))]
        left, right = await asyncio.gather(collect('run-left'), collect('run-right'))
        assert {e.run_id for e in left} == {'run-left'}
        assert {e.run_id for e in right} == {'run-right'}
        assert [e.seq for e in left] == [1, 2, 3, 4]
        left[0].payload['text'] = 'changed'
        assert right[0].payload['text'] == 'a'
    asyncio.run(check())


def test_configuration_and_invocation_take_input_snapshots():
    chunks = ['original']
    adapter = MockRuntime(chunks)
    chunks[0] = 'changed'
    request = RunRequest('hello', 'mock', {'order': {'id': '42'}})
    task = RuntimeInvocation('run-1', invocation().scope, request)
    request.context['order']['id'] = 'changed'
    assert task.request.context['order']['id'] == '42'
    async def check():
        events = [e async for e in adapter.stream(task)]
        assert events[0].payload == {'text': 'original'}
    asyncio.run(check())


@pytest.mark.parametrize('kwargs', [{'chunks': ()}, {'chunks': ('',)}, {'chunks': 'text'},
    {'chunks': ('x' * 4097,)}, {'chunks': ('a',) * 129}, {'chunks': ('x' * 4000,) * 5},
    {'chunks': ('中' * 4000,) * 3}, {'fail_after': -1}, {'fail_after': True}, {'fail_after': 99}])
def test_invalid_mock_configuration_fails_before_execution(kwargs):
    with pytest.raises(ValueError):
        MockRuntime(**kwargs)


@pytest.mark.parametrize('seq,kind,payload', [(True, 'run.succeeded', {}), (0, 'run.succeeded', {}),
    (1, 'unknown', {}), (1, 'message.delta', {'text': ''}), (1, 'message.delta', {'text': 7}),
    (1, 'run.succeeded', {'text': 'unexpected'}), (1, 'run.failed', {}),
    (1, 'run.failed', {'code': '../bad'}), (1, 'message.completed', {'text': 'ok', 'extra': True}),
    (1, 'message.delta', {'text': float('nan')})])
def test_invalid_events_are_rejected(seq, kind, payload):
    with pytest.raises(ValueError):
        RuntimeEvent('run-1', seq, kind, payload)


@pytest.mark.parametrize('fail_after,expected_status,count', [(None, 'succeeded', 6), (1, 'failed', 4)])
def test_runtime_events_can_be_persisted_and_replayed_with_f28(tmp_path, fail_after, expected_status, count):
    store = SqliteRunStore(tmp_path / 'runtime.sqlite3')
    task = invocation()
    record, _ = store.create(task.scope, task.request, 'submission')
    record = store.transition(task.scope, record.id, 'running', expected_version=1)
    async def consume():
        async for event in MockRuntime(('a', 'b'), fail_after=fail_after).stream(replace(task, run_id=record.id)):
            current = store.get(task.scope, record.id)
            if event.event_type.startswith('message.'):
                store.append_event(task.scope, record.id, event.event_type, event.payload, expected_version=current.version)
            else:
                status = 'succeeded' if event.event_type == 'run.succeeded' else 'failed'
                store.transition(task.scope, record.id, status, expected_version=current.version)
    asyncio.run(consume())
    reopened = SqliteRunStore(store.path)
    assert reopened.get(task.scope, record.id).status == expected_status
    assert [e.seq for e in reopened.events(task.scope, record.id)] == list(range(1, count + 1))
    assert reopened.events(task.scope, record.id)[-1].payload['status'] == expected_status


@pytest.mark.parametrize('events', [
    [RuntimeEvent('wrong-run', 1, 'run.failed', {'code': 'failure'})],
    [RuntimeEvent('run-1', 2, 'run.failed', {'code': 'failure'})],
    [RuntimeEvent('run-1', 1, 'message.delta', {'text': 'unfinished'})],
    [RuntimeEvent('run-1', 1, 'run.succeeded', {})],
    [RuntimeEvent('run-1', 1, 'run.failed', {'code': 'failure'}), RuntimeEvent('run-1', 2, 'message.delta', {'text': 'late'})],
    [RuntimeEvent('run-1', 1, 'message.completed', {'text': 'done'}), RuntimeEvent('run-1', 2, 'message.delta', {'text': 'late'})],
    [RuntimeEvent('run-1', 1, 'message.completed', {'text': 'done'}), RuntimeEvent('run-1', 2, 'message.completed', {'text': 'twice'})],
])
def test_stream_guard_rejects_invalid_adapter_traces_and_closes_upstream(events):
    class BrokenRuntime(MockRuntime):
        closed = False
        async def stream(self, task):
            try:
                for event in events:
                    yield event
            finally:
                self.closed = True
    adapter = BrokenRuntime()
    async def check():
        with pytest.raises(contracts.RuntimeProtocolError):
            _ = [e async for e in contracts.stream_runtime(adapter, invocation())]
    asyncio.run(check())
    assert adapter.closed


def test_stream_guard_closes_owned_upstream_when_consumer_stops_early():
    class TrackedRuntime(MockRuntime):
        closed = False
        async def stream(self, task):
            try:
                async for event in super().stream(task):
                    yield event
            finally:
                self.closed = True
    async def check():
        adapter = TrackedRuntime(('a', 'b'))
        stream = contracts.stream_runtime(adapter, invocation())
        assert (await anext(stream)).payload == {'text': 'a'}
        await stream.aclose()
        assert adapter.closed
    asyncio.run(check())


def test_stream_guard_revalidates_payload_changed_by_adapter():
    class MutatingRuntime(MockRuntime):
        async def stream(self, task):
            event = RuntimeEvent(task.run_id, 1, 'message.delta', {'text': 'valid'})
            event.payload['text'] = 9
            yield event
    async def check():
        with pytest.raises(contracts.RuntimeProtocolError):
            _ = [e async for e in contracts.stream_runtime(MutatingRuntime(), invocation())]
    asyncio.run(check())


@pytest.mark.parametrize('capabilities', [{'text_streaming'}, frozenset({'invented'}), frozenset({7})])
def test_binding_rejects_malformed_capability_declarations(capabilities):
    adapter = MockRuntime()
    adapter.capabilities = capabilities
    with pytest.raises(ValueError):
        bind_runtime(adapter, invocation())
