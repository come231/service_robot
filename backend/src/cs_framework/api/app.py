"""HTTP 层：FastAPI + SSE。

流式分层：图只做控制流，token 流在这里吐（理由见 graph.py 模块注释）。
装配：由 profiles.build_stack 按 backend/config/models.toml 决定每一层
用真实模型（OpenAI 兼容协议）还是占位实现 —— 没有 key 也能起服务。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse
from starlette.concurrency import run_in_threadpool

from ..graph import build_graph, make_checkpointer
from ..pipeline import PipelineConfig, RagPipeline
from ..profiles import build_registry, build_stack
from ..prompts import PromptLoader
from ..tools import FunctionRegistry, LocalToolGateway, SkillRegistry
from . import admin, events
from .streaming import stream_in_threadpool

logger = logging.getLogger("cs_framework")


class ChatRequest(BaseModel):
    message: str
    thread_id: str | None = None


class ResumeRequest(BaseModel):
    thread_id: str
    reply: str


class IndexRequest(BaseModel):
    path: str
    recreate: bool = False       # true = 先删集合再写（避免旧点成为幽灵文档）


def _make_lifespan(pipeline, kb_path: str):
    from contextlib import asynccontextmanager

    import logging

    logger = logging.getLogger("cs_framework")

    @asynccontextmanager
    async def lifespan(app):
        try:
            report = await run_in_threadpool(pipeline.index, [kb_path])
            app.state.index_report = {"documents": report.documents, "chunks": report.chunks,
                                      "sources": report.sources}
            app.state.index_error = None
        except Exception as e:                        # noqa: BLE001
            # 夹具不存在（空知识库 = 拒答主路径）与「向量库/模型出错」是两回事，
            # 但都不该让服务起不来。**必须留痕**：否则界面只会表现成「什么都答不出」，
            # 而真实原因（比如集合名不合法）被彻底吞掉 —— 这正是踩过的坑。
            app.state.index_error = events.safe_error(e)
            app.state.index_report = None
            logger.warning("[索引] 启动索引失败（服务继续，检索结果会是空的）：%s",
                           app.state.index_error, exc_info=True)
        yield

    return lifespan


def build_app(*, kb_path: str = "tests/fixtures/toy_kb",
              client: Any | None = None,
              registry=None,
              config: PipelineConfig | None = None,
              checkpointer_kind: str | None = None,
              model_config=None,
              with_models: bool = True,
              force_placeholders: bool = False,
              vectorstore_kind: str | None = None) -> FastAPI:
    """装配应用。

    * 默认路径：`build_stack()` 读 config/models.toml → 两层各自决定真实模型或占位。
    * 显式传入 registry / config 时（测试与实验用）：走老路径，不做模型装配。
    * `vectorstore_kind`：覆盖向量库后端（测试要「不碰 Docker」时用 memory/qdrant）。
    """
    if client is None:
        from qdrant_client import QdrantClient

        client = QdrantClient(":memory:")

    stack = None
    if registry is None and config is None:
        stack = build_stack(model_config=model_config, with_models=with_models,
                            force_placeholders=force_placeholders,
                            vectorstore_kind=vectorstore_kind)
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
    app.state.prompt_loader = PromptLoader()
    try:
        app.state.prompt_loader.load()
    except Exception:
        logger.warning("提示词配置加载失败，使用内置默认值", exc_info=True)

    # ── 挂载管理端路由 ────────────────────────────────────────────────
    admin.configure_access(app)
    app.include_router(admin.router)

    def _models_snapshot() -> dict:
        cfg = app.state.model_config
        snap = {role: {"provider": None, "ready": False} for role in ("llm", "embedder")}
        snap["vectorstore"] = {"kind": pipeline.config.vectorstore, "ready": True}
        if cfg is not None:
            for role in ("llm", "embedder"):
                snap[role] = {"provider": cfg.by_role(role).provider,
                              "model": cfg.by_role(role).model or None,
                              "ready": cfg.by_role(role).ready}
            snap["vectorstore"] = {"kind": pipeline.config.vectorstore,
                                   "configured": cfg.vectorstore.kind,
                                   "ready": cfg.vectorstore.ready,
                                   "endpoint": cfg.vectorstore.endpoint or "（进程内）"}
        elif stack is None:
            snap["hint"] = "未装配模型配置（走占位实现）"
        return snap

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
        """当前模型与向量库配置（key 已打码）+ 未就绪原因 + 装配告警。

        前端/运维不用猜现在到底在跑真模型还是占位、数据进了 Milvus 还是内存：这里如实说。
        """
        cfg = app.state.model_config
        return {
            "active": cfg.describe() if cfg else None,
            "pipeline": pipeline.describe(),
            "store": pipeline.store.describe() if hasattr(pipeline.store, "describe") else {},
            "warnings": list(stack.warnings) if stack else [],
        }

    @app.get("/api/store/stats")
    def store_stats() -> dict:
        """向量库实况：后端种类、集合名、维度、当前条数、上次索引结果/失败原因。"""
        desc = pipeline.store.describe() if hasattr(pipeline.store, "describe") else {}
        try:
            desc["count"] = pipeline.store.count()
        except Exception as e:  # noqa: BLE001 —— 统计拿不到不该变成 500
            desc["count"] = None
            desc["count_error"] = events.safe_error(e)
        desc["last_index"] = getattr(app.state, "index_report", None)
        desc["last_index_error"] = getattr(app.state, "index_error", None)
        return desc

    @app.get("/api/functions")
    def list_functions() -> list[dict]:
        return functions.describe()

    @app.get("/api/skills")
    def list_skills() -> list[dict]:
        return skills.describe()

    @app.post("/api/admin/index", dependencies=[Depends(admin.require_admin)])
    def do_index(req: IndexRequest) -> dict:
        report = pipeline.index([req.path], recreate=req.recreate)
        return {"documents": report.documents, "chunks": report.chunks,
                "sources": report.sources, "store": pipeline.config.vectorstore,
                "recreate": req.recreate}

    # ── 会话 ────────────────────────────────────────────────────────────
    @app.post("/api/chat")
    async def chat(req: ChatRequest):
        if not req.message.strip():
            raise HTTPException(400, "message 不能为空")
        thread_id = req.thread_id or str(uuid.uuid4())
        history = await run_in_threadpool(pipeline.memory.history, thread_id)
        await run_in_threadpool(pipeline.memory.append, thread_id, "user", req.message)
        cfg = {"configurable": {"thread_id": thread_id}}
        state = {"thread_id": thread_id, "query": req.message,
                 "history": [list(h) for h in history]}

        def emit(event: str, **payload) -> dict:
            """每帧都带 thread_id —— 前端从任意一帧都能拿到续话所需的值，无需 ack 帧。"""
            return events.frame(event, thread_id=thread_id, **payload)

        async def gen():
            try:
                result = await run_in_threadpool(graph.invoke, state, cfg)
            except Exception as e:  # 任何内部异常都不得变成 500
                logger.exception("chat 处理失败 thread_id=%s", thread_id)
                yield emit(events.ERROR, message=events.safe_error(e))
                return

            if "__interrupt__" in result:
                intr = result["__interrupt__"][0]
                payload = getattr(intr, "value", {}) or {}
                yield emit(events.HANDOFF, reason=payload.get("reason", "转人工"),
                           pack=payload.get("pack", {}))
                # 记录转人工统计
                if hasattr(pipeline.memory, "record_handoff"):
                    await run_in_threadpool(pipeline.memory.record_handoff, thread_id)
                yield emit(events.DONE, stage="handoff")
                return

            phase = result.get("phase")
            if phase == "refuse":
                # 记录拒答统计
                if hasattr(pipeline.memory, "record_refusal"):
                    await run_in_threadpool(pipeline.memory.record_refusal, thread_id)
                yield emit(events.REFUSAL, reason=result.get("refusal_reason"),
                           detail=result.get("refusal_detail"),
                           top_score=result.get("refusal_top_score"))
                await run_in_threadpool(pipeline.memory.append, thread_id, "assistant", "[拒答]")
                yield emit(events.DONE, stage="refused")
                return

            if phase == "done":            # resume 之后的收尾
                yield emit(events.DONE, stage="resumed")
                return

            if phase == "generate":
                from ..compat.lc import HumanMessage

                full: list[str] = []
                try:
                    async for chunk in stream_in_threadpool(
                        lambda: pipeline.llm.stream([HumanMessage(content=result["prompt"])])
                    ):
                        piece = chunk.content if isinstance(chunk.content, str) else ""
                        if piece:
                            full.append(piece)
                            yield emit(events.TOKEN, text=piece)
                except Exception as e:  # noqa: BLE001
                    # 生成层超时/限流/上游 5xx 不得变成断流或 500（一期验收物 5）。
                    logger.exception("生成层失败 thread_id=%s", thread_id)
                    detail = events.safe_error(e)
                    if full:
                        # 已经吐过字，不能事后伪装成「拒答」；发受控 error 帧并正常收尾。
                        await run_in_threadpool(pipeline.memory.append, thread_id, "assistant", "[生成中断]")
                        yield emit(events.ERROR, message=detail)
                        yield emit(events.DONE, stage="error")
                    else:
                        # 一个 token 都没出：按 H6 降级为拒答，客户端仍收到完整 SSE。
                        await run_in_threadpool(pipeline.memory.append, thread_id, "assistant", "[拒答]")
                        yield emit(events.REFUSAL, reason="model_unavailable",
                                   detail=detail, top_score=None)
                        yield emit(events.DONE, stage="refused")
                    return

                text = "".join(full)
                await run_in_threadpool(pipeline.memory.append, thread_id, "assistant", text)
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
            result = await run_in_threadpool(graph.invoke, Command(resume=req.reply), cfg)
        except Exception as e:
            raise HTTPException(400, f"恢复失败：{type(e).__name__}: {e}") from e
        await run_in_threadpool(pipeline.memory.append, req.thread_id, "agent", req.reply)
        return {"ok": True, "phase": result.get("phase"),
                "handoff": result.get("handoff")}

    return app
