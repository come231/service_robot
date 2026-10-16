"""向量库实现三：进程内内存（纯 Python，零依赖）。

两个用途：

  1. **离线可测**：契约测试要遍历所有向量库实现，而 Milvus/Qdrant 服务端
     在 CI 与别人机器上不一定有。内存实现让「同一个契约」这件事离线也能验。
  2. **临时演示**：容器没起来时把 kind 改成 memory，业务链路仍然能跑
     （代价是数据不持久 —— 这一点会在 /api/config 里如实写明）。

性能上它就是暴力扫描，**只适合玩具夹具**；真实语料请用 Milvus/Qdrant。
"""

from __future__ import annotations

import math


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class MemoryStore:
    """进程内向量库：id → (向量, payload)。重启即丢，仅开发/测试用。"""

    kind = "memory"

    def __init__(self, *, collection: str = "kb", dim: int = 0):
        if dim <= 0:
            raise ValueError("MemoryStore 需要明确的向量维度 dim（由向量模型决定）")
        self.collection = collection
        self.dim = int(dim)
        self._rows: dict[int, tuple[list[float], dict]] = {}

    # ── 契约 ────────────────────────────────────────────────────────────
    def ensure(self) -> None:
        return None                                   # 内存里没有「建集合」这回事

    def upsert(self, ids: list[int], vectors: list[list[float]],
               payloads: list[dict]) -> int:
        for i, v, p in zip(ids, vectors, payloads):
            if len(v) != self.dim:
                raise ValueError(f"向量维度 {len(v)} 与集合声明 {self.dim} 不一致（id={i}）")
            self._rows[int(i)] = (list(v), dict(p))
        return len(ids)

    def query(self, vector: list[float], limit: int) -> list[tuple[str, float, dict]]:
        scored = [(str(i), _cosine(vector, v), p) for i, (v, p) in self._rows.items()]
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:max(1, int(limit))]

    def count(self) -> int:
        return len(self._rows)

    def drop(self) -> None:
        self._rows.clear()

    def describe(self) -> dict:
        return {"kind": "memory", "collection": self.collection, "dim": self.dim,
                "count": len(self._rows), "durable": False}
