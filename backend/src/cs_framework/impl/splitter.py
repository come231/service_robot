"""索引层：切分器。"""

from __future__ import annotations

from ..compat.lc import TextSplitter


class FixedSizeSplitter(TextSplitter):
    """固定长度 + 重叠。一期的默认实现。

    只实现 split_text()；元数据补全（doc_id / chunk_index）由 pipeline 统一负责，
    这样切分器本身保持最小契约，新实现只需关心「怎么切」。
    """

    chunk_size: int = 500
    chunk_overlap: int = 50

    def split_text(self, text: str) -> list[str]:
        if self.chunk_size <= 0:
            raise ValueError("chunk_size 必须为正")
        overlap = max(0, min(self.chunk_overlap, self.chunk_size - 1))
        step = self.chunk_size - overlap
        out: list[str] = []
        for i in range(0, len(text), step):
            piece = text[i:i + self.chunk_size]
            if piece.strip():
                out.append(piece)
            if i + self.chunk_size >= len(text):
                break
        return out


class ParagraphSplitter(TextSplitter):
    """第二个实现：先按空行分段，再对超长段落做固定切分。"""

    chunk_size: int = 500
    chunk_overlap: int = 0

    def split_text(self, text: str) -> list[str]:
        out: list[str] = []
        for para in text.split("\n\n"):
            para = para.strip()
            if not para:
                continue
            if len(para) <= self.chunk_size:
                out.append(para)
            else:
                for i in range(0, len(para), self.chunk_size):
                    out.append(para[i:i + self.chunk_size])
        return out
