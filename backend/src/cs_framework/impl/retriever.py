"""检索层：召回器。

采用 LangChain 的 BaseRetriever（决策 4 = B）。代价：接口返回 list[Document]，
分数无处安放，只能塞进 metadata（`_score` / `_retriever`）。此处显式记录这一约定。

dense + sparse → RRF 融合。三种 mode 可切换：hybrid / dense / sparse。
"""

from __future__ import annotations

from ..compat.lc import BaseRetriever, Document, PrivateAttr


def _rrf(rank_lists: list[list[str]], k: int) -> dict[str, float]:
    """Reciprocal Rank Fusion。rank_lists 是各召回器按序给出的 doc_id 列表。"""
    fused: dict[str, float] = {}
    for ranks in rank_lists:
        for i, key in enumerate(ranks):
            fused[key] = fused.get(key, 0.0) + 1.0 / (k + i + 1)
    return fused


def _vector_size(collection_info) -> int:
    """从 Qdrant 的 collection info 里取向量维度。

    `config.params.vectors` 可能是单个 VectorParams，也可能是「命名向量」的 dict，
    两种都要能取到；取不到就返回 0（调用方按「未知」处理，不误判）。
    """
    try:
        vectors = collection_info.config.params.vectors
    except AttributeError:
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


class HybridRetriever(BaseRetriever):
    collection: str = "kb"
    # 换向量模型时用它换集合名（由 config.collection_namespace 生成），
    # 避免把另一种维度的向量写进同一个集合。空 = 沿用 collection 原名（一期行为）。
    namespace: str = ""
    top_k: int = 20
    rrf_k: int = 60
    mode: str = "hybrid"            # hybrid | dense | sparse

    _client: object = PrivateAttr(default=None)
    _embedder: object = PrivateAttr(default=None)
    _docs: list = PrivateAttr(default_factory=list)   # 稀疏侧的全量分块（内存）
    _bm25: object = PrivateAttr(default=None)

    def __init__(self, *, client=None, embedder=None, **kw):
        super().__init__(**kw)
        self._client = client
        self._embedder = embedder

    @property
    def collection_name(self) -> str:
        return f"{self.collection}__{self.namespace}" if self.namespace else self.collection

    # ── 索引 ────────────────────────────────────────────────────────────
    def index(self, docs: list[Document]) -> int:
        from qdrant_client import models

        self._docs = list(docs)
        if not docs:
            self._bm25 = None
            return 0

        dim = int(getattr(self._embedder, "dim", 256))
        existing = {c.name for c in self._client.get_collections().collections}
        name = self.collection_name
        if name not in existing:
            self._client.create_collection(
                collection_name=name,
                vectors_config=models.VectorParams(size=dim, distance=models.Distance.COSINE),
            )
        else:
            have = _vector_size(self._client.get_collection(name))
            if have and have != dim:
                raise ValueError(
                    f"集合 {name} 的向量维度是 {have}，当前向量模型给出 {dim} 维。"
                    "把两种维度的向量混在同一个集合里会静默串味，所以这里直接拒绝。"
                    "换向量模型时请让 namespace 随模型变化（配置默认行为），"
                    "或手动删掉该集合后重新索引。"
                )

        texts = [d.page_content for d in docs]
        vectors = self._embedder.embed_documents(texts)
        points = [
            models.PointStruct(
                id=i,
                vector=vectors[i],
                payload={"page_content": texts[i], "metadata": dict(docs[i].metadata)},
            )
            for i in range(len(docs))
        ]
        self._client.upsert(collection_name=name, points=points, wait=True)

        from rank_bm25 import BM25Okapi

        from .text import tokenize

        corpus = [tokenize(t) or [""] for t in texts]
        self._bm25 = BM25Okapi(corpus)
        return len(points)

    # ── 召回 ────────────────────────────────────────────────────────────
    def _has_collection(self) -> bool:
        return self.collection_name in {c.name for c in self._client.get_collections().collections}

    def _dense(self, query: str, limit: int) -> list[tuple[str, float, dict]]:
        if not self._has_collection():
            return []                        # 空知识库：召回为空 → 上层走拒答，不抛异常
        qv = self._embedder.embed_query(query)
        res = self._client.query_points(self.collection_name, query=qv, limit=limit,
                                        with_payload=True).points
        out = []
        for p in res:
            payload = p.payload or {}
            out.append((str(p.id), float(p.score), payload))
        return out

    def _sparse(self, query: str, limit: int) -> list[tuple[str, float, dict]]:
        if self._bm25 is None or not self._docs:
            return []
        from .text import tokenize

        scores = self._bm25.get_scores(tokenize(query) or [""])
        order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:limit]
        out = []
        for i in order:
            if scores[i] <= 0:
                continue
            d = self._docs[i]
            out.append((str(i), float(scores[i]),
                        {"page_content": d.page_content, "metadata": dict(d.metadata)}))
        return out

    def _get_relevant_documents(self, query: str, *, run_manager=None) -> list[Document]:
        if not self._docs and not self._has_collection():
            return []                        # 从未索引过：直接空结果
        limit = max(1, self.top_k)
        if self.mode == "dense":
            ranked, fused = self._dense(query, limit), {}
        elif self.mode == "sparse":
            ranked, fused = self._sparse(query, limit), {}
        else:
            dense = self._dense(query, limit)
            sparse = self._sparse(query, limit)
            fused = _rrf([[k for k, _, _ in dense], [k for k, _, _ in sparse]], self.rrf_k)
            pool = {k: (s, p) for k, s, p in sparse}
            pool.update({k: (s, p) for k, s, p in dense})
            ranked = [(k, fused[k], pool[k][1]) for k in
                      sorted(fused, key=lambda x: fused[x], reverse=True)]

        by_id = {str(i): d for i, d in enumerate(self._docs)}
        out: list[Document] = []
        for rank, (key, score, payload) in enumerate(ranked):
            src = by_id.get(key)
            if src is not None:
                md = dict(src.metadata)
                md["_score"] = float(score)
                md["_retriever"] = self.mode
                out.append(Document(page_content=src.page_content, metadata=md))
                continue
            md = dict(payload.get("metadata") or {})
            md["_score"] = float(score)
            md["_retriever"] = self.mode
            out.append(Document(page_content=payload.get("page_content", ""), metadata=md))
        return out


class DenseOnlyRetriever(HybridRetriever):
    """第二个实现：只走向量召回，不做融合。用来证明召回器可替换。"""

    mode: str = "dense"
