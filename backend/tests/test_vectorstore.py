"""向量库（vectorstore 扩展点）的行为验证。

三个实现的分工：

  * `memory` / `qdrant`（注入内存 client）—— **离线必跑**，谁都能复现；
  * `milvus` —— 需要 Docker 里的真服务，连不上就 skip（不让别人的机器红）。

另有一条真·集成用例：配置成 Milvus 时，数据**确实落在 Milvus 里**
（用完删掉自己造的集合，不污染别人的库）。
"""

from __future__ import annotations

import pytest
from qdrant_client import QdrantClient

from cs_framework.config import VectorStoreSettings, load_model_config
from cs_framework.impl.embedding import HashEmbeddings
from cs_framework.impl.store_memory import MemoryStore
from cs_framework.impl.store_milvus import MilvusStore
from cs_framework.impl.store_qdrant import QdrantStore
from cs_framework.interfaces.ports import EXTENSION_POINT_BY_KEY, VectorStore
from cs_framework.pipeline import PipelineConfig, RagPipeline
from cs_framework.profiles import build_registry, build_stack
from tests.conftest import FIXTURE

MILVUS_URI = "http://127.0.0.1:19530"
PROBE_COLLECTION = "cs_test_probe"


def _milvus_up() -> bool:
    from cs_framework.config import local_endpoint_reachable

    return local_endpoint_reachable(MILVUS_URI)


requires_milvus = pytest.mark.skipif(not _milvus_up(), reason="Milvus 未运行（docker start milvus-standalone）")


def _vectors(dim: int, n: int = 3) -> list[list[float]]:
    out = []
    for i in range(n):
        v = [0.0] * dim
        v[i % dim] = 1.0
        out.append(v)
    return out


def _payloads(n: int = 3) -> list[dict]:
    return [{"page_content": f"文档 {i}", "metadata": {"doc_id": f"d#{i}", "source": "t.md"}}
            for i in range(n)]


# ── 契约声明本身 ────────────────────────────────────────────────────────────
def test_vectorstore_is_a_declared_extension_point():
    ep = EXTENSION_POINT_BY_KEY["vectorstore"]
    assert ep.layer == "3 检索"
    assert not ep.from_langchain, "这一层用的是框架自己的 Protocol（理由见 ports.py）"
    assert set(ep.required_methods) == {"ensure", "upsert", "query", "count", "describe"}


def test_all_three_stores_satisfy_the_protocol():
    objs = [MemoryStore(collection="x", dim=4),
            QdrantStore(collection="x", dim=4, client=QdrantClient(":memory:")),
            MilvusStore(collection="x", dim=4, client=object())]   # client 注入，不真连
    for obj in objs:
        assert isinstance(obj, VectorStore), f"{type(obj).__name__} 不满足 VectorStore 契约"


# ── 离线实现的行为 ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("kind", ["memory", "qdrant"])
def test_offline_stores_roundtrip(kind):
    store = (MemoryStore(collection=f"t_{kind}", dim=4) if kind == "memory"
             else QdrantStore(collection=f"t_{kind}", dim=4,
                              client=QdrantClient(":memory:")))
    store.drop()
    store.ensure()
    assert store.upsert([0, 1, 2], _vectors(4), _payloads()) == 3
    assert store.count() == 3

    hits = store.query([1.0, 0.0, 0.0, 0.0], 2)
    assert hits and len(hits) <= 2
    assert hits[0][2]["page_content"].startswith("文档")
    assert [h[1] for h in hits] == sorted([h[1] for h in hits], reverse=True)
    assert store.describe()["dim"] == 4 and store.describe()["kind"] == kind

    store.drop()
    assert store.count() == 0
    assert store.query([1.0, 0.0, 0.0, 0.0], 5) == [], "集合不存在时应返回空，而不是抛错"


