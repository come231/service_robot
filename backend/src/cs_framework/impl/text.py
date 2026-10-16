"""中英混排的轻量分词。无第三方依赖。

中文用字符二元组（bigram），拉丁/数字用词。用于稀疏检索与哈希向量化。
"""

from __future__ import annotations

import re

_WORD = re.compile(r"[A-Za-z0-9_]+")
_CJK = re.compile(r"[\u4e00-\u9fff]")


def tokenize(text: str) -> list[str]:
    toks: list[str] = [w.lower() for w in _WORD.findall(text)]
    cjk = _CJK.findall(text)
    if len(cjk) == 1:
        toks.append(cjk[0])
    else:
        toks.extend(a + b for a, b in zip(cjk, cjk[1:]))
    return toks
