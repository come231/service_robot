"""生成层：LLM。

一期的 TemplateChatModel 是**抽取式占位实现**：它从 prompt 里取出上下文块的第 1 条，
直接摘录作答。这不是真模型，目的是让「检索 → 生成 → 引用」这条链路先跑通，
并让拒答之外的路径可被测试覆盖。接真实模型时新增一个实现，本类保持不动。
"""

from __future__ import annotations

import re

from ..compat.lc import (
    AIMessage,
    AIMessageChunk,
    BaseChatModel,
    ChatGeneration,
    ChatGenerationChunk,
    ChatResult,
)

_CONTEXT_RE = re.compile(r"<context>(.*?)</context>", re.S)
_ENTRY_RE = re.compile(r"^\[(\d+)\]\s*(.*?)\n(.*?)(?=^\[\d+\]|\Z)", re.S | re.M)


class EchoChatModel(BaseChatModel):
    """第二个实现：原样回显收到的最后一条消息。

    用途是证明 llm 这个扩展点可替换、且框架不依赖 TemplateChatModel 的解析行为
    （它完全不看 <context>，所以不会给出任何有依据的回答）。
    """

    max_chars: int = 120

    @property
    def _llm_type(self) -> str:
        return "echo"

    def _compose(self, messages) -> str:
        for m in reversed(list(messages)):
            c = getattr(m, "content", "")
            if isinstance(c, str) and c:
                return c[-self.max_chars:]
        return ""

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self._compose(messages)))])

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        text = self._compose(messages)
        for i in range(0, len(text), 16):
            yield ChatGenerationChunk(message=AIMessageChunk(content=text[i:i + 16]))


class TemplateChatModel(BaseChatModel):
    """抽取式占位模型：无外部依赖，deterministic。"""

    prefix: str = "根据检索到的资料："
    max_chars: int = 200

    @property
    def _llm_type(self) -> str:
        return "template-extractive"

    def _compose(self, messages) -> str:
        text = ""
        # 只抽取本轮用户消息的知识块；历史中同名标签不能冒充检索证据。
        for m in reversed(list(messages)):
            if getattr(m, "type", "") == "human":
                text = m.content if isinstance(m.content, str) else ""
                break
        block = _CONTEXT_RE.search(text)
        if not block:
            return self.prefix + "（未提供上下文）"
        entries = _ENTRY_RE.findall(block.group(1))
        if not entries:
            return self.prefix + "（上下文为空）"
        _, _, body = entries[0]
        body = " ".join(body.split())
        return f"{self.prefix}{body[: self.max_chars]}"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self._compose(messages)))])

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        text = self._compose(messages)
        step = 8
        for i in range(0, len(text), step):
            yield ChatGenerationChunk(message=AIMessageChunk(content=text[i:i + step]))
