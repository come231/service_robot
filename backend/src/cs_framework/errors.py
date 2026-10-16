"""框架级错误类型与密钥脱敏。

为什么单独一个模块：`impl/` 下的实现之间不得互相 import（由 test_layering.py 强制），
但它们需要共用同一套错误语义（缺 key、上游报错），且 API 层要能识别并脱敏。
放在 impl/ 之外，两边都可以引用，且不构成 impl 之间的依赖。
"""

from __future__ import annotations

import re

# 常见密钥形态：OpenAI 风格 sk-xxx、Bearer 头、以及各家长随机串
_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9_\-\.]{8,}"),
    re.compile(r"(?i)(api[_-]?key|authorization)\"?\s*[:=]\s*\"?[A-Za-z0-9_\-\.]{8,}"),
)


class ModelConfigError(RuntimeError):
    """配置本身有问题（找不到 profile、字段缺失等）。"""


class MissingApiKey(ModelConfigError):
    """该供应商需要 key 但没配。消息里必须写清「去哪设哪个变量」。"""


class ProviderError(RuntimeError):
    """上游（真实模型服务）返回错误或连不上。

    message 已经脱敏：绝不包含任何 key、也不包含请求头。
    """

    def __init__(self, message: str, *, status: int | None = None, detail: str = ""):
        super().__init__(message)
        self.status = status
        self.detail = redact(detail)


def mask_secret(value: str | None) -> str:
    """只留尾 4 位，用于打印。空值返回明确的中文标注，不返回空串（否则看不出「没配」）。"""
    if not value:
        return "（未配置）"
    if len(value) <= 8:
        return f"（已配置，长度 {len(value)}，不显示）"
    return f"{value[:3]}…{value[-4:]}"


def redact(text: str) -> str:
    """把可能混在报错里的密钥抹掉。

    上游 401 的响应体有时会回显 Authorization 头，日志与 SSE 都不能漏出去。
    """
    if not text:
        return ""
    out = str(text)
    for pat in _SECRET_PATTERNS:
        out = pat.sub("（已脱敏）", out)
    return out
