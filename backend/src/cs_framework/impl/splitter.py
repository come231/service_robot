"""索引层：切分器。"""

from __future__ import annotations

import re

from ..compat.lc import TextSplitter


class FixedSizeSplitter(TextSplitter):
    """固定长度 + 重叠。一期的默认实现。

    只实现 split_text()；元数据补全（doc_id / chunk_index）由 pipeline 统一负责，
    这样切分器本身保持最小契约，新实现只需关心「怎么切」。
    """

    chunk_size: int = 500
    chunk_overlap: int = 50

    def __init__(self, chunk_size: int = 500, chunk_overlap: int = 50, **kwargs):
        super().__init__(chunk_size=chunk_size, chunk_overlap=chunk_overlap, **kwargs)
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap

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

    def __init__(self, chunk_size: int = 500, chunk_overlap: int = 0, **kwargs):
        super().__init__(chunk_size=chunk_size, chunk_overlap=chunk_overlap, **kwargs)
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap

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


class SentenceSplitter(FixedSizeSplitter):
    """按中英文句末标点聚合，适合 FAQ、工单说明和短知识。"""

    def split_text(self, text: str) -> list[str]:
        sentences = [part.strip() for part in re.split(r"(?<=[。！？!?；;])\s*|\n+", text)
                     if part.strip()]
        chunks: list[str] = []
        current = ""
        for sentence in sentences:
            if len(sentence) > self.chunk_size:
                if current:
                    chunks.append(current)
                    current = ""
                chunks.extend(super().split_text(sentence))
            elif current and len(current) + len(sentence) + 1 > self.chunk_size:
                chunks.append(current)
                current = sentence
            else:
                current = f"{current}\n{sentence}".strip()
        if current:
            chunks.append(current)
        return chunks


class MarkdownHeadingSplitter(FixedSizeSplitter):
    """保留 Markdown 标题作为每个块的语义前缀。"""

    def split_text(self, text: str) -> list[str]:
        sections: list[tuple[str, str]] = []
        heading = ""
        body: list[str] = []
        for line in text.splitlines():
            if re.match(r"^#{1,6}\s+", line):
                if body:
                    sections.append((heading, "\n".join(body).strip()))
                heading, body = line.strip(), []
            else:
                body.append(line)
        if body:
            sections.append((heading, "\n".join(body).strip()))
        out: list[str] = []
        for title, content in sections:
            prefix = f"{title}\n" if title else ""
            available = max(50, self.chunk_size - len(prefix))
            helper = FixedSizeSplitter(available, min(self.chunk_overlap, available - 1))
            out.extend(prefix + chunk for chunk in helper.split_text(content) if chunk.strip())
        return out
