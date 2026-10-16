"""检索层：重排器。"""

from __future__ import annotations

from ..compat.lc import BaseDocumentCompressor, Document


class IdentityCompressor(BaseDocumentCompressor):
    """不重排，只截断到 top_n。一期的默认实现。

    接 bge-reranker-v2-m3 时新增一个实现，本类保持不动。
    """

    top_n: int = 5

    def compress_documents(self, documents, query: str, callbacks=None) -> list[Document]:
        return list(documents)[: self.top_n]


class DedupCompressor(BaseDocumentCompressor):
    """第二个实现：按 (source, 文本前缀) 去重后再截断。"""

    top_n: int = 5
    prefix_len: int = 64

    def compress_documents(self, documents, query: str, callbacks=None) -> list[Document]:
        seen: set[tuple[str, str]] = set()
        out: list[Document] = []
        for d in documents:
            key = (str(d.metadata.get("source", "")), d.page_content[: self.prefix_len])
            if key in seen:
                continue
            seen.add(key)
            out.append(d)
            if len(out) >= self.top_n:
                break
        return out
