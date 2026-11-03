"""数据接入层：知识库连接器。"""

from __future__ import annotations

import csv
import html
import json
import re
from pathlib import Path
from typing import Iterator

from ..compat.lc import BaseLoader, Document

_SUPPORTED_SUFFIXES = {
    ".md", ".txt", ".markdown", ".csv", ".json", ".jsonl", ".html", ".htm",
    ".pdf", ".docx",
}


def _flatten_json(value, prefix="") -> list[str]:
    if isinstance(value, dict):
        lines = []
        for key, item in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            lines.extend(_flatten_json(item, path))
        return lines
    if isinstance(value, list):
        lines = []
        for index, item in enumerate(value):
            lines.extend(_flatten_json(item, f"{prefix}[{index}]"))
        return lines
    return [f"{prefix}: {value}"]


def _load_file(path: Path) -> list[Document]:
    suffix = path.suffix.lower()
    source = path.name
    if suffix in {".md", ".txt", ".markdown"}:
        return [Document(page_content=path.read_text(encoding="utf-8", errors="replace"),
                         metadata={"source": source, "format": suffix.lstrip(".")})]
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as stream:
            rows = list(csv.DictReader(stream))
        return [Document(page_content="\n".join(f"{k}: {v}" for k, v in row.items()),
                         metadata={"source": source, "format": "csv", "row": index})
                for index, row in enumerate(rows, 1)]
    if suffix in {".json", ".jsonl"}:
        if suffix == ".jsonl":
            values = [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines()
                      if line.strip()]
        else:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
            values = value if isinstance(value, list) else [value]
        return [Document(page_content="\n".join(_flatten_json(value)),
                         metadata={"source": source, "format": suffix.lstrip("."), "record": index})
                for index, value in enumerate(values, 1)]
    if suffix in {".html", ".htm"}:
        raw = path.read_text(encoding="utf-8", errors="replace")
        raw = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", raw)
        text = html.unescape(re.sub(r"(?s)<[^>]+>", " ", raw))
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
        return [Document(page_content=text, metadata={"source": source, "format": "html"})]
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise RuntimeError("读取 PDF 需要安装 pypdf") from exc
        reader = PdfReader(str(path))
        documents = []
        for index, page in enumerate(reader.pages, 1):
            text = page.extract_text() or ""
            if text.strip():
                documents.append(Document(page_content=text,
                    metadata={"source": source, "format": "pdf", "page": index}))
        return documents
    if suffix == ".docx":
        try:
            from docx import Document as WordDocument
        except ImportError as exc:
            raise RuntimeError("读取 DOCX 需要安装 python-docx") from exc
        doc = WordDocument(str(path))
        text = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
        return [Document(page_content=text, metadata={"source": source, "format": "docx"})]
    return []


class LocalDirLoader(BaseLoader):
    """加载常见文档与结构化文件，source 记为相对路径。"""

    path: str = "."

    def __init__(self, path: str = ".", **_ignored):
        # 注意：langchain-core 1.6.10 的 BaseLoader 是普通 ABC（非 pydantic 模型），
        # 不能把参数交给 super().__init__()，直接赋属性即可。
        self.path = str(path)

    def lazy_load(self) -> Iterator[Document]:
        root = Path(self.path)
        if root.is_file():
            files = [root]
        else:
            files = sorted(p for p in root.rglob("*") if p.suffix.lower() in _SUPPORTED_SUFFIXES)
        for p in files:
            rel = p.name if root.is_file() else str(p.relative_to(root))
            for document in _load_file(p):
                document.metadata["source"] = str(rel)
                yield document


class SingleFileLoader(BaseLoader):
    """第二个实现：只读一个文件。用来证明连接器可替换。"""

    path: str = ""

    def __init__(self, path: str, **_ignored):
        self.path = str(path)

    def lazy_load(self) -> Iterator[Document]:
        p = Path(self.path)
        if not p.is_file():
            raise ValueError(
                f"SingleFileLoader 需要一个文件路径，收到 {p}（"
                f"{'是目录' if p.is_dir() else '不存在'}）。"
                "要读目录请用 local_dir 连接器。"
            )
        yield from _load_file(p)
