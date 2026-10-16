"""SSE 事件契约 —— 前端组件与后端的**唯一**耦合点（《v3》§4.4）。

组件不 import 框架任何代码，只认这套事件。改这里等于改前后端协议，需双方同步。
"""

from __future__ import annotations

import json
from typing import Any

from ..errors import redact

TOKEN = "token"          # 增量文本
TOOL_CALL = "tool_call"  # 正在调用某个 function
HANDOFF = "handoff"      # 转人工
REFUSAL = "refusal"      # 拒答（不得伪装成正常回答）
DONE = "done"            # 结束
ERROR = "error"          # 错误

ALL_EVENTS = (TOKEN, TOOL_CALL, HANDOFF, REFUSAL, DONE, ERROR)


def safe_error(exc: BaseException, *, limit: int = 300) -> str:
    """把异常变成可以塞进 SSE 帧的短文本。

    接真实模型之后，上游的 401/429 响应体里可能回显 Authorization 头，
    所以这里先脱敏再截断 —— 错误事件是给用户看的，不是给运维看的，
    细节留在服务端日志里。
    """
    text = redact(f"{type(exc).__name__}: {exc}")
    text = " ".join(text.split())
    return text[:limit] + ("…" if len(text) > limit else "")


def frame(event: str, **payload: Any) -> dict:
    if event not in ALL_EVENTS:
        raise ValueError(f"未定义的事件类型 {event!r}；允许：{ALL_EVENTS}")
    return {"event": event, "data": json.dumps(payload, ensure_ascii=False)}