@pytest.mark.parametrize("kind", ["memory", "qdrant"])
def test_dimension_guard_rejects_mismatch(kind):
    """两类错维度都要拒绝：写错维度 / 复用维度不同的同名集合。"""
    store = (MemoryStore(collection="guard", dim=4) if kind == "memory"
             else QdrantStore(collection="guard", dim=4, client=QdrantClient(":memory:")))
    store.drop()
    with pytest.raises(ValueError) as ei:
        store.upsert([1], [[0.0] * 7], [{"page_content": "x", "metadata": {}}])
    assert "维度" in str(ei.value)

    if kind == "qdrant":
        # 同一个 client 上再用「同名集合 + 不同维度」：ensure 必须报错而不是静默复用
        store.ensure()
        conflicting = QdrantStore(collection="guard", dim=8, client=store._client)  # noqa: SLF001
        with pytest.raises(ValueError) as ei2:
            conflicting.ensure()
        assert "维度" in str(ei2.value) and "4" in str(ei2.value)


# ── 与骨架的装配 ────────────────────────────────────────────────────────────
def test_pipeline_uses_injected_store_and_reports_it():
    registry = build_registry()
    store = MemoryStore(collection="kb", dim=256)
    pipeline = RagPipeline(registry, PipelineConfig(vectorstore="memory"), store=store)
    assert pipeline.index([str(FIXTURE)]).chunks >= 1
    assert pipeline.store.count() >= 1
    desc = pipeline.describe()
    assert desc["vectorstore"] == "memory" and desc["store"]["kind"] == "memory"
    assert pipeline.retrieve("营业时间"), "内存向量库也必须能召回"


def test_pipeline_recreate_drops_stale_points():
    """重建索引时先删集合：分块数变少不能留下「检索得到、原文已不在」的幽灵文档。"""
    registry = build_registry()
    store = MemoryStore(collection="kb", dim=256)
    pipeline = RagPipeline(registry, PipelineConfig(vectorstore="memory"), store=store)
    pipeline.index([str(FIXTURE)])
    fresh = pipeline.store.count()
    assert fresh >= 1

    # 手工塞一条「旧语料」的残留点，模拟上一版索引留下的幽灵文档
    pipeline.store.upsert([9999], [[0.0] * 256],
                          [{"page_content": "上一版语料里的旧文档", "metadata": {"doc_id": "old#0"}}])
    assert pipeline.store.count() == fresh + 1

    pipeline.index([str(FIXTURE)], recreate=True)
    assert pipeline.store.count() == fresh, "recreate 必须把旧点清掉"
    assert all("old#0" != (h.document.metadata.get("doc_id")) for h in pipeline.retrieve("旧文档"))


def test_stack_uses_configured_kind_and_can_be_overridden(tmp_path):
    toml = tmp_path / "models.toml"
    toml.write_text("[active]\nllm = \"a\"\nembedder = \"a\"\n\n"
                    "[providers.a]\nbase_url = \"http://127.0.0.1:9/v1\"\n"
                    "api_key_env = \"K\"\nllm_model = \"m\"\nembed_model = \"m\"\ndim = 8\n\n"
                    "[vectorstore]\nkind = \"memory\"\ncollection = \"kb\"\n", encoding="utf-8")
    cfg = load_model_config(toml, env={"K": "k-1234567890"}, read_env_files=False)
    assert cfg.vectorstore.kind == "memory"

    stack = build_stack(model_config=cfg)
    assert stack.config.vectorstore == "memory"
    assert stack.store_kwargs == {"collection": "kb"}

    forced = build_stack(model_config=cfg, vectorstore_kind="qdrant")
    assert forced.config.vectorstore == "qdrant"

    with pytest.raises(Exception):
        build_stack(model_config=cfg, vectorstore_kind="没这个后端")


