"""索引层：OpenAI 兼容协议的真实向量模型接入（bge-m3 / text-embedding-* / …）。

与 llm_openai.py 同一个思路：只认协议。所以本地 Ollama（bge-m3）、
硅基流动、通义、智谱、OpenAI、自建 vLLM 全都用这一个实现。

约定（踩过的坑，别删）：
  * **维度必须显式对上**。Qdrant 集合是按维度创建的；把 1024 维的 bge-m3
    向量写进按 256 维 hash 建的集合，要么报错要么静默串味。所以：
    - `declared_dim` 由配置给出（可留空，则首次调用自动探测并缓存）；
    - 每次返回都校验维度一致，不一致直接报错而不是写进去；
    - 集合名由 `config.collection_namespace` 带上「供应商+模型+维度」，
      换模型就换集合，绝不复用旧向量。
  * `data[].index` 必须用来排序：有的网关（和并发分片）返回顺序不等于入参顺序，
    直接按返回顺序取会让「第 3 条文本拿到第 1 条的向量」—— 这种错不报错，只是答错。
  * 空串会被上游拒绝（有的报 400），统一替换成一个空格。
  * 批量大小要可配：各家上限不同（OpenAI 单请求有 token 上限，本地服务可能只吃 8 条）。
"""

from __future__ import annotations

from typing import Any

from ..compat.lc import Embeddings
from ..errors import MissingApiKey, ProviderError, redact


class OpenAIEmbeddings(Embeddings):
    """走 OpenAI 兼容协议的真实向量模型。

    ⚠ langchain-core 1.6.10 里 `Embeddings` 是**普通 ABC，不是 pydantic 模型**
      （`Embeddings.__init__ is object.__init__`）。所以这里不能用「注解当字段」那套，
      必须写显式 `__init__`，更不能 `super().__init__(**kw)` —— 会抛
      `object.__init__() takes exactly one argument`。基础类型是不是 pydantic
      各扩展点并不一致（见 compat/lc.py 与技能里的对照表），加实现前先确认。
    """

    def __init__(self, *, base_url: str = "", model: str = "", api_key: str = "",
                 requires_key: bool = True, declared_dim: int = 0,
                 batch_size: int = 32, timeout_s: float = 30.0, max_retries: int = 2,
                 extra_headers: dict[str, str] | None = None,
                 client: Any | None = None):
        self.base_url = base_url
        self.model = model
        self.api_key = api_key
        self.requires_key = requires_key
        self.declared_dim = int(declared_dim or 0)
        self.batch_size = batch_size
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.extra_headers = dict(extra_headers or {})
        self._dim = self.declared_dim
        if client is not None:
            self._client = client
        else:
            if self.requires_key and not self.api_key:
                raise MissingApiKey(
                    "向量模型缺 API key：往 backend/.env 填 KEY，"
                    "或用 `python -m cs_framework.config show` 看当前该设哪个变量"
                )
            if not self.base_url:
                raise MissingApiKey(f"向量模型缺 base_url（model={self.model!r} 未配置地址）")
            self._client = self._build_client()

    def _build_client(self):
        from openai import OpenAI                  # 延迟导入

        return OpenAI(api_key=self.api_key or "not-needed", base_url=self.base_url,
                      timeout=self.timeout_s, max_retries=self.max_retries,
                      default_headers=self.extra_headers or None)

    # ── 维度 ────────────────────────────────────────────────────────────
    @property
    def dim(self) -> int:
        """向量维度。未声明时真调一次探测并缓存（检索层需要它来建集合）。"""
        if self._dim:
            return self._dim
        self._dim = len(self._embed(["dimension probe"])[0])
        return self._dim

    # ── 契约实现 ────────────────────────────────────────────────────────
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        step = max(1, int(self.batch_size))
        for i in range(0, len(texts), step):
            out.extend(self._embed(texts[i:i + step]))
        return out

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text])[0]

    # ── 内部 ────────────────────────────────────────────────────────────
    def _embed(self, texts: list[str]) -> list[list[float]]:
        batch = [t if (t and t.strip()) else " " for t in texts]
        try:
            resp = self._client.embeddings.create(model=self.model, input=batch)
        except ProviderError:
            raise
        except Exception as e:                     # noqa: BLE001 —— 统一包成可读的上游错误
            status = getattr(e, "status_code", None)
            body = getattr(e, "message", None) or str(e)
            raise ProviderError(
                f"上游向量模型 {self.model} 调用失败"
                + (f"（HTTP {status}）" if status else "")
                + f"：{redact(str(body))[:300]}",
                status=status, detail=str(e),
            ) from e

        items = sorted(getattr(resp, "data", None) or [], key=lambda d: getattr(d, "index", 0))
        vectors = [list(getattr(d, "embedding", None) or []) for d in items]
        if len(vectors) != len(batch):
            raise ProviderError(
                f"向量返回条数与请求不一致：请求 {len(batch)} 条，返回 {len(vectors)} 条"
                f"（model={self.model}）"
            )
        dims = {len(v) for v in vectors}
        if len(dims) != 1 or 0 in dims:
            raise ProviderError(f"向量维度不一致或为空：{sorted(dims)}（model={self.model}）")
        got = dims.pop()
        if self._dim and got != self._dim:
            raise ProviderError(
                f"向量维度发生变化：已缓存 {self._dim}，本次返回 {got}。"
                "换模型请同时清空/重建向量集合（配置里 collection_namespace 会随模型变）"
            )
        self._dim = got
        return vectors
