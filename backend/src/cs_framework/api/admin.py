"""管理端 API：会话管理、统计仪表盘、模型/RAG/知识库配置、提示词管理。

所有端点挂载在 /api/admin/ 下，与对话端 /api/chat 共用同一 FastAPI app。
"""

from __future__ import annotations

import logging
import json
import os
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from ..index_gate import IndexBusy

logger = logging.getLogger("cs_framework.admin")

router = APIRouter(prefix="/api/admin", tags=["admin"])


def check_index_path(app, path: str):
    root = app.state.kb_root
    target = Path(path).resolve()
    if target != root and root not in target.parents:
        raise HTTPException(403, "Index path must stay inside the configured knowledge root")
    if not target.exists():
        raise HTTPException(400, "Knowledge path does not exist")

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
        "analytics": mem.analytics(days=7) if mem is not None and hasattr(mem, "analytics") else {},
        "latest_evaluation": getattr(request.app.state, "latest_evaluation", None),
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

    providers = {}
    if cfg.source and Path(cfg.source).is_file():
        import tomllib
        with Path(cfg.source).open("rb") as stream:
            raw_providers = tomllib.load(stream).get("providers", {})
        providers = {
            name: {key: value for key, value in item.items()
                   if key in {"label", "base_url", "llm_model", "embed_model", "embed_dim", "note"}}
            for name, item in raw_providers.items()
        }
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
            for name, p in providers.items()
        },
        "vectorstore": {
            "kind": cfg.vectorstore.kind,
            "collection": cfg.vectorstore.collection,
            "milvus_uri": cfg.vectorstore.milvus_uri,
            "on_unreachable": cfg.vectorstore.on_unreachable,
        },
    }


class ActiveModelUpdate(BaseModel):
    llm: str
    embedder: str


@router.put("/models/active")
def update_active_models(request: Request, body: ActiveModelUpdate) -> dict:
    """选择已声明的供应商；模型生命周期仍由进程重启负责。"""
    from ..config import ModelConfigError, set_active

    cfg = request.app.state.model_config
    if cfg is None or cfg.source is None:
        raise HTTPException(503, "模型配置文件未加载")
    available = set(cfg.providers)
    if body.llm not in available or body.embedder not in available:
        raise HTTPException(422, f"未知供应商，可用：{sorted(available)}")
    try:
        set_active("llm", body.llm, cfg.source)
        set_active("embedder", body.embedder, cfg.source)
    except ModelConfigError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"ok": True, "restart_required": True,
            "active": {"llm": body.llm, "embedder": body.embedder}}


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
        "runtime": pipeline.runtime_settings(),
    }


class RagUpdate(BaseModel):
    splitter: str
    chunk_size: int = 500
    chunk_overlap: int = 50
    retriever: str = "hybrid"
    retriever_mode: str = "hybrid"
    top_k: int = 20
    reranker: str = "identity"
    rerank_k: int = 5
    min_score: float | None = None
    path: str | None = None


@router.put("/rag")
def update_rag_config(request: Request, body: RagUpdate) -> dict:
    """应用并持久化检索策略，同时重建知识索引。"""
    app = request.app
    target = str(Path(body.path).resolve()) if body.path else str(app.state.kb_root)
    check_index_path(app, target)
    settings = body.model_dump(exclude={"path"})
    if body.retriever == "dense_only":
        settings["retriever_mode"] = "dense"
    try:
        report = app.state.pipeline.reconfigure_and_index([target], **settings)
    except (ValueError, KeyError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except IndexBusy as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        app.state.index_error = "RAG strategy update failed; previous component selection restored"
        raise HTTPException(500, f"策略应用失败：{exc}") from exc
    app.state.index_error = None
    app.state.index_report = {"documents": report.documents, "chunks": report.chunks,
                              "sources": report.sources}
    runtime_path = app.state.runtime_settings_path
    runtime_path.parent.mkdir(parents=True, exist_ok=True)
    temp = runtime_path.with_suffix(".tmp")
    temp.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, runtime_path)
    return {"ok": True, "runtime": app.state.pipeline.runtime_settings(),
            "index": app.state.index_report}


class EvaluationCase(BaseModel):
    query: str
    expected_sources: list[str]


class EvaluationRequest(BaseModel):
    cases: list[EvaluationCase]
    top_k: int = 5


