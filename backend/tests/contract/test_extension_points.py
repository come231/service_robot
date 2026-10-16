"""契约测试套件（《v3》§2.3(c)）：每个扩展点都必须有 ≥2 个实现，且都满足同一套契约。

新增一个扩展点实现却忘了登记、或者实现不满足契约，本文件会失败。
"""

from __future__ import annotations

import pytest
from qdrant_client import QdrantClient

from cs_framework.compat.lc import Document
from cs_framework.impl.embedding import HashEmbeddings
from cs_framework.interfaces.ports import EXTENSION_POINTS
from tests.conftest import FIXTURE
from tests.fake_provider import FakeProvider

KEYS = [ep.key for ep in EXTENSION_POINTS]
FAKE_KEY = "sk-test-secret-1234567890"


@pytest.fixture(scope="session")
def fake_provider():
    """真实模型实现也要过契约：用本地假上游，离线、确定性。"""
    with FakeProvider() as p:
        yield p


def _docs():
    return [
        Document(page_content="客服人工在线时间是每天 9:00 到 21:00。",
                 metadata={"doc_id": "faq.md#0", "source": "faq.md", "chunk_index": 0}),
        Document(page_content="未发货订单可以直接申请退款。",
                 metadata={"doc_id": "faq.md#1", "source": "faq.md", "chunk_index": 1}),
    ]


def build(key: str, name: str, registry, fake_provider=None):
    if key == "knowledge_connector":
        # 连接器各自的构造参数不同：local_dir 要目录，single_file 要文件
        target = FIXTURE if name == "local_dir" else FIXTURE / "faq.md"
        return registry.create(key, name, path=str(target))
    if key == "retriever":
        return registry.create(key, name, client=QdrantClient(":memory:"),
                               embedder=HashEmbeddings())
    if name == "openai":
        # 真实现走真 HTTP（本地假上游），只把地址与 key 换掉
        assert fake_provider is not None, "openai 实现需要 fake_provider"
        return registry.create(key, name, base_url=fake_provider.base_url, api_key=FAKE_KEY,
                               model="fake-model" if key == "llm" else "fake-embed")
    return registry.create(key, name)


# ── 各扩展点的契约检查 ──────────────────────────────────────────────────
def _check_knowledge_connector(obj):
    docs = list(obj.load())
    assert docs, "连接器必须至少加载到 1 个文档"
    assert all("source" in d.metadata for d in docs), "每个文档必须有 source"


def _check_splitter(obj):
    long_text = "客服人工在线时间是每天 9:00 到 21:00。\n\n" * 40
    out = obj.split_text(long_text)
    assert isinstance(out, list) and out, "split_text 必须返回非空 list[str]"
    assert all(isinstance(p, str) and p.strip() for p in out), "分块必须是非空字符串"


def _check_embedder(obj):
    vs = obj.embed_documents(["你好", "退款"])
    assert len(vs) == 2 and all(isinstance(v, list) for v in vs)
    assert len({len(v) for v in vs}) == 1, "所有向量维度必须一致"
    q = obj.embed_query("你好")
    assert len(q) == len(vs[0]), "查询向量与文档向量维度必须一致"


def _check_retriever(obj):
    obj.index(_docs())
    hits = obj._get_relevant_documents("营业时间")
    assert isinstance(hits, list) and hits, "召回必须返回非空 list[Document]"
    assert all(isinstance(d, Document) for d in hits)
    assert hits[0].metadata.get("_score") is not None, "必须回填 _score 供上层构造 Retrieved"


def _check_reranker(obj):
    docs = _docs()
    out = obj.compress_documents(docs, "退款")
    assert isinstance(out, list), "compress_documents 必须返回 list[Document]"
    assert len(out) <= len(docs), "重排不得凭空增加文档"
    assert all(isinstance(d, Document) for d in out)


def _check_llm(obj):
    assert isinstance(obj._llm_type, str) and obj._llm_type
    msg = obj.invoke("随便问问")
    assert isinstance(msg.content, str)
    chunks = list(obj.stream("随便问问"))
    assert chunks and all(chunk.content is not None for chunk in chunks), "必须支持流式"


def _check_tool(obj):
    assert obj.name and obj.description, "工具必须有名字与描述"
    schema = obj.args_schema
    assert schema is not None, "工具必须声明参数 schema"
    args = {}
    for fname, finfo in schema.model_fields.items():
        if finfo.is_required():
            args[fname] = "x" if finfo.annotation is not int else 1
    out = obj.invoke(args)
    assert out is not None, "按自己声明的 schema 必须能被调用"


def _check_memory(obj):
    obj.append("t-contract", "user", "你好")
    hist = obj.history("t-contract")
    assert isinstance(hist, list), "history 必须返回 list"
    for item in hist:
        assert len(item) == 2 and all(isinstance(x, str) for x in item), \
            "history 的每一项必须是 (role, content) 二元组"


CHECKS = {
    "memory": _check_memory,
    "knowledge_connector": _check_knowledge_connector,
    "splitter": _check_splitter,
    "embedder": _check_embedder,
    "retriever": _check_retriever,
    "reranker": _check_reranker,
    "llm": _check_llm,
    "tool": _check_tool,
}


@pytest.mark.parametrize("key", KEYS)
def test_every_extension_point_is_declared(key):
    ep = next(e for e in EXTENSION_POINTS if e.key == key)
    assert ep.layer and ep.base is not None
    assert ep.required_methods, f"{key} 必须声明 required_methods"


@pytest.mark.parametrize("key", KEYS)
def test_every_extension_point_has_at_least_two_implementations(key, tricky_registry):
    names = tricky_registry.names(key)
    assert len(names) >= 2, f"扩展点 {key} 只有 {names}；可替换性需要至少 2 个实现"


# 「默认 profile 下实现不足 2 个」的显式清单。
#
# 2026-10 更新：接入 openai（OpenAI 兼容协议）实现后，默认 profile 下每个扩展点
# 都已有 ≥2 个实现，所以这里是空的 —— 空着本身就是断言：谁把某个实现挪出默认
# profile，这条测试立刻失败，并逼你在下面写清原因。
DEFAULT_INCOMPLETE: dict[str, str] = {}


def test_default_profile_gaps_are_explicitly_tracked(registry):
    actual = {k: DEFAULT_INCOMPLETE.get(k, "") for k in KEYS if len(registry.names(k)) < 2}
    assert actual == DEFAULT_INCOMPLETE, (
        f"默认 profile 的实现数量发生变化。当前缺口：{actual}；"
        f"登记缺口：{DEFAULT_INCOMPLETE}"
    )


@pytest.mark.parametrize("key", KEYS)
def test_all_implementations_share_one_contract(key, tricky_registry, fake_provider):
    for name in tricky_registry.names(key):
        obj = build(key, name, tricky_registry, fake_provider)
        tricky_registry.check_contract(key, obj)     # isinstance + 方法齐备
        CHECKS[key](obj)                             # 行为契约
