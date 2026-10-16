"""HTTP 层：FastAPI + SSE。

流式分层：图只做控制流，token 流在这里吐（理由见 graph.py 模块注释）。
装配：由 profiles.build_stack 按 backend/config/models.toml 决定每一层
用真实模型（OpenAI 兼容协议）还是占位实现 —— 没有 key 也能起服务。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from ..graph import build_graph, make_checkpointer
from ..pipeline import PipelineConfig, RagPipeline
from ..profiles import build_registry, build_stack
from ..tools import FunctionRegistry, LocalToolGateway, SkillRegistry
from . import events

logger = logging.getLogger("cs_framework")


class ChatRequest(BaseModel):
    message: str
    thread_id: str | None = None


class ResumeRequest(BaseModel):
    thread_id: str
    reply: str


class IndexRequest(BaseModel):
    path: str


def _make_lifespan(pipeline, kb_path: str):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(app):
        try:
            pipeline.index([kb_path])
        except Exception:
            pass          # 夹具不存在时保持空索引 —— 这正是拒答要覆盖的路径
        yield

    return lifespan


def build_app(*, kb_path: str = "tests/fixtures/toy_kb",
              client: Any | None = None,
              registry=None,
              config: PipelineConfig | None = None,
              checkpointer_kind: str | None = None,
              model_config=None,
              with_models: bool = True,
              force_placeholders: bool = False) -> FastAPI:
    """装配应用。

    * 默认路径：`build_stack()` 读 config/models.toml → 两层各自决定真实模型或占位。
    * 显式传入 registry / config 时（测试与实验用）：走老路径，不做模型装配。
    """
    if client is None:
        from qdrant_client import QdrantClient

        client = QdrantClient(":memory:")

    stack = None
    if registry is None and config is None:
        stack = build_stack(model_config=model_config, with_models=with_models,
                            force_placeholders=force_placeholders)
        registry = stack.registry
        pipeline = stack.pipeline(client=client)
        for w in stack.warnings:
            logger.warning("[模型装配] %s", w)
    else:
        registry = registry or build_registry(with_models=with_models)
        pipeline = RagPipeline(registry, config or PipelineConfig(), client=client)
    graph = build_graph(pipeline, checkpointer=make_checkpointer(checkpointer_kind))

    functions = FunctionRegistry()
    for tool_name in registry.names("tool"):          # 扩展点实现直接进网关白名单
        functions.register_tool(registry.create("tool", tool_name))
    skills = SkillRegistry(functions)
    gateway = LocalToolGateway(functions)

    app = FastAPI(title="智能客服框架", version="0.1.0",
                  lifespan=_make_lifespan(pipeline, kb_path))
    app.add_middleware(
        CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
    )
    app.state.pipeline = pipeline
    app.state.graph = graph
    app.state.registry = registry
    app.state.functions = functions
    app.state.skills = skills
    app.state.gateway = gateway
    app.state.stack = stack
    app.state.model_config = stack.model_config if stack else None

    def _models_snapshot() -> dict:
        cfg = app.state.model_config
        if cfg is None:
            return {"llm": {"provider": None, "ready": False},
                    "embedder": {"provider": None, "ready": False},
                    "hint": "未装配模型配置（走占位实现）"}
        return {
            role: {"provider": cfg.by_role(role).provider,
                   "model": cfg.by_role(role).model or None,
                   "ready": cfg.by_role(role).ready}
            for role in ("llm", "embedder")
        }

    # ── 自描述：可组装性的对外体现 ───────────────────────────────────────
    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True,
                "extensions": {ep["key"]: len(ep["implementations"])
                               for ep in registry.describe()["extension_points"]},
                "models": _models_snapshot()}

    @app.get("/api/extensions")
    def extensions() -> dict:
        return registry.describe()

    @app.get("/api/config")
    def model_settings() -> dict:
        """当前模型配置（key 已打码）+ 未就绪原因 + 装配告警。

        前端/运维不用猜现在到底在跑真模型还是占位：这里如实说。
        """
        cfg = app.state.model_config
        return {
            "active": cfg.describe() if cfg else None,
            "pipeline": {"llm": pipeline.config.llm if hasattr(pipeline, "config") else None,
                         "embedder": pipeline.config.embedder if hasattr(pipeline, "config") else None},
            "warnings": list(stack.warnings) if stack else [],
        }

    @app.get("/api/functions")
    def list_functions() -> list[dict]:
        return functions.describe()

    @app.get("/api/skills")
    def list_skills() -> list[dict]:
        return skills.describe()

    @app.post("/api/admin/index")
    def do_index(req: IndexRequest) -> dict:
        report = pipeline.index([req.path])
        return {"documents": report.documents, "chunks": report.chunks,
                "sources": report.sources}

    # ── 会话 ────────────────────────────────────────────────────────────
    @app.post("/api/chat")
    async def chat(req: ChatRequest):
        if not req.message.strip():
            raise HTTPException(400, "message 不能为空")
        thread_id = req.thread_id or str(uuid.uuid4())
        history = pipeline.memory.history(thread_id)
        pipeline.memory.append(thread_id, "user", req.message)
        cfg = {"configurable": {"thread_id": thread_id}}
        state = {"thread_id": thread_id, "query": req.message,
                 "history": [list(h) for h in history]}

        def emit(event: str, **payload) -> dict:
            """每帧都带 thread_id —— 前端从任意一帧都能拿到续话所需的值，无需 ack 帧。"""
            return events.frame(event, thread_id=thread_id, **payload)

        async def gen():
            try:
                result = graph.invoke(state, cfg)
            except Exception as e:  # 任何内部异常都不得变成 500
                logger.exception("chat 处理失败 thread_id=%s", thread_id)
                yield emit(events.ERROR, message=events.safe_error(e))
                return

            if "__interrupt__" in result:
                intr = result["__interrupt__"][0]
                payload = getattr(intr, "value", {}) or {}
                yield emit(events.HANDOFF, reason=payload.get("reason", "转人工"),
                           pack=payload.get("pack", {}))
                yield emit(events.DONE, stage="handoff")
                return

            phase = result.get("phase")
            if phase == "refuse":
                yield emit(events.REFUSAL, reason=result.get("refusal_reason"),
                           detail=result.get("refusal_detail"),
                           top_score=result.get("refusal_top_score"))
                pipeline.memory.append(thread_id, "assistant", "[拒答]")
                yield emit(events.DONE, stage="refused")
                return

            if phase == "done":            # resume 之后的收尾
                yield emit(events.DONE, stage="resumed")
                return

            if phase == "generate":
                from ..compat.lc import HumanMessage

                full = []
                for chunk in pipeline.llm.stream([HumanMessage(content=result["prompt"])]):
                    piece = chunk.content if isinstance(chunk.content, str) else ""
                    if piece:
                        full.append(piece)
                        yield emit(events.TOKEN, text=piece)
                text = "".join(full)
                pipeline.memory.append(thread_id, "assistant", text)
                yield emit(events.DONE, stage="answered",
                           citations=result.get("citations", []))
                return

            yield emit(events.ERROR, message=f"未知 phase={phase!r}")

        return EventSourceResponse(gen())

    @app.post("/api/handoff/resume")
    async def resume(req: ResumeRequest) -> dict:
        from langgraph.types import Command

        cfg = {"configurable": {"thread_id": req.thread_id}}
        try:
            result = graph.invoke(Command(resume=req.reply), cfg)
        except Exception as e:
            raise HTTPException(400, f"恢复失败：{type(e).__name__}: {e}") from e
        pipeline.memory.append(req.thread_id, "agent", req.reply)
        return {"ok": True, "phase": result.get("phase"),
                "handoff": result.get("handoff")}

    return app
