"""框架领域类型。只依赖标准库 + compat。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..compat.lc import Document


@dataclass(frozen=True)
class Retrieved:
    """一次召回结果。携带来源标记，供审计与出处展示使用。"""

    document: Document
    score: float
    retriever: str          # 哪个召回器给出的，如 "dense" / "sparse" / "fused"
    rank: int = 0

    @property
    def doc_id(self) -> str:
        return str(self.document.metadata.get("doc_id", ""))


@dataclass(frozen=True)
class Refusal:
    """拒答。拒答是一等结果，不是错误——不得被伪装成正常回答。"""

    reason: str             # no_hit | low_score | high_risk | upstream_error
    detail: str = ""
    top_score: float | None = None


@dataclass(frozen=True)
class Answer:
    text: str
    citations: tuple[Retrieved, ...] = ()
    prompt: str = ""


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ToolResult:
    call: ToolCall
    ok: bool
    output: Any = None
    error: str = ""


@dataclass(frozen=True)
class SkillSpec:
    """能力包 = 一组 function + 一段 prompt 片段 + 触发条件（决策 5）。"""

    name: str
    description: str
    functions: tuple[str, ...] = ()          # 引用的 function 名
    prompt_fragment: str = ""
    triggers: tuple[str, ...] = ()           # 触发短语 / 关键词，供路由参考
    meta: dict[str, Any] = field(default_factory=dict)
