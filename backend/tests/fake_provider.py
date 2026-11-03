"""一个本地「OpenAI 兼容」假服务器，用于离线验证真实模型接入路径。

为什么不用 mock：接真实模型最容易出错的地方是**协议细节** ——
SSE 分帧、`data: [DONE]`、返回顺序、空串、上游 401 的响应体里回显 key。
用假客户端（monkeypatch）测不到这些；用假服务器能测到，而且不需要网络与真 key。

它同时被 tests/test_openai_providers.py 和 tests/contract/test_extension_points.py 使用。
"""

from __future__ import annotations

import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

REPLY = "您好，营业时间是每天 9:00 到 21:00。"


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):     # 测试里不要刷栈
        pass


class FakeProvider:
    """可配置的假上游。

    fail_chat / fail_embed：给定 HTTP 状态码则返回错误，且**故意把 Authorization 头
    回显在错误体里** —— 真实世界确实会这样，脱敏逻辑必须扛得住。
    """

    def __init__(self, *, reply: str = REPLY, dim: int = 8,
                 fail_chat: int | None = None, fail_embed: int | None = None,
                 reject_empty: bool = True, reverse_embed_order: bool = True):
        self.reply = reply
        self.dim = dim
        self.fail_chat = fail_chat
        self.fail_embed = fail_embed
        self.reject_empty = reject_empty
        self.reverse_embed_order = reverse_embed_order
        self.requests: list[dict] = []
        self.tool_calls: list[dict] | None = None
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    # ── 生命周期 ────────────────────────────────────────────────────────
    def start(self) -> "FakeProvider":
        handler = type("Handler", (_Handler,), {})
        self._httpd = _QuietServer(("127.0.0.1", 0), handler)
        self._httpd.provider = self                      # type: ignore[attr-defined]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    def __enter__(self) -> "FakeProvider":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    @property
    def base_url(self) -> str:
        assert self._httpd is not None, "先 start()"
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}/v1"

    # ── 向量 ────────────────────────────────────────────────────────────
    def vector(self, text: str) -> list[float]:
        h = hashlib.sha256(text.encode("utf-8")).digest()
        raw = [b / 255.0 for b in h[: self.dim]]
        norm = sum(x * x for x in raw) ** 0.5 or 1.0
        return [round(x / norm, 6) for x in raw]


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args: Any) -> None:      # 测试里不要刷屏
        pass

    @property
    def provider(self) -> FakeProvider:
        return self.server.provider                 # type: ignore[attr-defined]

    # ── 工具 ────────────────────────────────────────────────────────────
    def _read_body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b"{}"
        try:
            return json.loads(raw or b"{}")
        except json.JSONDecodeError:
            return {}

    def _json(self, payload: dict, status: int = 200) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _fail(self, status: int, kind: str, auth: str) -> None:
        # 故意回显 Authorization：脱敏必须挡住它
        self._json({"error": {"message": f"Invalid API key for {kind}: {auth}", "type": "invalid_request_error",
                              "code": "invalid_api_key"}}, status)

    def _sse_chunk(self, payload: dict) -> None:
        data = f"data: {json.dumps(payload, ensure_ascii=False)}\r\n\r\n".encode("utf-8")
        self.wfile.write(b"%x\r\n" % len(data) + data + b"\r\n")
        self.wfile.flush()

    # ── 路由 ────────────────────────────────────────────────────────────
    def do_GET(self) -> None:                       # noqa: N802
        if self.path.rstrip("/").endswith("/models"):
            self._json({"object": "list", "data": [{"id": "fake-model", "object": "model"}]})
        else:
            self._json({"error": {"message": "not found"}}, 404)

    def do_POST(self) -> None:                      # noqa: N802
        body = self._read_body()
        auth = self.headers.get("Authorization") or ""
        p = self.provider
        p.requests.append({"path": self.path, "body": body})
        if self.path.rstrip("/").endswith("/chat/completions"):
            if p.fail_chat:
                return self._fail(p.fail_chat, "chat", auth)
            return self._chat(body)
        if self.path.rstrip("/").endswith("/embeddings"):
            if p.fail_embed:
                return self._fail(p.fail_embed, "embeddings", auth)
            return self._embeddings(body)
        self._json({"error": {"message": "not found"}}, 404)

    def _chat(self, body: dict) -> None:
        model = body.get("model") or "fake-model"
        if not body.get("stream"):
            if body.get("tools") and self.provider.tool_calls is not None:
                self._json({"id": "plan-1", "object": "chat.completion", "created": 0, "model": model,
                            "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                                "role": "assistant", "content": None, "tool_calls": self.provider.tool_calls}}]})
                return
            self._json({
                "id": "cmpl-1", "object": "chat.completion", "created": 0, "model": model,
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": self.provider.reply}}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 5, "total_tokens": 8},
            })
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        # 首帧只有 role（content 为 null）—— 真实网关都这么发，必须被容忍
        self._sse_chunk({"id": "c1", "object": "chat.completion.chunk", "created": 0, "model": model,
                         "choices": [{"index": 0, "delta": {"role": "assistant", "content": None},
                                      "finish_reason": None}]})
        text = self.provider.reply
        for i in range(0, len(text), 3):
            self._sse_chunk({"id": "c1", "object": "chat.completion.chunk", "created": 0, "model": model,
                             "choices": [{"index": 0, "delta": {"content": text[i:i + 3]},
                                          "finish_reason": None}]})
        # 只有 usage 的尾帧
        self._sse_chunk({"id": "c1", "object": "chat.completion.chunk", "created": 0, "model": model,
                         "choices": [], "usage": {"total_tokens": 8}})
        done = b"data: [DONE]\r\n\r\n"
        self.wfile.write(b"%x\r\n" % len(done) + done + b"\r\n")
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()

    def _embeddings(self, body: dict) -> None:
        p = self.provider
        texts = body.get("input")
        if isinstance(texts, str):
            texts = [texts]
        texts = list(texts or [])
        # 真实 OpenAI 只拒绝**完全空串**；" " 是合法输入。这里保持一致，
        # 否则测试会与真实行为不符（真模型通过、假服务器报错，等于白测）。
        if p.reject_empty and any(not str(t) for t in texts):
            self._json({"error": {"message": "input must not be empty string"}}, 400)
            return
        items = [{"object": "embedding", "index": i, "embedding": p.vector(str(t))}
                 for i, t in enumerate(texts)]
        if p.reverse_embed_order:
            items = list(reversed(items))       # 顺序不等于入参顺序：调用方必须按 index 排
        self._json({"object": "list", "model": body.get("model") or "fake-embed", "data": items})
