"""编排层：LangGraph 状态图 + 转人工（interrupt）。

流式设计说明：**不在图内做 token 流**。图只负责控制流（检索 / 拒答 / 转人工 / 组装 prompt），
token 流由 API 层在 phase == "generate" 时自己吐。

理由：把可调用对象放进 graph state 会破坏 checkpointer 的可序列化要求，
而用 LangGraph 的 custom stream writer 会把 SSE 帧格式耦合进图里。
拆开之后，图可以独立单测，SSE 帧也只在 api 层定义。
"""

from __future__ import annotations

import os
import sqlite3
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from .compat.lc import Document
from .interfaces.types import Retrieved

# 转人工触发（调研 :215–217：明确要求人工 / 强烈负面情绪 / 陷入循环）
HANDOFF_PHRASES = ("转人工", "人工客服", "找个人", "转接人工", "我要人工", "human", "agent")
NEGATIVE_PHRASES = ("投诉", "退钱", "骗子", "垃圾", "差评", "无语", "气死", "曝光")


class ChatState(TypedDict, total=False):
    thread_id: str
    query: str
    hits: list[dict]
    phase: str                 # refuse | handoff | generate
    refusal_reason: str
    refusal_detail: str
    refusal_top_score: float | None
    prompt: str
    citations: list[dict]
    handoff: dict[str, Any]
    history: list[list[str]]
    skill_name: str
    skill_prompt: str


def should_handoff(query: str, history: list[list[str]]) -> str | None:
    """返回转人工理由，None 表示不需要。"""
    q = query.strip()
    if any(p in q.lower() for p in HANDOFF_PHRASES):
        return "用户明确要求人工"
    if any(p in q for p in NEGATIVE_PHRASES):
        return "检测到强烈负面情绪"
    same = [h for h in history if h and h[-1] == q]
    if len(same) >= 2:
        return "用户重复提问，疑似陷入循环"
    return None


def _dict_to_doc(d: dict) -> Document:
    return Document(page_content=d.get("text", ""),
                    metadata={"doc_id": d.get("doc_id"), "source": d.get("source"),
                              "chunk_index": d.get("chunk_index")})


def _hit_to_dict(h) -> dict:
    d = h.document
    return {"doc_id": h.doc_id, "source": d.metadata.get("source"),
            "chunk_index": d.metadata.get("chunk_index"), "score": h.score,
            "retriever": h.retriever, "text": d.page_content}


def build_graph(pipeline, *, checkpointer=None):
    def node_retrieve(state: ChatState) -> ChatState:
        hits = pipeline.retrieve(state["query"], history=state.get("history"))
        return {"hits": [_hit_to_dict(h) for h in hits]}

    def node_refuse(state: ChatState) -> ChatState:
        hits = [Retrieved(document=_dict_to_doc(h), score=h["score"],
                          retriever=h["retriever"]) for h in state.get("hits", [])]
        refused = pipeline.judge(hits)
        assert refused is not None
        return {"phase": "refuse", "refusal_reason": refused.reason,
                "refusal_detail": refused.detail, "refusal_top_score": refused.top_score}

    def node_handoff(state: ChatState) -> ChatState:
        reason = should_handoff(state["query"], state.get("history") or [])
        payload = {"reason": reason, "query": state["query"],
                   "pack": {"hits": state.get("hits", []),
                            "history": state.get("history") or []}}
        reply = interrupt(payload)          # ← 挂起，等人工
        return {"phase": "done", "handoff": {"reason": reason, "human_reply": reply}}

    def node_prepare(state: ChatState) -> ChatState:
        from .interfaces.types import SkillSpec
        hits = [Retrieved(document=_dict_to_doc(h), score=h["score"],
                          retriever=h["retriever"]) for h in state.get("hits", [])]
        return {"phase": "generate",
                "prompt": pipeline.build_prompt(state["query"], hits, history=state.get("history"),
                    skill=SkillSpec(name=state.get("skill_name", ""), description="",
                                    prompt_fragment=state.get("skill_prompt", "")) if state.get("skill_name") else None),
                "citations": state.get("hits", [])}

    def route(state: ChatState) -> str:
        """路由优先级：转人工 > 拒答 > 生成。

        ⚠ 顺序不能反：用户明确说「转人工」时，即使知识库为空也必须转人工，
          不能被拒答吞掉。这是曾经写反过的地方。
        """
        if should_handoff(state["query"], state.get("history") or []):
            return "handoff"
        hits = state.get("hits", [])
        objs = [Retrieved(document=_dict_to_doc(h), score=h["score"],
                          retriever=h["retriever"]) for h in hits]
        if pipeline.judge(objs) is not None:
            return "refuse"
        return "prepare"

    g = StateGraph(ChatState)
    g.add_node("retrieve", node_retrieve)
    g.add_node("refuse", node_refuse)
    g.add_node("handoff", node_handoff)
    g.add_node("prepare", node_prepare)
    g.add_edge(START, "retrieve")
    g.add_conditional_edges("retrieve", route,
                            {"refuse": "refuse", "handoff": "handoff", "prepare": "prepare"})
    g.add_edge("refuse", END)
    g.add_edge("handoff", END)
    g.add_edge("prepare", END)
    return g.compile(checkpointer=checkpointer)


def make_checkpointer(kind: str | None = None, *, sqlite_path: str = "cs_state.sqlite3"):
    """⚠ 高并发约束 H1：会话状态不得停在进程内存。

    sqlite 是**单机开发**默认值，不是生产方案 —— 它是单文件 + 单写锁，
    在高并发下会成为瓶颈（H2）。生产替换为 PostgresSaver 即可，改这一处。
    """
    kind = (kind or os.getenv("CS_CHECKPOINT", "sqlite")).lower()
    if kind == "memory":
        from langgraph.checkpoint.memory import InMemorySaver

        return InMemorySaver()
    conn = sqlite3.connect(os.getenv("CS_CHECKPOINT_DB", sqlite_path), check_same_thread=False)
    from langgraph.checkpoint.sqlite import SqliteSaver

    saver = SqliteSaver(conn)
    saver.setup()
    return saver
