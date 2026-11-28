"""HTTP-level regressions: synchronous work must not monopolize the loop."""
import asyncio
import time
from types import SimpleNamespace

import httpx
import pytest
import anyio

from cs_framework.api.app import build_app
from cs_framework.pipeline import PipelineConfig
from cs_framework.profiles import build_registry
from tests.conftest import FIXTURE
from cs_framework.api.streaming import stream_in_threadpool


def make_app():
    return build_app(kb_path=str(FIXTURE), registry=build_registry(with_models=False),
                     config=PipelineConfig(vectorstore="memory", memory="inproc"),
                     checkpointer_kind="memory")


class SlowModel:
    def stream(self, messages):
        time.sleep(0.7)
        yield SimpleNamespace(content="第一块")
        yield SimpleNamespace(content="第二块")


@pytest.mark.parametrize("phase", ["model", "graph", "memory"])
def test_synchronous_chat_work_does_not_block_other_http_requests(phase, monkeypatch):
    app = make_app()
    if phase == "model":
        app.state.pipeline.llm = SlowModel()
    elif phase == "graph":
        original = app.state.graph.invoke

        def delayed(*args, **kwargs):
            time.sleep(0.7)
            return original(*args, **kwargs)

        monkeypatch.setattr(app.state.graph, "invoke", delayed)
    else:
        original = app.state.pipeline.memory.history

        def delayed(*args, **kwargs):
            time.sleep(0.7)
            return original(*args, **kwargs)

        monkeypatch.setattr(app.state.pipeline.memory, "history", delayed)

    async def scenario():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                started = time.monotonic()
                chat = asyncio.create_task(client.post("/api/chat", json={"message": "营业时间"}))
                await asyncio.sleep(0.03)
                health = await client.get("/api/health")
                latency = time.monotonic() - started
                response = await chat
                assert health.status_code == 200
                assert response.status_code == 200
                assert '"stage": "answered"' in response.text
                assert latency < 0.4, f"{phase} blocked the event loop for {latency:.3f}s"

    asyncio.run(scenario())


def test_slow_model_does_not_delay_a_different_chat():
    app = make_app()

    class SelectiveModel:
        def stream(self, messages):
            if "慢请求" in messages[0].content:
                time.sleep(0.7)
            yield SimpleNamespace(content="回答")

    app.state.pipeline.llm = SelectiveModel()

    async def scenario():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                started = time.monotonic()
                slow = asyncio.create_task(client.post("/api/chat", json={"message": "慢请求", "thread_id": "slow"}))
                await asyncio.sleep(0.03)
                fast = await client.post("/api/chat", json={"message": "营业时间", "thread_id": "fast"})
                latency = time.monotonic() - started
                await slow
                assert fast.status_code == 200
                assert latency < 0.4, f"Unrelated chat took {latency:.3f}s"

    asyncio.run(scenario())


def test_stream_bridge_consumes_incrementally_and_closes_early():
    seen = []

    def stream():
        try:
            seen.append("first")
            yield "first"
            seen.append("second")
            yield "second"
        finally:
            seen.append("closed")

    async def scenario():
        bridge = stream_in_threadpool(stream)
        assert await anext(bridge) == "first"
        assert seen == ["first"], "Must not collect the whole provider response"
        await bridge.aclose()
        assert seen == ["first", "closed"]

    asyncio.run(scenario())


def test_cancelled_stream_closes_iterator_after_inflight_next_returns():
    seen = []

    def stream():
        try:
            yield "first"
            time.sleep(0.15)
            yield "second"
        finally:
            seen.append("closed")

    async def scenario():
        with anyio.move_on_after(0.03) as scope:
            async for _ in stream_in_threadpool(stream):
                pass
        assert scope.cancel_called
        assert seen == ["closed"]

    asyncio.run(scenario())
