"""会话层：记忆。LangChain 1.x 已不提供合适的记忆基类，故本框架自定义 Protocol。"""

from __future__ import annotations

from collections import defaultdict, deque


class InProcMemory:
    """进程内环形缓冲。**仅供开发**。

    ⚠ 高并发约束 H1：会话状态不得长期停在进程内存里。
      生产请实现一个基于数据库的 MemoryStore，本类只用于单机开发与测试。
    """

    maxlen: int = 50

    def __init__(self, maxlen: int = 50):
        self.maxlen = maxlen
        self._data: dict[str, deque] = defaultdict(lambda: deque(maxlen=self.maxlen))

    def append(self, thread_id: str, role: str, content: str) -> None:
        self._data[thread_id].append((role, content))

    def history(self, thread_id: str, limit: int = 20) -> list[tuple[str, str]]:
        return list(self._data[thread_id])[-limit:]


class NullMemory:
    """第二个实现：不记忆任何东西。用来证明记忆可替换、且不记忆时不崩。"""

    def append(self, thread_id: str, role: str, content: str) -> None:
        return None

    def history(self, thread_id: str, limit: int = 20) -> list[tuple[str, str]]:
        return []
