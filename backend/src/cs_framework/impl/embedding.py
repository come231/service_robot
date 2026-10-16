"""索引层：向量化。

注意：一期的 HashEmbeddings **无语义能力**，只按词/字重叠产出向量，
目的是让整条链路（索引 → 召回 → 重排 → 拒答）先跑通。
真实模型（bge-m3）作为第二个实现接进来后，按 §2.3 的验收口径替换即可。
"""

from __future__ import annotations

import hashlib
import math

from .text import tokenize
from ..compat.lc import Embeddings


class HashEmbeddings(Embeddings):
    """基于特征哈希的词袋向量，L2 归一化。deterministic，无外部依赖。"""

    dim: int = 256

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        for tok in tokenize(text):
            h = int.from_bytes(hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest(), "big")
            idx = h % self.dim
            sign = 1.0 if (h >> 63) & 1 == 0 else -1.0
            v[idx] += sign
        norm = math.sqrt(sum(x * x for x in v))
        if norm == 0.0:
            return v
        return [x / norm for x in v]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)
