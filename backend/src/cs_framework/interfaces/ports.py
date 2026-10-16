"""扩展点契约（决策 4 = B：采用 LangChain 公共接口）。

本模块不定义新的抽象基类，而是把「每个扩展点对应哪个 LangChain 公共类型」
做成**数据**。理由：

  * 决策 4 选了采用 LangChain 接口，那接口本身就是 LangChain 的 ABC；
  * 做成数据之后，契约测试可以遍历它 —— 新增一个扩展点必须同时补上实现与测试，
    否则 tests/contract 会失败。这把「可替换」从文档里的承诺变成可执行的门禁。

分层的第二个作用：任何实现都不得跨层反向依赖（由 test_layering.py 强制）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ..compat.lc import (
    BaseChatModel,
    BaseDocumentCompressor,
    BaseLoader,
    BaseRetriever,
    BaseTool,
    Embeddings,
    TextSplitter,
)
from .types import Answer, Retrieved, SkillSpec, ToolResult


@runtime_checkable
class MemoryStore(Protocol):
    """会话记忆。LangGraph 的 checkpointer 负责图状态，这里负责可检索的长期记忆。"""

    def append(self, thread_id: str, role: str, content: str) -> None: ...

    def history(self, thread_id: str, limit: int = 20) -> list[tuple[str, str]]: ...


@dataclass(frozen=True)
class ExtensionPoint:
    key: str                    # 注册表里的名字，也是配置里选择实现的键
    layer: str                  # 分层归位（v3 §1.1）
    base: type                  # 契约基类
    from_langchain: bool        # 是否直接采用 LangChain 公共类型
    required_methods: tuple[str, ...]
    note: str = ""


EXTENSION_POINTS: tuple[ExtensionPoint, ...] = (
    ExtensionPoint("knowledge_connector", "1 数据接入", BaseLoader, True,
                   ("lazy_load",), "知识库连接器：本地目录 / 单个文件 / 后续可加 DB、URL"),
    ExtensionPoint("splitter", "2 索引", TextSplitter, True,
                   ("split_text",), "切分器"),
    ExtensionPoint("embedder", "2 索引", Embeddings, True,
                   ("embed_documents", "embed_query"), "向量化"),
    ExtensionPoint("reranker", "3 检索", BaseDocumentCompressor, True,
                   ("compress_documents",), "重排器"),
    ExtensionPoint("retriever", "3 检索", BaseRetriever, True,
                   ("_get_relevant_documents",), "召回器"),
    ExtensionPoint("llm", "4 生成", BaseChatModel, True,
                   ("_generate", "_llm_type"), "LLM"),
    ExtensionPoint("tool", "6 能力", BaseTool, True,
                   ("_run",), "Function / Tool"),
    # LangChain 1.x 已不提供合适的记忆基类，故用本框架自己的 Protocol
    ExtensionPoint("memory", "5 会话", MemoryStore, False,
                   ("append", "history"), "会话记忆（LangGraph checkpointer 管图状态，这里管可检索记忆）"),
)

EXTENSION_POINT_BY_KEY = {ep.key: ep for ep in EXTENSION_POINTS}


# ── 以下扩展点 LangChain 1.x 已不再提供合适基类，由本框架定义 ─────────────

@runtime_checkable
class Answerer(Protocol):
    """把召回结果变成回答（含拒答判定）。可替换：纯抽取式、LLM 生成、混合。"""

    def answer(self, query: str, hits: list[Retrieved], *, skill: SkillSpec | None) -> Answer: ...


@runtime_checkable
class ToolGateway(Protocol):
    """工具执行网关：白名单 + 参数校验 + 服务端注入身份 + 敏感操作确认。"""

    def invoke(self, name: str, arguments: dict, *, identity: dict) -> ToolResult: ...
