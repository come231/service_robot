"""Public retrieval/compression ordering and evidence preservation contracts."""
from cs_framework.compat.lc import Document
from cs_framework.interfaces.types import Refusal
from cs_framework.pipeline import PipelineConfig, RagPipeline


class Candidates:
    def __init__(self):
        self.docs = [Document(page_content=f"text-{i}", metadata={
            "doc_id": f"faq#{i}", "source": "faq.md", "chunk_index": i,
            "_score": score, "_retriever": "dense", "nested": {"kept": True}
        }) for i, score in enumerate((0.9, 0.5, 0.2))]

    def invoke(self, query):
        return self.docs


class Compressor:
    def __init__(self, transform):
        self.transform = transform

    def compress_documents(self, docs, query):
        return self.transform(docs)


def make_pipeline(registry, transform):
    pipeline = RagPipeline(registry, PipelineConfig(vectorstore="memory", memory="null"))
    candidates = Candidates()
    pipeline.retriever = candidates
    pipeline.reranker = Compressor(transform)
    return pipeline, candidates


def test_compressor_order_reaches_prompt_and_citations(registry):
    pipeline, _ = make_pipeline(registry, lambda docs: list(reversed(docs)))
    answer = pipeline.answer("question")
    assert [h.doc_id for h in answer.citations] == ["faq#2", "faq#1", "faq#0"]
    assert answer.prompt.index("faq#2") < answer.prompt.index("faq#0")
    assert [h.rank for h in answer.citations] == [0, 1, 2]


def test_truncation_and_duplicate_output_keep_first_compressed_occurrence(registry):
    pipeline, _ = make_pipeline(registry, lambda docs: [docs[2], docs[2], docs[0]])
    hits = pipeline.retrieve("question")
    assert [hit.doc_id for hit in hits] == ["faq#2", "faq#0"]
    assert [hit.rank for hit in hits] == [0, 1]


def test_unknown_or_changed_evidence_is_not_admitted(registry):
    def transform(docs):
        unknown = Document(page_content="new", metadata={"doc_id": "unknown"})
        altered = Document(page_content="changed", metadata={"doc_id": "faq#0"})
        return [unknown, altered, docs[1]]
    pipeline, _ = make_pipeline(registry, transform)
    assert [hit.doc_id for hit in pipeline.retrieve("question")] == ["faq#1"]


def test_empty_compression_returns_existing_no_hit_refusal(registry):
    pipeline, _ = make_pipeline(registry, lambda docs: [])
    result = pipeline.answer("question")
    assert isinstance(result, Refusal)
    assert result.reason == "no_hit"


def test_compressor_cannot_rewrite_original_metadata_or_score(registry):
    def transform(docs):
        docs[2].metadata.update(source="forged", _score=999, _retriever="forged")
        docs[2].metadata["nested"]["kept"] = False
        return [docs[2], docs[0]]
    pipeline, candidates = make_pipeline(registry, transform)
    hits = pipeline.retrieve("question")
    assert [(h.score, h.retriever) for h in hits] == [(0.2, "dense"), (0.9, "dense")]
    assert hits[0].document.metadata == {
        "doc_id": "faq#2", "source": "faq.md", "chunk_index": 2, "nested": {"kept": True}}
    assert candidates.docs[2].metadata["_score"] == 0.2
    assert candidates.docs[2].metadata["nested"]["kept"] is True


def test_repeated_retrieval_does_not_consume_scores_from_source_documents(registry):
    pipeline, _ = make_pipeline(registry, lambda docs: list(reversed(docs)))
    assert [h.score for h in pipeline.retrieve("first")] == [0.2, 0.5, 0.9]
    assert [h.score for h in pipeline.retrieve("again")] == [0.2, 0.5, 0.9]


def test_threshold_uses_highest_original_recall_score_after_reordering(registry):
    pipeline, _ = make_pipeline(registry, lambda docs: list(reversed(docs)))
    pipeline.min_score = 0.8
    assert pipeline.judge(pipeline.retrieve("question")) is None
    pipeline.min_score = 0.95
    refusal = pipeline.judge(pipeline.retrieve("question"))
    assert refusal.reason == "low_score"
    assert refusal.top_score == 0.9


def test_default_dedup_compressor_keeps_one_source_prefix(registry):
    from cs_framework.impl.rerank import DedupCompressor
    pipeline, candidates = make_pipeline(registry, lambda docs: docs)
    candidates.docs[1].page_content = candidates.docs[0].page_content
    pipeline.reranker = DedupCompressor()
    assert [h.doc_id for h in pipeline.retrieve("question")] == ["faq#0", "faq#2"]
