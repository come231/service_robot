"""Bounded worker-pool bridge for synchronous model iterators."""
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import anyio
from starlette.concurrency import iterate_in_threadpool, run_in_threadpool


async def stream_in_threadpool(factory: Callable[[], Iterator[Any]]) -> AsyncIterator[Any]:
    """Produce one chunk at a time; never materialize the complete response.

    Starlette uses AnyIO's shared capacity-limited worker pool. An in-flight
    synchronous next() is cooperative only at its return/timeout boundary.
    The adapter must allow sequential calls from different worker threads.
    """
    iterator = await run_in_threadpool(lambda: iter(factory()))
    try:
        async for chunk in iterate_in_threadpool(iterator):
            yield chunk
    finally:
        close = getattr(iterator, "close", None)
        if close is not None:
            # SSE cancellation must not skip resource cleanup. This closes this
            # request's iterator, not the shared provider client.
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(close)
