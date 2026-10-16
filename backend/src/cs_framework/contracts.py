"""领域契约：LangChain 未覆盖、但客服场景必须靠它保证的部分。

《需求分析与技术选型 v3》§1.4：Document.metadata 是自由 dict、无 schema 约束，
但出处展示、拒答留痕、知识库版本治理都要靠它。所以在这里补上硬约定。
"""

from __future__ import annotations

from .compat.lc import Document

REQUIRED_DOC_METADATA = ("doc_id", "source", "chunk_index")


class DocContractError(ValueError):
    pass


def assert_doc_contract(doc: Document, *, where: str = "") -> Document:
    """校验单个 Document 的元数据契约，返回原对象以便链式调用。"""
    md = doc.metadata or {}
    missing = [k for k in REQUIRED_DOC_METADATA if md.get(k) in (None, "")]
    if missing:
        loc = f"（{where}）" if where else ""
        raise DocContractError(
            f"Document 元数据缺字段 {missing}{loc}；"
            f"要求 {list(REQUIRED_DOC_METADATA)}。"
            "出处展示与审计留痕依赖这些字段，不允许缺省。"
        )
    return doc


def assert_docs_contract(docs, *, where: str = "") -> list[Document]:
    out = [assert_doc_contract(d, where=where) for d in docs]
    return out
