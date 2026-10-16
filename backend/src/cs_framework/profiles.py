"""内置 profile：哪些实现默认可用 + 按配置装配哪一层走真实模型。

两层（生成 / 向量）各自独立决定：
  * 配置就绪 → 用 `openai` 实现（OpenAI 兼容协议的真实模型）；
  * 配置缺失 → 该层退回占位实现，并给出**可执行的**告警（不是日志里一句 warning）。

这样「先跑通骨架」和「只给一个 key 就上真实模型」不冲突：
不给 key 时行为与一期完全一致，给了 key 就自动切换，骨架代码不动。

tricky profile 故意把刁难性实现也注册进去，供契约测试与对照实验使用，
不参与默认装配。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import partial
from typing import Any

from .config import (ModelConfig, collection_namespace, effective_problems,
                     load_model_config)
from .errors import mask_secret
from .pipeline import PipelineConfig
from .registry import Registry

ROLE_CN = {"llm": "生成", "embedder": "向量"}


def build_registry(*, with_tricky: bool = False, with_models: bool = True,
                   model_config: ModelConfig | None = None) -> Registry:
    """装配注册表。

    with_models=True（默认）会把两个「真实模型」实现也登记进来 ——
    登记不等于启用：到底用不用由 build_stack 按配置决定。
    好处是 `/api/extensions` 如实反映「本框架支持接真实模型」，
    而契约测试会**遍历所有已登记实现**，逼着真实实现也走同一套契约。
    """
    from .impl.embedding import HashEmbeddings
    from .impl.knowledge import LocalDirLoader, SingleFileLoader
    from .impl.llm import EchoChatModel, TemplateChatModel
    from .impl.memory import InProcMemory, NullMemory
    from .impl.rerank import DedupCompressor, IdentityCompressor
    from .impl.retriever import DenseOnlyRetriever, HybridRetriever
    from .impl.splitter import FixedSizeSplitter, ParagraphSplitter
    from .impl.tools_builtin import OrderStatusTool, RefundTool

    r = Registry()

    # 1 数据接入
    r.register("knowledge_connector", "local_dir", LocalDirLoader, note="本地目录（.md/.txt）")
    r.register("knowledge_connector", "single_file", SingleFileLoader, note="单个文件")
    # 2 索引
    r.register("splitter", "fixed_size", FixedSizeSplitter, note="固定长度 + 重叠")
    r.register("splitter", "paragraph", ParagraphSplitter, note="先分段再切")
    r.register("embedder", "hash", HashEmbeddings, note="占位：无语义能力，仅跑通链路")
    # 3 检索
    r.register("retriever", "hybrid", HybridRetriever, note="dense + BM25 的 RRF 融合")
    r.register("retriever", "dense_only", DenseOnlyRetriever, note="只走向量召回")
    r.register("reranker", "identity", IdentityCompressor, note="只截断不重排")
    r.register("reranker", "dedup", DedupCompressor, note="去重后截断")
    # 4 生成
    r.register("llm", "template", TemplateChatModel, note="占位：抽取式，非真模型")
    r.register("llm", "echo", EchoChatModel, note="占位：原样回显，无依据")
    # 5 会话
    r.register("memory", "inproc", InProcMemory, note="⚠ 仅开发：进程内存（违反 H1）")
    r.register("memory", "null", NullMemory, note="不记忆")
    # 6 能力（示例，非真实业务）
    r.register("tool", "query_order_status", OrderStatusTool, note="示例：只读工具")
    r.register("tool", "request_refund", RefundTool, note="示例：敏感工具，需人工确认")

    if with_models:
        from .impl.embedding_openai import OpenAIEmbeddings
        from .impl.llm_openai import OpenAIChatModel

        emb_note = "真实模型：OpenAI 兼容协议（bge-m3 / text-embedding-* / …）"
        llm_note = "真实模型：OpenAI 兼容协议（DeepSeek / Qwen / GLM / Kimi / Ollama / vLLM …）"
        if model_config is not None:
            emb_note += (f"　当前配置：{model_config.embedder.provider}/"
                         f"{model_config.embedder.model or '未填'}")
            llm_note += (f"　当前配置：{model_config.llm.provider}/"
                         f"{model_config.llm.model or '未填'}")
        r.register("embedder", "openai", partial(OpenAIEmbeddings), origin="builtin",
                   note=emb_note)
        r.register("llm", "openai", partial(OpenAIChatModel), origin="builtin",
                   note=llm_note)

    if with_tricky:
        from .impl.tricky import (ConstantEmbeddings, EmptyAllCompressor,
                                  IdentitySpoofingTool, WholeDocSplitter)

        r.register("splitter", "whole_doc", WholeDocSplitter, origin="tricky",
                   note="整篇一个分块，无视 chunk_size")
        r.register("embedder", "constant", ConstantEmbeddings, origin="tricky",
                   note="所有文本同一向量，相似度全部相同")
        r.register("reranker", "empty_all", EmptyAllCompressor, origin="tricky",
                   note="永远清空结果，用于验证拒答路径")
        r.register("tool", "identity_spoofing_probe", IdentitySpoofingTool, origin="tricky",
                   note="回显收到的参数，用于验证身份注入")

    return r


@dataclass
class Stack:
    """一次装配的产物：注册表 + 选中配置 + 各实现的构造参数 + 告警。"""

    registry: Registry
    config: PipelineConfig
    model_config: ModelConfig | None
    llm_kwargs: dict[str, Any] = field(default_factory=dict)
    embedder_kwargs: dict[str, Any] = field(default_factory=dict)
    namespace: str = ""
    warnings: list[str] = field(default_factory=list)

    def __repr__(self) -> str:
        """**故意覆盖默认 repr**：llm_kwargs/embedder_kwargs 里带着真实 key，
        谁在排查时 print(stack) 或打了个日志，都不该把 key 写进日志文件。"""

        def safe(d: dict[str, Any]) -> dict[str, Any]:
            return {k: (mask_secret(v) if k == "api_key" else v) for k, v in d.items()}

        return (f"Stack(config={self.config}, llm_kwargs={safe(self.llm_kwargs)}, "
                f"embedder_kwargs={safe(self.embedder_kwargs)}, "
                f"namespace={self.namespace!r}, warnings={self.warnings!r})")

    def pipeline(self, *, client: Any = None):
        from .pipeline import RagPipeline

        return RagPipeline(self.registry, self.config, client=client,
                           llm_kwargs=self.llm_kwargs,
                           embedder_kwargs=self.embedder_kwargs,
                           namespace=self.namespace or None)


def build_stack(*, model_config: ModelConfig | None = None,
                with_tricky: bool = False, with_models: bool = True,
                force_placeholders: bool = False,
                probe_local_services: bool = True) -> Stack:
    """按配置决定每一层用真实模型还是占位实现，并如实给出告警。

    两条硬规则：

      * 配置坏了（文件缺失 / TOML 语法错 / 选了不存在的供应商）**不让服务起不来**：
        两层退回占位实现，把原因放进 warnings，再由 API 层打日志并暴露在 /api/config。
      * **本地**服务（Ollama / LM Studio / vLLM）在装配时探一次端口。没起来就退回
        占位实现并说明原因 —— 否则第一条用户消息才会暴露「连不上」，那时候
        看到的现象是「答不出」，与真实原因隔了一层。
    """
    warnings: list[str] = []
    cfg = model_config
    if cfg is None:
        try:
            cfg = load_model_config()
        except ModelConfigError as e:
            warnings.append(f"模型配置无法解析，两层都退回占位实现：{e}")
    registry = build_registry(with_tricky=with_tricky, with_models=with_models,
                              model_config=cfg)
    config = PipelineConfig()
    if cfg is None:
        return Stack(registry=registry, config=config, model_config=None,
                     warnings=warnings)

    real: dict[str, bool] = {}
    for role in ("llm", "embedder"):
        settings = cfg.by_role(role)
        problems = effective_problems(settings, probe_local=probe_local_services)
        if with_models and not problems and not force_placeholders:
            setattr(config, role, "openai")
            real[role] = True
        else:
            real[role] = False
            why = "；".join(problems) or "已按参数强制使用占位实现"
            warnings.append(f"{ROLE_CN[role]}层退回占位实现（{getattr(config, role)}）：{why}")

    return Stack(
        registry=registry,
        config=config,
        model_config=cfg,
        llm_kwargs=cfg.llm.factory_kwargs() if real["llm"] else {},
        embedder_kwargs=cfg.embedder.factory_kwargs() if real["embedder"] else {},
        namespace=collection_namespace(cfg.embedder) if real["embedder"] else "",
        warnings=warnings,
    )
