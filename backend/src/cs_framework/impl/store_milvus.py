"""向量库实现一：Milvus（真实服务，Docker 里跑的那台）。

用 pymilvus 的 `MilvusClient`（无 ORM 的简洁接口）。踩过/确认过的事实：

  * `create_collection(collection_name, dimension=..., metric_type="COSINE", auto_id=False)`
    默认 `enable_dynamic_field=True`，所以 `page_content` / `metadata` 这类
    额外字段可以直接塞进 dict 写入，检索时用 `output_fields` 取回 —— 不需要手写 schema。
  * **同名集合用不同维度再建会报 `code=1100 ... create duplicate collection with
    different parameters`**。这是服务端的一层保护，但报错信息不说「你换了向量模型」，
    所以 `ensure()` 自己先读 schema 比对维度，给出能照着做的中文提示。
  * `search` 返回 `SearchResult`，元素形如 `{'id':…, 'distance':…, 'entity':{…}}`；
    COSINE 下 `distance` 就是**相似度**（越大越相关），与本框架的分数约定一致。
  * `insert` 返回 `{'insert_count': n, 'ids': [...]}`；`upsert` 需要主键存在，
    故新增/覆盖都走 upsert（Milvus 的 upsert 是「存在则覆盖」）。
  * 写入后不 `flush` 也能搜到（Bounded 一致性），但 `count()` 要准就用
    `query(filter=..., output_fields=["count(*)"])` 而不是 `get_collection_stats`。
"""

from __future__ import annotations

from typing import Any

from ..errors import ProviderError

VECTOR_FIELD = "vector"
ID_FIELD = "id"


class MilvusStore:
    """Milvus 向量库。`uri` 形如 http://127.0.0.1:19530。"""

    def __init__(self, *, collection: str = "kb", dim: int = 0,
                 uri: str = "http://127.0.0.1:19530", token: str = "",
                 timeout_s: float = 10.0, metric: str = "COSINE",
                 flush_on_upsert: bool = True,
                 client: Any | None = None):
        if dim <= 0:
            raise ValueError("MilvusStore 需要明确的向量维度 dim（由向量模型决定）")
        self.collection = collection
        self.dim = int(dim)
        self.uri = uri.rstrip("/")
        self.token = token or ""
        self.timeout_s = timeout_s
        self.metric = metric
        # 写完立刻 flush：否则刚索引完可能查不到/数不到（Milvus 的可见性是 Bounded）。
        # 索引是低频批量动作，用 flush 换「写完即读得到」值得；
        # 高频逐条写入的场景可以关掉（代价：短时间内的可见性延迟）。
        self.flush_on_upsert = flush_on_upsert
        if client is not None:
            self._client = client
        else:
            from pymilvus import MilvusClient

            try:
                self._client = MilvusClient(uri=self.uri, token=self.token or None)
            except Exception as e:                    # noqa: BLE001 —— 连不上要给出可执行提示
                raise ProviderError(
                    f"连不上 Milvus：{self.uri}（{type(e).__name__}: {e}）。"
                    "先确认容器在跑（`docker ps | findstr milvus`），"
                    "或把 backend/config/models.toml 的 [vectorstore].kind 改成 memory/qdrant"
                ) from e

    # ── 契约 ────────────────────────────────────────────────────────────
    def ensure(self) -> None:
        if self._client.has_collection(self.collection):
            have = self._existing_dim()
            if have and have != self.dim:
                raise ValueError(
                    f"Milvus 集合 {self.collection} 的向量维度是 {have}，"
                    f"当前向量模型给出 {self.dim} 维。两种维度的向量混在一个集合里会静默串味，"
                    "所以这里直接拒绝。换向量模型时集合名会随「供应商+模型+维度」变化"
                    "（配置默认行为）；要复用同名集合，请先 drop 再重建索引。"
                )
            return
        self._client.create_collection(
            collection_name=self.collection,
            dimension=self.dim,
            metric_type=self.metric,
            auto_id=False,
            timeout=self.timeout_s,
        )

    def upsert(self, ids: list[int], vectors: list[list[float]],
               payloads: list[dict]) -> int:
        if not ids:
            return 0
        self.ensure()
        rows = []
        for i, vec, payload in zip(ids, vectors, payloads):
            if len(vec) != self.dim:
                raise ValueError(f"向量维度 {len(vec)} 与集合声明 {self.dim} 不一致（id={i}）")
            row = {ID_FIELD: int(i), VECTOR_FIELD: list(vec)}
            row.update(payload)                       # 动态字段：page_content / metadata
            rows.append(row)
        res = self._client.upsert(collection_name=self.collection, data=rows,
                                  timeout=self.timeout_s)
        if self.flush_on_upsert:
            self._client.flush(self.collection, timeout=self.timeout_s)
        return int((res or {}).get("upsert_count") or (res or {}).get("insert_count") or len(rows))

    def query(self, vector: list[float], limit: int) -> list[tuple[str, float, dict]]:
        if not self._client.has_collection(self.collection):
            return []                                 # 空知识库 → 上层走拒答，不抛异常
        res = self._client.search(
            collection_name=self.collection,
            data=[list(vector)],
            limit=max(1, int(limit)),
            output_fields=["page_content", "metadata"],
            timeout=self.timeout_s,
        )
        out: list[tuple[str, float, dict]] = []
        for hits in res or []:
            for h in hits or []:
                entity = dict(h.get("entity") or {})
                payload = {
                    "page_content": entity.get("page_content", ""),
                    "metadata": dict(entity.get("metadata") or {}),
                }
                out.append((str(h.get("id")), float(h.get("distance") or 0.0), payload))
        return out

    def count(self) -> int:
        if not self._client.has_collection(self.collection):
            return 0
        try:
            rows = self._client.query(collection_name=self.collection,
                                      filter=f"{ID_FIELD} >= 0",
                                      output_fields=["count(*)"], timeout=self.timeout_s)
            if rows:
                return int(list(rows[0].values())[0])
        except Exception:                             # noqa: BLE001 —— 退回 stats，别把计数问题变成 500
            pass
        return int((self._client.get_collection_stats(self.collection) or {}).get("row_count") or 0)

    def drop(self) -> None:
        if self._client.has_collection(self.collection):
            self._client.drop_collection(self.collection)

    def describe(self) -> dict:
        return {"kind": "milvus", "uri": self.uri, "collection": self.collection,
                "dim": self.dim, "metric": self.metric,
                "flush_on_upsert": self.flush_on_upsert,
                "connected": self._connected()}

    # ── 内部 ────────────────────────────────────────────────────────────
    def _existing_dim(self) -> int:
        try:
            info = self._client.describe_collection(self.collection)
        except Exception:                             # noqa: BLE001
            return 0
        for f in info.get("fields", []) or []:
            if f.get("name") == VECTOR_FIELD:
                return int((f.get("params") or {}).get("dim") or 0)
        return 0

    def _connected(self) -> bool:
        try:
            self._client.list_collections(timeout=self.timeout_s)
            return True
        except Exception:                             # noqa: BLE001
            return False

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:                             # noqa: BLE001
            pass
