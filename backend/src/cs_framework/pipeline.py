"""RAG 链路装配：把各扩展点拼成一条管线，并在其中实现拒答。

拒答判定放在管线而不是实现里，理由：拒答是框架的一等能力（判例要求），
不应依赖某个召回器/重排器的具体行为。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .compat.lc import Document
from .contracts import assert_doc_contract
from .interfaces.types import Answer, Refusal, Retrieved, SkillSpec


@dataclass
class PipelineConfig:
    """装配配置。每个字段都是扩展点下某个实现的名字 —— 改这里就换实现。"""

    knowledge_connector: str = "local_dir"
    splitter: str = "fixed_size"
    embedder: str = "hash"
    retriever: str = "hybrid"
    vectorstore: str = "qdrant"
    reranker: str = "identity"
    llm: str = "template"
    memory: str = "sqlite"
    min_score: float | None = None   # 拒答分数阈值，None=不做分数判定


@dataclass
class IndexReport:
    documents: int = 0
    chunks: int = 0
    sources: list[str] = field(default_factory=list)


class RagPipeline:
    def __init__(self, registry, config: PipelineConfig, *,
                 client=None, connector_kwargs: dict | None = None,
                 splitter_kwargs: dict | None = None,
                 embedder_kwargs: dict | None = None,
                 store=None, store_kwargs: dict | None = None,
                 retriever_kwargs: dict | None = None,
                 reranker_kwargs: dict | None = None,
                 llm_kwargs: dict | None = None,
                 memory_kwargs: dict | None = None,
                 namespace: str | None = None,
                 prompt_loader=None):
        self.registry = registry
        self.config = config
        self.client = client
        self.connector_kwargs = connector_kwargs or {}
        self.splitter_kwargs = splitter_kwargs or {}
        self.embedder_kwargs = embedder_kwargs or {}
        self.store_kwargs = dict(store_kwargs or {})
        self.retriever_kwargs = retriever_kwargs or {}
        self.reranker_kwargs = reranker_kwargs or {}
        self.llm_kwargs = llm_kwargs or {}
        self.memory_kwargs = memory_kwargs or {}
        self.namespace = namespace or ""

        self.splitter = registry.create("splitter", config.splitter, **self.splitter_kwargs)
        self.embedder = registry.create("embedder", config.embedder, **self.embedder_kwargs)

        # 集合名 = 配置里的前缀 + 命名空间（供应商-模型-维度）。
        # 换向量模型 → 换集合：绝不复用另一种维度的旧向量（见 config.collection_namespace）
        prefix = str(self.store_kwargs.get("collection") or "kb")
        if self.namespace:
            self.store_kwargs["collection"] = f"{prefix}__{self.namespace}"

        if store is None:
            sk = dict(self.store_kwargs)
            # 现成 client 只对「接受 client 的向量库实现」有意义（Qdrant）。
            # 把它硬塞给 Milvus 会得到 `QdrantClient has no attribute has_collection`
            # 这种离原因很远的报错。
            if client is not None and config.vectorstore == "qdrant":
                sk.setdefault("client", client)
            dim = int(getattr(self.embedder, "dim", 0) or 0)
            if dim:
                sk.setdefault("dim", dim)
            store = registry.create("vectorstore", config.vectorstore, **sk)
        self.store = store
        self.retriever = registry.create("retriever", config.retriever,
                                         store=self.store, embedder=self.embedder,
                                         **self.retriever_kwargs)
        self.reranker = registry.create("reranker", config.reranker, **self.reranker_kwargs)
        self.llm = registry.create("llm", config.llm, **self.llm_kwargs)
        self.memory = registry.create("memory", config.memory, **self.memory_kwargs)
        self.min_score = config.min_score
        self._prompt_loader = prompt_loader

    # ── 自描述（含存储后端）──────────────────────────────────────────────
    def describe(self) -> dict:
        return {
            "embedder": self.config.embedder,
            "retriever": self.config.retriever,
            "vectorstore": self.config.vectorstore,
            "llm": self.config.llm,
            "memory": self.config.memory,
            "store": self.store.describe() if hasattr(self.store, "describe") else {},
        }

    # ── 索引 ────────────────────────────────────────────────────────────
    def index(self, paths: list[str] | None = None, *, recreate: bool = False) -> IndexReport:
        """重建索引。

        `recreate=True` 会先删掉集合再写：分块数变少时若不删，旧点会留在库里成为
        「幽灵文档」（检索得到、原文已不在），这类错不报错只答错。
        """
        if recreate and hasattr(self.store, "drop"):
            self.store.drop()

        ck = dict(self.connector_kwargs)
        if paths:
            ck["path"] = paths[0] if len(paths) == 1 else ck.get("path", ".")
        if len(paths or []) > 1:
            docs: list[Document] = []
            for p in paths:
                loader = self.registry.create("knowledge_connector",
                                              self.config.knowledge_connector, path=p)
                docs.extend(loader.load())
        else:
            loader = self.registry.create("knowledge_connector",
                                          self.config.knowledge_connector, **ck)
            docs = list(loader.load())

        chunks: list[Document] = []
        for d in docs:
            for i, piece in enumerate(self.splitter.split_text(d.page_content)):
                md = dict(d.metadata)
                md["chunk_index"] = i
                md.setdefault("source", md.get("source", ""))
                md["doc_id"] = f"{md['source']}#{i}"
                md.setdefault("version", "v1")
                chunks.append(assert_doc_contract(Document(page_content=piece, metadata=md),
                                                  where="pipeline.index"))

        self.retriever.index(chunks)
        return IndexReport(documents=len(docs), chunks=len(chunks),
                           sources=sorted({d.metadata.get("source", "") for d in docs}))

    # ── 召回 ────────────────────────────────────────────────────────────
    def retrieve(self, query: str) -> list[Retrieved]:
        raw = self.retriever.invoke(query)
        ranked = [Retrieved(document=d,
                            score=float(d.metadata.pop("_score", 0.0)),
                            retriever=str(d.metadata.pop("_retriever", "unknown")),
                            rank=i)
                  for i, d in enumerate(raw)]
        compact = Document
        docs = [r.document.page_content for r in ranked]
        if not docs:
            return []
        compressed = self.reranker.compress_documents([r.document for r in ranked], query)
        kept = {(d.page_content, str(d.metadata.get("doc_id"))) for d in compressed}
        return [r for r in ranked
                if (r.document.page_content, str(r.document.metadata.get("doc_id"))) in kept]

    # ── 组装 prompt ─────────────────────────────────────────────────────
    def build_prompt(self, query: str, hits: list[Retrieved],
                     skill: SkillSpec | None = None) -> str:
        # 构建 context 块（loader 和硬编码 fallback 共用）
        ctx_lines = []
        for i, h in enumerate(hits, 1):
            ctx_lines.append(f"[{i}] source={h.document.metadata.get('source')} "
                           f"doc_id={h.doc_id}")
            ctx_lines.append(h.document.page_content)
        context = "\n".join(ctx_lines)

        # 优先使用 PromptLoader（如果可用且加载成功）
        if self._prompt_loader is not None:
            try:
                if skill and skill.prompt_fragment:
                    system = self._prompt_loader.format_system_with_skill(
                        skill_name=skill.name, skill_prompt=skill.prompt_fragment)
                else:
                    system = self._prompt_loader.format_system()
                user = self._prompt_loader.format_user(context=context, question=query)
                return system + "\n\n" + user
            except Exception:
                pass  # loader 失败时静默降级到硬编码

        # ── 硬编码 fallback（loader 不可用或加载失败时） ──────────────────
        lines = ["你是一个客服助手。只依据 <context> 内的资料作答。"]
        if skill and skill.prompt_fragment:
            lines.append(f"[技能：{skill.name}] {skill.prompt_fragment}")
        ctx = ["<context>"]
        ctx.extend(ctx_lines)
        ctx.append("</context>")
        return "\n".join(lines) + "\n" + "\n".join(ctx) + f"\n<question>{query}</question>"

    # ── 拒答判定 ────────────────────────────────────────────────────────
    def judge(self, hits: list[Retrieved]) -> Refusal | None:
        """拒答优先于生成。返回 None 表示可以作答。

        ⚠ 这里**故意不做**「固定分数阈值」判定：dense（0~1）、BM25（无上界）、
          RRF（~1/61）三种分数尺度不可比，写死一个阈值必然在某次换召回器后失效。
          调研 :453 也没有给出任何目标值。要做阈值请按召回器配置**分别标定**，
          并通过 min_score 传入。
        """
        if not hits:
            return Refusal(reason="no_hit", detail="检索结果为空", top_score=None)
        if self.min_score is not None and hits[0].score < self.min_score:
            return Refusal(reason="low_score",
                           detail=f"最高分 {hits[0].score:.4f} < {self.min_score}",
                           top_score=hits[0].score)
        return None

    def answer(self, query: str, *, skill: SkillSpec | None = None) -> Answer | Refusal:
        hits = self.retrieve(query)
        refused = self.judge(hits)
        if refused is not None:
            return refused
        prompt = self.build_prompt(query, hits, skill)
        return Answer(text="", citations=tuple(hits), prompt=prompt)
