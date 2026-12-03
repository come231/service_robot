"""Provider-independent runtime binding and ephemeral stream events."""
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass
import json
from typing import Protocol, runtime_checkable

from ..domain.runs import RunRequest, RunScope, identifier, json_object


class UnsupportedRuntimeCapability(RuntimeError):
    """A required backend feature is unavailable; no fallback was performed."""


class RuntimeProtocolError(RuntimeError):
    """An adapter violated the scoped event sequence or terminal contract."""


@dataclass(frozen=True)
class RuntimeInvocation:
    run_id: str
    scope: RunScope
    request: RunRequest

    def __post_init__(self) -> None:
        identifier(self.run_id)
        if not isinstance(self.scope, RunScope) or not isinstance(self.request, RunRequest):
            raise ValueError('A trusted scope and validated request are required')
        original = self.request
        object.__setattr__(self, 'request', RunRequest(original.message, original.runtime_key,
                                                     json.loads(json_object(original.context))))


@dataclass(frozen=True)
class RuntimeEvent:
    run_id: str
    seq: int
    event_type: str
    payload: dict

    def __post_init__(self) -> None:
        identifier(self.run_id)
        if type(self.seq) is not int or self.seq < 1:
            raise ValueError('Event sequence must be a positive integer')
        snapshot = json.loads(json_object(self.payload))
        if self.event_type in ('message.delta', 'message.completed'):
            if set(snapshot) != {'text'} or not isinstance(snapshot['text'], str):
                raise ValueError('Text events require a text string')
            if self.event_type == 'message.delta' and not snapshot['text']:
                raise ValueError('Delta text cannot be empty')
        elif self.event_type == 'run.succeeded':
            if snapshot:
                raise ValueError('Successful terminal payload must be empty')
        elif self.event_type == 'run.failed':
            if set(snapshot) != {'code'}:
                raise ValueError('Failure event requires a code')
            identifier(snapshot['code'])
        else:
            raise ValueError('Unknown runtime event type')
        object.__setattr__(self, 'payload', snapshot)


@runtime_checkable
class RuntimeAdapter(Protocol):
    @property
    def key(self) -> str: ...

    @property
    def capabilities(self) -> frozenset[str]: ...

    def stream(self, invocation: RuntimeInvocation) -> AsyncIterator[RuntimeEvent]: ...

    async def cancel(self, invocation: RuntimeInvocation) -> None: ...

    async def resume(self, invocation: RuntimeInvocation, data: dict) -> None: ...


def bind_runtime(adapter: RuntimeAdapter, invocation: RuntimeInvocation,
                 required: Iterable[str] = ()) -> RuntimeAdapter:
    identifier(adapter.key)
    if not isinstance(adapter.capabilities, frozenset) or not adapter.capabilities <= {'text_streaming', 'cancellation', 'resumption'}:
        raise ValueError('Runtime capabilities must be a frozen set of supported names')
    if isinstance(required, str):
        raise ValueError('Required capabilities must be a collection of names')
    if adapter.key != invocation.request.runtime_key:
        raise ValueError('Invocation is bound to a different runtime')
    missing = set(required) - adapter.capabilities
    if missing:
        raise UnsupportedRuntimeCapability('Required runtime capabilities are unavailable')
    return adapter


async def stream_runtime(adapter: RuntimeAdapter, invocation: RuntimeInvocation,
                         required: Iterable[str] = ()) -> AsyncIterator[RuntimeEvent]:
    bind_runtime(adapter, invocation, required)
    if 'text_streaming' not in adapter.capabilities:
        raise UnsupportedRuntimeCapability('Text streaming capability is unavailable')
    upstream = adapter.stream(invocation)
    expected_seq, completed, terminal = 1, False, False
    try:
        async for event in upstream:
            if not isinstance(event, RuntimeEvent) or event.run_id != invocation.run_id or event.seq != expected_seq:
                raise RuntimeProtocolError('Invalid runtime event identity or sequence')
            if terminal:
                raise RuntimeProtocolError('Runtime emitted an event after its terminal')
            # Revalidate and snapshot mutable JSON before handing it to consumers.
            try:
                event = RuntimeEvent(event.run_id, event.seq, event.event_type, event.payload)
            except ValueError:
                raise RuntimeProtocolError('Runtime emitted an invalid event payload') from None
            if event.event_type == 'message.delta' and completed:
                raise RuntimeProtocolError('Runtime emitted text after message completion')
            if event.event_type == 'message.completed':
                if completed:
                    raise RuntimeProtocolError('Runtime completed the same message twice')
                completed = True
            if event.event_type == 'run.succeeded' and not completed:
                raise RuntimeProtocolError('Successful run has no completed message')
            terminal = event.event_type in {'run.succeeded', 'run.failed'}
            expected_seq += 1
            yield event
        if not terminal:
            raise RuntimeProtocolError('Runtime stream ended without a terminal event')
    finally:
        close = getattr(upstream, 'aclose', None)
        if close is not None:
            await close()
