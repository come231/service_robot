"""向量库实现二：Qdrant（进程内内存 / 服务端）。

一期的原始存储就是它（`QdrantClient(":memory:")`），维度守卫与集合命名空间原先写在
召回器里，现在归位到这里 —— 存储的规矩应该由存储自己守。

保留 `client=` 注入，是为了测试能塞 `QdrantClient(":memory:")`，也方便把
已经在用的 client 直接交进来（不重复建连接）。
"""

from __future__ import annotations

from typing import Any


class QdrantStore:
    """Qdrant 向量库。不传 client 时按参数自建（默认进程内内存）。"""

    def __init__(self, *, collection: str = "kb", dim: int = 256,
                 client: Any | None = None, url: str = "", api_key: str = "",
                 path: str = "", metric: str = "COSINE"):
        self.collection = collection
        self.dim = int(dim)
        self.metric = metric
        self.url = url
        self.mode = "injected" if client is not None else ("server" if url else "memory")
        if client is not None:
            self._client = client
        else:
            from qdrant_client import QdrantClient

            if url:
                self._client = QdrantClient(url=url, api_key=api_key or None)
            else:
                self._client = QdrantClient(path=path) if path else QdrantClient(":memory:")

    # ── 契约 ────────────────────────────────────────────────────────────
    def ensure(self) -> None:
        from qdrant_client import models

        if self.collection in self._names():
            have = self._existing_dim()
            if have and have != self.dim:
                raise ValueError(
                    f"Qdrant 集合 {self.collection} 的向量维度是 {have}，"
                    f"当前向量模型给出 {self.dim} 维。把两种维度的向量混在同一个集合里"
                    "会静默串味，所以这里直接拒绝。换向量模型时集合名会随"
                    "「供应商+模型+维度」变化（配置默认行为），或先删集合再重建索引。"
                )
            return
        distance = (models.Distance.COSINE if self.metric.upper() == "COSINE"
                    else models.Distance.EUCLID)
        self._client.create_collection(
            collection_name=self.collection,
            vectors_config=models.VectorParams(size=self.dim, distance=distance),
        )

    def upsert(self, ids: list[int], vectors: list[list[float]],
               payloads: list[dict]) -> int:
        if not ids:
            return 0
        from qdrant_client import models

        self.ensure()
        # 先自己校验维度：服务端也会拒（"Vector dimension error: expected dim: 4, got 7"），
        # 但那是英文的实现细节，而且要走一次网络。三种向量库对同一件事应该给同一句话。
        for i, v in zip(ids, vectors):
            if len(v) != self.dim:
                raise ValueError(f"向量维度 {len(v)} 与集合声明 {self.dim} 不一致（id={i}）")
        points = [models.PointStruct(id=int(i), vector=list(v), payload=dict(p))
                  for i, v, p in zip(ids, vectors, payloads)]
        self._client.upsert(collection_name=self.collection, points=points, wait=True)
        return len(points)

    def query(self, vector: list[float], limit: int) -> list[tuple[str, float, dict]]:
        if self.collection not in self._names():
            return []                                 # 空知识库：返回空 → 上层走拒答，不抛异常
        res = self._client.query_points(self.collection, query=list(vector),
                                        limit=max(1, int(limit)), with_payload=True).points
        return [(str(p.id), float(p.score), dict(p.payload or {})) for p in res]

    def count(self) -> int:
        if self.collection not in self._names():
            return 0
        try:
            return int(self._client.count(self.collection, exact=True).count)
        except Exception:                             # noqa: BLE001
            return 0

    def drop(self) -> None:
        if self.collection in self._names():
            self._client.delete_collection(self.collection)

    def describe(self) -> dict:
        return {"kind": "qdrant", "mode": self.mode, "url": self.url or None,
                "collection": self.collection, "dim": self.dim, "metric": self.metric,
                "count": self.count() if self.mode != "server" or self.url else None}

    # ── 内部 ────────────────────────────────────────────────────────────
    def _names(self) -> set[str]:
        return {c.name for c in self._client.get_collections().collections}

    def _existing_dim(self) -> int:
        """取已有集合的向量维度。命名向量（dict）也要能取到；取不到按 0（未知）处理。"""
        try:
            vectors = self._client.get_collection(self.collection).config.params.vectors
        except Exception:                             # noqa: BLE001
            return 0
        size = getattr(vectors, "size", None)
        if isinstance(size, int):
            return size
        if isinstance(vectors, dict):
            for v in vectors.values():
                s = getattr(v, "size", None)
                if isinstance(s, int):
                    return s
        return 0
