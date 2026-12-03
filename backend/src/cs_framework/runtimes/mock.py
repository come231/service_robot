"""Deterministic, read-only simulation. Does not call a model, network or tools."""
import asyncio
from collections.abc import AsyncIterator

from ..domain.runs import json_object
from .contracts import (RuntimeEvent, RuntimeInvocation, UnsupportedRuntimeCapability,
                        bind_runtime)


class MockRuntime:
    key = 'mock'
    capabilities = frozenset({'text_streaming'})

    def __init__(self, chunks: tuple[str, ...] = ('Mock response',), *, fail_after: int | None = None) -> None:
        if not isinstance(chunks, (tuple, list)) or not 1 <= len(chunks) <= 128:
            raise ValueError('Mock requires 1..128 chunks')
        if any(not isinstance(chunk, str) or not 1 <= len(chunk) <= 4096 for chunk in chunks):
            raise ValueError('Each chunk must contain 1..4096 characters')
        self._chunks = tuple(chunks)
        if len(''.join(self._chunks)) > 16000:
            raise ValueError('Mock response exceeds 16000 characters')
        json_object({'text': ''.join(self._chunks)})
        if fail_after is not None and (type(fail_after) is not int or not 0 <= fail_after <= len(chunks)):
            raise ValueError('Failure position must be within the chunk sequence')
        self._fail_after = fail_after

    async def stream(self, invocation: RuntimeInvocation) -> AsyncIterator[RuntimeEvent]:
        bind_runtime(self, invocation, required={'text_streaming'})
        for index in range(len(self._chunks) + 1):
            await asyncio.sleep(0)
            if self._fail_after == index:
                yield RuntimeEvent(invocation.run_id, index + 1, 'run.failed', {'code': 'mock_failure'})
                return
            if index < len(self._chunks):
                yield RuntimeEvent(invocation.run_id, index + 1, 'message.delta', {'text': self._chunks[index]})
            else:
                yield RuntimeEvent(invocation.run_id, index + 1, 'message.completed', {'text': ''.join(self._chunks)})
                yield RuntimeEvent(invocation.run_id, index + 2, 'run.succeeded', {})

    async def cancel(self, invocation: RuntimeInvocation) -> None:
        raise UnsupportedRuntimeCapability('Mock runtime does not support cancellation')

    async def resume(self, invocation: RuntimeInvocation, data: dict) -> None:
        raise UnsupportedRuntimeCapability('Mock runtime does not support resumption')