def test_milvus_unreachable_fails_loudly_by_default(tmp_path):
    """配了 Milvus 却连不上：默认**不能**悄悄换成内存库（数据去哪了是有后果的）。"""
    toml = tmp_path / "models.toml"
    toml.write_text("[active]\nllm = \"a\"\nembedder = \"a\"\n\n"
                    "[providers.a]\nbase_url = \"http://127.0.0.1:9/v1\"\n"
                    "api_key_env = \"K\"\nllm_model = \"m\"\nembed_model = \"m\"\n\n"
                    "[vectorstore]\nkind = \"milvus\"\n"
                    "milvus_uri = \"http://127.0.0.1:19531\"\n", encoding="utf-8")  # 必然没人监听
    cfg = load_model_config(toml, env={"K": "k-1234567890"}, read_env_files=False)

    strict = build_stack(model_config=cfg)
    assert strict.config.vectorstore == "milvus", "on_unreachable=fail 时必须保持 Milvus"
    assert any("on_unreachable=fail" in w for w in strict.warnings), strict.warnings
    assert any("启动会失败" in w for w in strict.warnings)

    lenient = build_stack(model_config=_with_on_unreachable(cfg, "memory"))
    assert lenient.config.vectorstore == "memory"
    assert lenient.store_kwargs == {"collection": "kb"}
    assert any("数据不持久" in w for w in lenient.warnings), lenient.warnings


def _with_on_unreachable(cfg, on_unreachable: str):
    """同一份配置、只改 [vectorstore].on_unreachable（dataclass 是 frozen 的）。"""
    import dataclasses

    return dataclasses.replace(cfg, vectorstore=dataclasses.replace(
        cfg.vectorstore, on_unreachable=on_unreachable))


# ── 真·Milvus 集成 ──────────────────────────────────────────────────────────
@requires_milvus
def test_milvus_roundtrip_against_the_real_service():
    store = MilvusStore(collection=PROBE_COLLECTION, dim=4, uri=MILVUS_URI)
    try:
        store.drop()
        store.ensure()
        store.ensure()                                  # 幂等
        assert store.upsert([0, 1, 2], _vectors(4), _payloads()) == 3
        assert store.count() == 3, "写入后必须立刻数得到（upsert 里有 flush）"

        hits = store.query([1.0, 0.0, 0.0, 0.0], 2)
        assert hits, "Milvus 必须返回结果"
        assert hits[0][2]["page_content"].startswith("文档")
        assert hits[0][2]["metadata"]["doc_id"].startswith("d#")
        assert [h[1] for h in hits] == sorted([h[1] for h in hits], reverse=True)

        desc = store.describe()
        assert desc["kind"] == "milvus" and desc["connected"] is True
        assert desc["collection"] == PROBE_COLLECTION and desc["dim"] == 4

        # 覆盖写：同一个 id 再写一次，条数不变
        store.upsert([0], [[0.0, 0.0, 0.0, 1.0]], [{"page_content": "改过了", "metadata": {}}])
        assert store.count() == 3, "upsert 同一主键应覆盖而不是新增"
    finally:
        store.drop()


@requires_milvus
def test_milvus_dimension_guard_reads_existing_schema():
    store = MilvusStore(collection=PROBE_COLLECTION, dim=4, uri=MILVUS_URI)
    try:
        store.drop()
        store.ensure()
        other = MilvusStore(collection=PROBE_COLLECTION, dim=8, uri=MILVUS_URI)
        with pytest.raises(ValueError) as ei:
            other.ensure()
        assert "维度" in str(ei.value) and "4" in str(ei.value)
    finally:
        store.drop()


@requires_milvus
def test_end_to_end_indexing_into_milvus():
    """整条链路落在真 Milvus 上：索引 → 真条数 → 召回。"""
    registry = build_registry()
    store = MilvusStore(collection=PROBE_COLLECTION, dim=256, uri=MILVUS_URI)
    pipeline = RagPipeline(registry, PipelineConfig(vectorstore="milvus"), store=store)
    try:
        report = pipeline.index([str(FIXTURE)], recreate=True)
        assert report.chunks >= 1
        assert pipeline.store.count() == report.chunks, "Milvus 里的条数应与索引报告一致"
        hits = pipeline.retrieve("营业时间")
        assert hits, "从 Milvus 召回必须拿到结果"
        assert hits[0].document.metadata.get("source")
    finally:
        pipeline.store.drop()
