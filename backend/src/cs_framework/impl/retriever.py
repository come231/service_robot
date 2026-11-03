"""检索层：召回器。

采用 LangChain 的 BaseRetriever（决策 4 = B）。代价：接口返回 list[Document]，
分数无处安放，只能塞进 metadata（`_score` / `_retriever`）。此处显式记录这一约定。

**存储侧已拆出去**（vectorstore 扩展点）：召回器只认 VectorStore 契约，
不再知道背后是 Qdrant 还是 Milvus。这样换向量库不动召回策略，换召回策略不动存储。

dense + sparse → RRF 融合。三种 mode 可切换：hybrid / dense / sparse。
"""

from __future__ import annotations

from typing import Any

from ..compat.lc import BaseRetriever, Document, PrivateAttr


def _rrf(rank_lists: list[list[str]], k: int) -> dict[str, float]:
    """Reciprocal Rank Fusion。rank_lists 是各召回器按序给出的 doc_id 列表。"""
    fused: dict[str, float] = {}
    for ranks in rank_lists:
        for i, key in enumerate(ranks):
            fused[key] = fused.get(key, 0.0) + 1.0 / (k + i + 1)
    return fused


class HybridRetriever(BaseRetriever):
    top_k: int = 20
    rrf_k: int = 60
    mode: str = "hybrid"            # hybrid | dense | sparse

    _store: object = PrivateAttr(default=None)
    _embedder: object = PrivateAttr(default=None)
    _docs: list = PrivateAttr(default_factory=list)   # 稀疏侧的全量分块（内存）
    _bm25: object = PrivateAttr(default=None)
    _index_valid: bool = PrivateAttr(default=True)

    def __init__(self, *, store: Any | None = None, embedder: Any | None = None, **kw: Any):
        super().__init__(**kw)
        if store is None:
            raise TypeError(
                "HybridRetriever 需要向量库实例：store=<vectorstore 扩展点实现>。"
                "装配由 pipeline 负责（它按 config.vectorstore 选实现并把维度传进去）。"
            )
        self._store = store
        self._embedder = embedder

    @property
    def collection_name(self) -> str:
        """当前使用的集合名（诊断/测试用）。集合名由向量库自己持有。"""
        return str(getattr(self._store, "collection", ""))

    # ── 索引 ────────────────────────────────────────────────────────────
    def index(self, docs: list[Document]) -> int:
        if not docs:
            self._store.drop()
            self._docs = []
            self._bm25 = None
            self._index_valid = True
            return 0

        self._store.ensure()                       # 幂等；维度不一致时由存储层拒绝
        texts = [d.page_content for d in docs]
        vectors = self._embedder.embed_documents(texts)
        payloads = [{"page_content": texts[i], "metadata": dict(docs[i].metadata)}
                    for i in range(len(docs))]
        from rank_bm25 import BM25Okapi

        from .text import tokenize

        corpus = [tokenize(t) or [""] for t in texts]
        bm25 = BM25Okapi(corpus)
        # Prepare all remote embeddings before touching the serving snapshot.
        # Once replacement starts, failures disable reads until a successful rebuild.
        self._index_valid = False
        self._store.drop()
        self._store.ensure()
        written = self._store.upsert(list(range(len(docs))), vectors, payloads)
        self._docs = list(docs)
        self._bm25 = bm25
        self._index_valid = True
        return written

    # ── 召回 ────────────────────────────────────────────────────────────
    def _dense(self, query: str, limit: int) -> list[tuple[str, float, dict]]:
        qv = self._embedder.embed_query(query)
        return self._store.query(qv, limit)        # 集合不存在时实现方返回 []（空库即拒答）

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
        if not self._index_valid:
            raise RuntimeError("Knowledge index replacement failed; rebuild before serving queries")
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
