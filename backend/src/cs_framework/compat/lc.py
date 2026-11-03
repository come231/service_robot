"""框架中唯一允许 import LangChain 的模块。

约束（《需求分析与技术选型 v3》§1.1 / §1.2 / §1.3）：

  1. 框架其余代码只许 `from cs_framework.compat.lc import ...`，
     不许直接 `from langchain_core import ...`。由 tests/contract/test_layering.py 强制。
  2. 精确锁版本：LangChain 大版本迁移时，改动集中在本文件。
  3. INTERFACE_WHITELIST 是允许出现在扩展点接口签名上的类型白名单。
"""

from __future__ import annotations

import importlib.metadata as _md

# ── §1.2 精确锁版本（不用 ~= / ^，避免依赖漂移）──────────────────────────
PINNED = {
    "langchain-core": "1.6.10",
    "langchain-text-splitters": "1.1.3",
}


class DependencyDrift(RuntimeError):
    pass


def _assert_pins() -> None:
    for pkg, want in PINNED.items():
        try:
            got = _md.version(pkg)
        except _md.PackageNotFoundError:  # pragma: no cover
            raise DependencyDrift(f"缺少依赖 {pkg}=={want}") from None
        if got != want:
            raise DependencyDrift(
                f"{pkg} 版本漂移：期望 {want}，实际 {got}。"
                "扩展点的接口类型来自该包，升级必须走显式动作并跑全量回归。"
            )


_assert_pins()

# ── 唯一 re-export 面 ────────────────────────────────────────────────────
from langchain_core.document_loaders import BaseLoader
from langchain_core.documents import Document
from langchain_core.documents.compressor import BaseDocumentCompressor
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
)
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr
from langchain_core.outputs import (
    ChatGeneration,
    ChatGenerationChunk,
    ChatResult,
    GenerationChunk,
)
from langchain_core.retrievers import BaseRetriever
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langchain_text_splitters import RecursiveCharacterTextSplitter, TextSplitter

# ── §1.3 接口类型白名单 ──────────────────────────────────────────────────
# 扩展点实现（impl/）可以自由使用任何第三方库；
# 但 interfaces/ 与 pipeline 装配层暴露的类型只能是下列之一 + 本框架领域类型。
INTERFACE_WHITELIST: dict[str, type] = {
    "Document": Document,
    "BaseLoader": BaseLoader,
    "TextSplitter": TextSplitter,
    "Embeddings": Embeddings,
    "BaseRetriever": BaseRetriever,
    "BaseDocumentCompressor": BaseDocumentCompressor,
    "BaseChatModel": BaseChatModel,
    "BaseTool": BaseTool,
    "BaseMessage": BaseMessage,
}

__all__ = [
    "PINNED",
    "DependencyDrift",
    "INTERFACE_WHITELIST",
    "BaseLoader",
    "Document",
    "BaseDocumentCompressor",
    "Embeddings",
    "BaseChatModel",
    "AIMessage",
    "AIMessageChunk",
    "BaseMessage",
    "BaseModel",
    "ConfigDict",
    "Field",
    "PrivateAttr",
    "HumanMessage",
    "SystemMessage",
    "ChatGeneration",
    "ChatGenerationChunk",
    "GenerationChunk",
    "ChatResult",
    "BaseRetriever",
    "BaseTool",
    "RecursiveCharacterTextSplitter",
    "TextSplitter",
]
