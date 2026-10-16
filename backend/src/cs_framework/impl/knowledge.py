"""数据接入层：知识库连接器。"""

from __future__ import annotations

from pathlib import Path
from typing import Iterator

from ..compat.lc import BaseLoader, Document

_TEXT_SUFFIXES = {".md", ".txt", ".markdown"}


class LocalDirLoader(BaseLoader):
    """从本地目录加载 .md / .txt。source 记为相对路径。"""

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
            files = sorted(p for p in root.rglob("*") if p.suffix.lower() in _TEXT_SUFFIXES)
        for p in files:
            try:
                text = p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                text = p.read_text(encoding="utf-8", errors="replace")
            rel = p.name if root.is_file() else str(p.relative_to(root))
            yield Document(page_content=text, metadata={"source": str(rel)})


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
        yield Document(page_content=p.read_text(encoding="utf-8"),
                       metadata={"source": p.name})
