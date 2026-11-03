import json

from cs_framework.impl.knowledge import LocalDirLoader
from cs_framework.impl.splitter import MarkdownHeadingSplitter, SentenceSplitter
from cs_framework.pipeline import PipelineConfig, RagPipeline
from cs_framework.profiles import build_registry


def test_local_loader_supports_structured_and_web_formats(tmp_path):
    (tmp_path / "records.csv").write_text("id,name\n1,张三\n2,李四\n", encoding="utf-8")
    (tmp_path / "faq.json").write_text(json.dumps([{"q": "退款", "a": "七天内"}], ensure_ascii=False), encoding="utf-8")
    (tmp_path / "page.html").write_text("<h1>帮助</h1><script>bad()</script><p>营业时间</p>", encoding="utf-8")
    docs = list(LocalDirLoader(str(tmp_path)).load())
    assert len(docs) == 4
    assert {d.metadata["format"] for d in docs} == {"csv", "json", "html"}
    assert all("bad()" not in d.page_content for d in docs)


def test_semantic_splitters_keep_sentences_and_markdown_headings():
    sentence = SentenceSplitter(chunk_size=50, chunk_overlap=0)
    assert sentence.split_text("第一句话。第二句话！第三句话？")
    markdown = MarkdownHeadingSplitter(chunk_size=80, chunk_overlap=10)
    chunks = markdown.split_text("# 退款规则\n未发货可以退款。\n\n## 时效\n七天内处理。")
    assert any(chunk.startswith("# 退款规则") for chunk in chunks)
    assert any(chunk.startswith("## 时效") for chunk in chunks)


def test_structured_records_get_unique_document_ids(tmp_path):
    (tmp_path / "records.csv").write_text("id,name\n1,张三\n2,李四\n", encoding="utf-8")
    pipeline = RagPipeline(build_registry(), PipelineConfig(vectorstore="memory"))
    pipeline.index([str(tmp_path)])
    ids = [doc.metadata["doc_id"] for doc in pipeline.retriever._docs]
    assert len(ids) == len(set(ids)) == 2
