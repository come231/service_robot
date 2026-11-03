"""RAG 链路的真实行为：空索引拒答、命中作答、刁难实现不崩。"""

from __future__ import annotations

import pytest
from qdrant_client import QdrantClient

from cs_framework.interfaces.types import Answer, Refusal
from cs_framework.pipeline import PipelineConfig, RagPipeline
from cs_framework.retrieval import RetrievalPolicy
from tests.conftest import FIXTURE


def test_empty_index_refuses(registry, client):
    p = RagPipeline(registry, PipelineConfig(), client=client)
    assert p.retrieve("营业时间") == []
    out = p.answer("营业时间")
    assert isinstance(out, Refusal) and out.reason == "no_hit"


def test_index_reports_and_metadata_contract(indexed):
    from cs_framework.contracts import assert_doc_contract

    docs = list(indexed.retriever._docs)
    assert docs, "索引后应有分块"
    for d in docs:
        assert_doc_contract(d)                       # 元数据契约必须被满足
        assert d.metadata["chunk_index"] >= 0
        assert d.metadata["doc_id"] == f"{d.metadata['source']}#{d.metadata['chunk_index']}"


def test_query_hits_and_answers(indexed):
    hits = indexed.retrieve("营业时间")
    assert hits, "玩具夹具里含「营业时间」，必须能召回"
    assert hits[0].document.metadata["source"] == "faq.md"
    out = indexed.answer("营业时间")
    assert isinstance(out, Answer)
    assert out.citations and "<context>" in out.prompt


def test_shipped_prompt_contains_citation_markers(indexed):
    out = indexed.answer("退款")
    assert isinstance(out, Answer)
    assert "[1]" in out.prompt and "doc_id=" in out.prompt


# ── 刁难实现：框架不得依赖任何实现的具体行为 ─────────────────────────────
def test_reranker_that_empties_results_leads_to_refusal(tricky_registry, client):
    cfg = PipelineConfig(reranker="empty_all")
    p = RagPipeline(tricky_registry, cfg, client=client)
    p.index([str(FIXTURE)])
    assert p.retrieve("营业时间") == []
    out = p.answer("营业时间")
    assert isinstance(out, Refusal) and out.reason == "no_hit"


def test_whole_doc_splitter_is_accepted(tricky_registry, client):
    cfg = PipelineConfig(splitter="whole_doc")
    p = RagPipeline(tricky_registry, cfg, client=client)
    report = p.index([str(FIXTURE)])
    assert report.documents == 1 and report.chunks == 1


def test_constant_embedder_does_not_crash(tricky_registry, client):
    cfg = PipelineConfig(embedder="constant")
    p = RagPipeline(tricky_registry, cfg, client=client)
    p.index([str(FIXTURE)])
    out = p.answer("营业时间")
    assert isinstance(out, (Answer, Refusal))       # 退化但不崩


@pytest.mark.parametrize("splitter", ["fixed_size", "paragraph"])
def test_swapping_splitter_keeps_the_rest_of_the_pipeline_untouched(registry, client, splitter):
    cfg = PipelineConfig(splitter=splitter)
    p = RagPipeline(registry, cfg, client=client)
    report = p.index([str(FIXTURE)])
    assert report.chunks >= 1
    out = p.answer("营业时间")
    assert isinstance(out, Answer), "换切分器不应让链路失效"


def test_swapping_retriever_and_reranker_keeps_answer_path(registry, client):
    cfg = PipelineConfig(retriever="dense_only", reranker="dedup")
    p = RagPipeline(registry, cfg, client=client)
    p.index([str(FIXTURE)])
    out = p.answer("营业时间")
    assert isinstance(out, Answer)


def test_low_score_threshold_can_be_configured(registry, client):
    """分数阈值必须显式传入 —— 三种召回器的分数尺度不可比，不能有默认值。"""
    p = RagPipeline(registry, PipelineConfig(retriever="dense_only"), client=client)
    p.index([str(FIXTURE)])
    p.min_score = 1e9
    out = p.answer("营业时间")
    assert isinstance(out, Refusal) and out.reason == "low_score"


def test_retrieval_policy_rewrites_filters_and_limits_results(registry, client):
    seen = []
    policy = RetrievalPolicy(
        query_rewriter=lambda query, history: seen.append((query, history)) or "营业时间",
        hit_filter=lambda hit: hit.document.metadata.get("source") == "faq.md",
        postprocessor=lambda query, hits: reversed(hits),
        max_results=1,
    )
    p = RagPipeline(registry, PipelineConfig(), client=client, retrieval_policy=policy)
    p.index([str(FIXTURE)])
    history = [["user", "上一个问题"]]
    hits = p.retrieve("它什么时候开门", history=history)
    assert seen == [("它什么时候开门", history)]
    assert len(hits) == 1 and hits[0].rank == 0
    assert hits[0].document.metadata["source"] == "faq.md"


def test_retrieval_policy_rejects_empty_rewrite(registry, client):
    policy = RetrievalPolicy(query_rewriter=lambda query, history: "  ")
    p = RagPipeline(registry, PipelineConfig(), client=client, retrieval_policy=policy)
    with pytest.raises(ValueError, match="empty query"):
        p.retrieve("问题")


def test_runtime_reconfiguration_rebuilds_with_selected_splitter(registry, client):
    p = RagPipeline(registry, PipelineConfig(), client=client)
    report = p.reconfigure_and_index([str(FIXTURE)], splitter="sentence",
        chunk_size=120, chunk_overlap=10, retriever="hybrid",
        retriever_mode="hybrid", top_k=8, reranker="dedup", rerank_k=3,
        min_score=None)
    assert report.chunks >= 1
    assert p.runtime_settings() == {
        "splitter": "sentence", "chunk_size": 120, "chunk_overlap": 10,
        "retriever": "hybrid", "retriever_mode": "hybrid", "top_k": 8,
        "reranker": "dedup", "rerank_k": 3, "min_score": None,
    }
    assert p.retrieve("营业时间")
