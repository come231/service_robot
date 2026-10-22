"""管理端 API：会话管理、统计仪表盘、模型/RAG/知识库配置、提示词管理。

所有端点挂载在 /api/admin/ 下，与对话端 /api/chat 共用同一 FastAPI app。
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

logger = logging.getLogger("cs_framework.admin")

router = APIRouter(prefix="/api/admin", tags=["admin"])

# ── 工具函数 ────────────────────────────────────────────────────────────


def _get_memory(app):
    """取当前 SqliteMemory 实例，不可用时返回 None。"""
    pipeline = app.state.pipeline
    mem = getattr(pipeline, "memory", None)
    if mem is None:
        return None
    # 检查有没有管理端需要的方法
    if not hasattr(mem, "list_sessions"):
        return None
    return mem


def _get_stack(app):
    return getattr(app.state, "stack", None)


# ═══════════════════════════════════════════════════════════════════════════
#  仪表盘
# ═══════════════════════════════════════════════════════════════════════════


@router.get("/dashboard")
def dashboard(request: Request) -> dict:
    """总览仪表盘：会话数、转人工率、拒答率、知识库状态。"""
    mem = _get_memory(request.app)
    pipeline = request.app.state.pipeline

    stats = {}
    if mem is not None and hasattr(mem, "stats"):
        stats = mem.stats()

    store_info = {}
    if hasattr(pipeline.store, "describe"):
        store_info = pipeline.store.describe()
    try:
        store_info["count"] = pipeline.store.count()
    except Exception:
        store_info["count"] = None

    return {
        "stats": stats,
        "store": store_info,
        "config": {
            "llm": pipeline.config.llm,
            "embedder": pipeline.config.embedder,
            "vectorstore": pipeline.config.vectorstore,
            "memory": pipeline.config.memory,
            "min_score": pipeline.config.min_score,
        },
    }


# ═══════════════════════════════════════════════════════════════════════════
#  会话管理
# ═══════════════════════════════════════════════════════════════════════════


class SessionUpdate(BaseModel):
    title: str | None = None


@router.get("/sessions")
def list_sessions(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str = Query(""),
) -> dict:
    """会话列表（分页 + 搜索）。"""
    mem = _get_memory(request.app)
    if mem is None:
        return {"items": [], "total": 0, "page": page, "page_size": page_size}

    offset = (page - 1) * page_size
    items = mem.list_sessions(offset=offset, limit=page_size, search=search)
    total = mem.session_count(search=search) if hasattr(mem, "session_count") else len(items)

    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/sessions/{thread_id}")
def session_detail(request: Request, thread_id: str) -> dict:
    """单会话详情（含消息列表）。"""
    mem = _get_memory(request.app)
    if mem is None:
        raise HTTPException(503, "会话存储未就绪（需启用 SqliteMemory）")

    detail = mem.session_detail(thread_id) if hasattr(mem, "session_detail") else None
    if detail is None:
        raise HTTPException(404, f"会话 {thread_id} 不存在")
    return detail


@router.delete("/sessions/{thread_id}")
def delete_session(request: Request, thread_id: str) -> dict:
    """删除会话及其消息。"""
    mem = _get_memory(request.app)
    if mem is None:
        raise HTTPException(503, "会话存储未就绪")

    if not hasattr(mem, "delete_session"):
        raise HTTPException(501, "当前存储后端不支持删除")

    deleted = mem.delete_session(thread_id)
    return {"ok": deleted, "thread_id": thread_id}


@router.patch("/sessions/{thread_id}")
def update_session(request: Request, thread_id: str, body: SessionUpdate) -> dict:
    """更新会话标题。"""
    mem = _get_memory(request.app)
    if mem is None:
        raise HTTPException(503, "会话存储未就绪")

    if body.title is not None and hasattr(mem, "update_title"):
        mem.update_title(thread_id, body.title)
    return {"ok": True, "thread_id": thread_id}


# ═══════════════════════════════════════════════════════════════════════════
#  模型配置
# ═══════════════════════════════════════════════════════════════════════════


@router.get("/models")
def get_models(request: Request) -> dict:
    """当前模型与向量库配置。"""
    cfg = request.app.state.model_config
    if cfg is None:
        return {"error": "模型配置未加载"}

    return {
        "active": cfg.describe(),
        "providers": {
            name: {
                "label": p.get("label", name),
                "base_url": p.get("base_url", ""),
                "llm_model": p.get("llm_model", ""),
                "embed_model": p.get("embed_model", ""),
                "embed_dim": p.get("embed_dim"),
                "note": p.get("note", ""),
            }
            for name, p in cfg._raw.get("providers", {}).items()
        } if hasattr(cfg, "_raw") else {},
        "vectorstore": {
            "kind": cfg.vectorstore.kind,
            "collection": cfg.vectorstore.collection,
            "milvus_uri": cfg.vectorstore.milvus_uri,
            "on_unreachable": cfg.vectorstore.on_unreachable,
        },
    }


# ═══════════════════════════════════════════════════════════════════════════
#  RAG 策略配置
# ═══════════════════════════════════════════════════════════════════════════


@router.get("/rag")
def get_rag_config(request: Request) -> dict:
    """当前 RAG 管线配置：切分、召回、重排、拒答阈值等。"""
    pipeline = request.app.state.pipeline
    reg = request.app.state.registry
    model_cfg = request.app.state.model_config

    cfg = pipeline.config
    return {
        "pipeline": {
            "knowledge_connector": cfg.knowledge_connector,
            "splitter": cfg.splitter,
            "embedder": cfg.embedder,
            "retriever": cfg.retriever,
            "vectorstore": cfg.vectorstore,
            "reranker": cfg.reranker,
            "llm": cfg.llm,
            "memory": cfg.memory,
            "min_score": cfg.min_score,
        },
        "rag_settings": {
            "min_score": model_cfg.rag.min_score,
            "top_k": model_cfg.rag.top_k,
            "rerank_k": model_cfg.rag.rerank_k,
        } if model_cfg and hasattr(model_cfg, "rag") else None,
        "available": {
            ep["key"]: [impl["name"] for impl in ep["implementations"]]
            for ep in reg.describe()["extension_points"]
        },
    }


# ═══════════════════════════════════════════════════════════════════════════
#  知识库管理
# ═══════════════════════════════════════════════════════════════════════════


class IndexRequest(BaseModel):
    path: str
    recreate: bool = False


@router.post("/knowledge/index")
def reindex(request: Request, body: IndexRequest) -> dict:
    """重建知识库索引。"""
    pipeline = request.app.state.pipeline
    try:
        report = pipeline.index([body.path], recreate=body.recreate)
    except Exception as e:
        raise HTTPException(500, f"索引失败：{e}") from e
    return {
        "documents": report.documents,
        "chunks": report.chunks,
        "sources": report.sources,
        "vectorstore": pipeline.config.vectorstore,
    }


@router.get("/knowledge/stats")
def knowledge_stats(request: Request) -> dict:
    """知识库实况。"""
    pipeline = request.app.state.pipeline
    store = pipeline.store
    desc = store.describe() if hasattr(store, "describe") else {}
    try:
        desc["document_count"] = store.count()
    except Exception:
        desc["document_count"] = None
    desc["last_index"] = getattr(request.app.state, "index_report", None)
    desc["last_index_error"] = getattr(request.app.state, "index_error", None)
    return desc


# ═══════════════════════════════════════════════════════════════════════════
#  提示词管理
# ═══════════════════════════════════════════════════════════════════════════


@router.get("/prompts")
def get_prompts(request: Request) -> dict:
    """当前提示词配置（只读）。"""
    loader = getattr(request.app.state, "prompt_loader", None)
    if loader is None:
        return {"error": "提示词配置未加载"}
    try:
        return loader.describe()
    except Exception as e:
        return {"error": f"提示词配置读取失败：{e}"}


class PromptUpdate(BaseModel):
    section: str     # "default" | "refusal_messages" | "profile.ecommerce"
    key: str         # "system" | "user" | "no_hit" | ...
    value: str


@router.put("/prompts")
def update_prompt(request: Request, body: PromptUpdate) -> dict:
    """更新提示词配置并写回 prompts.toml。"""
    loader = getattr(request.app.state, "prompt_loader", None)
    if loader is None:
        raise HTTPException(503, "提示词配置未加载")
    if not hasattr(loader, "set"):
        raise HTTPException(501, "当前提示词加载器不支持写操作")
    ok = loader.set(body.section, body.key, body.value)
    if not ok:
        raise HTTPException(500, "提示词写入失败")
    return {"ok": True, "section": body.section, "key": body.key}


# ═══════════════════════════════════════════════════════════════════════════
#  配置热重载
# ═══════════════════════════════════════════════════════════════════════════


@router.post("/reload")
def reload_config(request: Request) -> dict:
    """热重载 models.toml：重新解析配置并更新 app.state.model_config，
    同时重建 prompt_loader 以反映 prompts.toml 的变更。"""
    from ...config import load_model_config

    app = request.app
    try:
        cfg = load_model_config()
    except Exception as e:
        raise HTTPException(400, f"配置重载失败：{e}") from e

    app.state.model_config = cfg
    # 同时重载提示词加载器
    from ...prompts import PromptLoader

    loader = PromptLoader()
    try:
        loader.load()
        app.state.prompt_loader = loader
    except Exception:
        pass  # 保留旧 loader

    return {"ok": True, "source": str(cfg.source), "ready_roles": cfg.ready_roles()}


# ═══════════════════════════════════════════════════════════════════════════
#  Function / Skill 列表
# ═══════════════════════════════════════════════════════════════════════════


@router.get("/functions")
def list_functions(request: Request) -> list[dict]:
    """已注册的 function calling 列表。"""
    return request.app.state.functions.describe()


@router.get("/skills")
def list_skills(request: Request) -> list[dict]:
    """已注册的 skill 列表。"""
    return request.app.state.skills.describe()


# ═══════════════════════════════════════════════════════════════════════════
#  安全事件
# ═══════════════════════════════════════════════════════════════════════════


@router.get("/security-events")
def list_security_events(request: Request) -> list[dict]:
    """最近的安全事件（身份伪造、非白名单调用等）。"""
    gw = request.app.state.gateway
    events_list = getattr(gw, "security_events", [])
    return [
        {"kind": e.kind, "function": e.function, "detail": e.detail}
        for e in events_list[-50:]  # 最近 50 条
    ]


# ═══════════════════════════════════════════════════════════════════════════
#  审计留痕
# ═══════════════════════════════════════════════════════════════════════════


@router.get("/audit/{thread_id}")
def get_audit_trail(request: Request, thread_id: str,
                    limit: int = Query(100, ge=1, le=500)) -> list[dict]:
    """查询某个会话的完整审计记录（输入、检索、决策、生成、错误）。"""
    mem = _get_memory(request.app)
    if mem is None or not hasattr(mem, "audit_trail"):
        raise HTTPException(503, "审计功能未就绪（需启用 SqliteMemory）")
    return mem.audit_trail(thread_id, limit=limit)