@router.post("/rag/evaluate")
def evaluate_retrieval(request: Request, body: EvaluationRequest) -> dict:
    """用带标注的 query/source 集计算宏平均 Recall@K。"""
    if not body.cases or len(body.cases) > 500:
        raise HTTPException(422, "cases must contain 1 to 500 items")
    if not 1 <= body.top_k <= 50:
        raise HTTPException(422, "top_k must be between 1 and 50")
    details = []
    recalls = []
    for case in body.cases:
        expected = set(case.expected_sources)
        if not expected:
            raise HTTPException(422, "expected_sources cannot be empty")
        hits = request.app.state.pipeline.retrieve(case.query)[:body.top_k]
        actual = [str(hit.document.metadata.get("source", "")) for hit in hits]
        matched = expected.intersection(actual)
        recall = len(matched) / len(expected)
        recalls.append(recall)
        details.append({"query": case.query, "expected_sources": sorted(expected),
                        "actual_sources": actual, "matched_sources": sorted(matched),
                        "recall": round(recall, 4)})
    result = {"top_k": body.top_k, "case_count": len(details),
              "recall_at_k": round(sum(recalls) / len(recalls) * 100, 2),
              "evaluated_at": time.time(), "details": details}
    request.app.state.latest_evaluation = result
    return result


@router.post("/models/probe")
def probe_models(request: Request) -> dict:
    """对当前向量和生成模型各发一次最小请求，返回连接结果与耗时。"""
    from ..compat.lc import HumanMessage

    pipeline = request.app.state.pipeline
    result = {}
    for role, call in {
        "embedder": lambda: pipeline.embedder.embed_query("连接测试"),
        "llm": lambda: pipeline.llm.invoke([HumanMessage(content="只回复 OK")]),
    }.items():
        started = time.perf_counter()
        try:
            value = call()
            result[role] = {"ok": True,
                            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                            "dimension": len(value) if role == "embedder" else None}
        except Exception as exc:
            result[role] = {"ok": False,
                            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                            "error": type(exc).__name__}
    return result


# ═══════════════════════════════════════════════════════════════════════════
#  知识库管理
# ═══════════════════════════════════════════════════════════════════════════


class IndexRequest(BaseModel):
    path: str | None = None
    recreate: bool = False


@router.post("/knowledge/index")
def reindex(request: Request, body: IndexRequest) -> dict:
    """重建知识库索引。"""
    pipeline = request.app.state.pipeline
    target = str(Path(body.path).resolve()) if body.path else str(request.app.state.kb_root)
    check_index_path(request.app, target)
    try:
        report = pipeline.index([target], recreate=body.recreate)
    except IndexBusy as e:
        raise HTTPException(409, str(e)) from e
    except Exception as e:
        request.app.state.index_error = "Knowledge index update failed; check server logs"
        raise HTTPException(500, f"索引失败：{e}") from e
    request.app.state.index_error = None
    request.app.state.index_report = {"documents": report.documents, "chunks": report.chunks, "sources": report.sources}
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
    try:
        ok = loader.set(body.section, body.key, body.value)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not ok:
        raise HTTPException(500, "提示词写入失败")
    return {"ok": True, "section": body.section, "key": body.key}


# ═══════════════════════════════════════════════════════════════════════════
#  配置热重载
# ═══════════════════════════════════════════════════════════════════════════


@router.post("/reload")
def reload_config(request: Request) -> dict:
    """Reload prompts; model/store/Skill lifecycle changes require a restart."""
    app = request.app

    # Models/stores cannot be swapped safely under active streams. Their lifecycle
    # belongs to process startup; expose this limitation instead of lying about it.
    # 同时重载提示词加载器
    from ..prompts import PromptLoader

    previous = getattr(app.state, "prompt_loader", None)
    loader = PromptLoader(str(previous.path) if previous else None)
    try:
        loader.load()
        app.state.prompt_loader = loader
        app.state.pipeline._prompt_loader = loader
        if app.state.stack is not None:
            app.state.stack.prompt_loader = loader
    except Exception as exc:
        raise HTTPException(400, "Prompt configuration is invalid; previous configuration retained") from exc

    return {"ok": True, "prompts_applied": True, "models_applied": False,
            "restart_required_for": ["models.toml", "capabilities.toml", "environment"],
            "source": str(loader.path)}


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
