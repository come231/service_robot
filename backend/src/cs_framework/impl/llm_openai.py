"""生成层：OpenAI 兼容协议的真实模型接入。

**这个类就是「只认协议不认厂商」的落点。** 它不 import 任何厂商 SDK，
只用 `openai` 这个协议客户端 + base_url。于是：

    DeepSeek（deepseek-chat） / 通义千问（qwen-plus） / 智谱（glm-4-plus）
    Kimi / OpenAI / OpenRouter / 硅基流动 / 火山方舟 / Ollama / LM Studio / vLLM
    以及任何自建兼容网关……

换供应商 = 改 `backend/config/models.toml` 的 base_url + 模型名 + 一个 key，
本文件不动，骨架更不动。占位实现（template / echo）继续保留，
所以「没有 key 也能起服务、能对话」这件事不受影响。

约定（踩过的坑，别删）：
  * `delta.reasoning_content` 是思维链（deepseek-reasoner 等），**不作为回答正文**吐出，
    而是放进 additional_kwargs —— 客服场景不该把推理过程念给用户听。
    同时 content 可能整段为 None（只有推理），所以必须容忍 None。
  * 上游报错一律包成 ProviderError 且**已脱敏**：401 的响应体偶尔回显 key，
    绝不能进日志、更不能进 SSE 帧。
"""

from __future__ import annotations

from typing import Any, Iterator

from ..compat.lc import (
    AIMessage,
    AIMessageChunk,
    BaseChatModel,
    BaseMessage,
    ChatGeneration,
    ChatGenerationChunk,
    ChatResult,
    HumanMessage,
    PrivateAttr,
)
from ..errors import MissingApiKey, ProviderError, redact

_ROLE_MAP = {"system": "system", "human": "user", "ai": "assistant", "tool": "tool"}


def _text_of(message: Any) -> str:
    """取一条消息的文本；content 可能是 str，也可能是 [{type:text,...}] 分片列表。"""
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, str):
                parts.append(p)
            elif isinstance(p, dict) and p.get("type") == "text":
                parts.append(str(p.get("text", "")))
        return "".join(parts)
    return str(content or "")


def to_openai_messages(messages: Any) -> list[dict[str, str]]:
    """LangChain 消息 → OpenAI 协议消息。纯函数，便于单测。"""
    if isinstance(messages, str):
        messages = [HumanMessage(content=messages)]
    out: list[dict[str, str]] = []
    for m in messages:
        if isinstance(m, str):
            out.append({"role": "user", "content": m})
            continue
        role = _ROLE_MAP.get(getattr(m, "type", "human"), "user")
        out.append({"role": role, "content": _text_of(m)})
    return out


class OpenAIChatModel(BaseChatModel):
    """走 OpenAI 兼容协议的真实对话模型。"""

    base_url: str = ""
    model: str = ""
    api_key: str = ""
    requires_key: bool = True            # 本地服务（Ollama/LM Studio）为 False
    temperature: float = 0.2
    max_tokens: int | None = None
    timeout_s: float = 30.0
    max_retries: int = 2
    extra_headers: dict[str, str] = {}

    _client: Any = PrivateAttr(default=None)

    def __init__(self, *, client: Any | None = None, **kw: Any):
        super().__init__(**kw)
        if client is not None:
            self._client = client          # 测试可注入假客户端；生产走下面这条真路径
        else:
            if self.requires_key and not self.api_key:
                raise MissingApiKey(
                    "生成模型缺 API key：往 backend/.env 填 KEY，"
                    "或用 `python -m cs_framework.config show` 看当前该设哪个变量"
                )
            if not self.base_url:
                raise MissingApiKey(f"生成模型缺 base_url（provider={self.model!r} 未配置地址）")
            self._client = self._build_client()

    def _build_client(self):
        from openai import OpenAI                  # 延迟导入：占位实现不需要 openai

        return OpenAI(api_key=self.api_key or "not-needed", base_url=self.base_url,
                      timeout=self.timeout_s, max_retries=self.max_retries,
                      default_headers=self.extra_headers or None)

    def plan_tools(self, messages: list[dict], tools: list[dict]) -> list[dict]:
        """Native tool selection; execution always remains in the framework gateway."""
        import json
        try:
            response = self._client.chat.completions.create(
                model=self.model, messages=messages, tools=tools, tool_choice="auto",
                temperature=0, stream=False)
            result = []
            for call in response.choices[0].message.tool_calls or []:
                arguments = json.loads(call.function.arguments)
                if not isinstance(arguments, dict):
                    raise ValueError("Tool arguments must be an object")
                result.append({"name": call.function.name, "arguments": arguments})
            return result
        except Exception as exc:
            raise self._wrap(exc) from exc

    @property
    def _llm_type(self) -> str:
        return "openai-compatible"

    @property
    def model_id(self) -> str:
        return self.model

    def _payload(self, messages: Any, stop: list[str] | None, *, stream: bool,
                 **kwargs: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": to_openai_messages(messages),
            "stream": stream,
        }
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if self.max_tokens:
            payload["max_tokens"] = self.max_tokens
        if stop:
            payload["stop"] = stop
        payload.update(kwargs)                     # 厂商特有参数可以从外面透传
        return payload

    def _wrap(self, err: Exception) -> ProviderError:
        status = getattr(err, "status_code", None)
        body = getattr(err, "message", None) or str(err)
        return ProviderError(
            f"上游模型 {self.model} 调用失败"
            + (f"（HTTP {status}）" if status else "")
            + f"：{redact(str(body))[:300]}",
            status=status, detail=str(err),
        )

    def _generate(self, messages: Any, stop: list[str] | None = None,
                  run_manager: Any = None, **kwargs: Any) -> ChatResult:
        try:
            resp = self._client.chat.completions.create(
                **self._payload(messages, stop, stream=False, **kwargs))
        except (MissingApiKey, ProviderError):
            raise
        except Exception as e:                     # noqa: BLE001 —— 统一包成 ProviderError
            raise self._wrap(e) from e

        choice = resp.choices[0]
        content = getattr(choice.message, "content", None) or ""
        usage = getattr(resp, "usage", None)
        return ChatResult(generations=[ChatGeneration(message=AIMessage(
            content=content,
            response_metadata={
                "model": getattr(resp, "model", self.model),
                "finish_reason": getattr(choice, "finish_reason", None),
                "usage": getattr(usage, "total_tokens", None) if usage else None,
            },
        ))])

    def _stream(self, messages: Any, stop: list[str] | None = None,
                run_manager: Any = None, **kwargs: Any) -> Iterator[ChatGenerationChunk]:
        try:
            stream = self._client.chat.completions.create(
                **self._payload(messages, stop, stream=True, **kwargs))
        except (MissingApiKey, ProviderError):
            raise
        except Exception as e:                     # noqa: BLE001
            raise self._wrap(e) from e

        try:
            for chunk in stream:
                choices = getattr(chunk, "choices", None) or []
                if not choices:                    # 有些网关会补一个只有 usage 的尾帧
                    continue
                delta = choices[0].delta
                piece = getattr(delta, "content", None) or ""
                reasoning = getattr(delta, "reasoning_content", None)
                if not piece and not reasoning:
                    continue
                extra = {"reasoning_content": reasoning} if reasoning else {}
                yield ChatGenerationChunk(
                    message=AIMessageChunk(content=piece, additional_kwargs=extra))
        except Exception as e:                     # noqa: BLE001 —— 流中途断开也要给出可读原因
            raise self._wrap(e) from e
