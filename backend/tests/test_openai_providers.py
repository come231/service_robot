"""真实模型接入（OpenAI 兼容协议）的行为验证。

全部跑在**本地假上游**上：不需要网络、不需要真 key，但走的是真 HTTP + 真 SSE +
真 openai 客户端，所以协议细节（分帧、[DONE]、返回顺序、空串、上游 401 回显 key）
都会被真的覆盖到。
"""

from __future__ import annotations

import pytest
from qdrant_client import QdrantClient

from cs_framework.compat.lc import HumanMessage
from cs_framework.config import collection_namespace, load_model_config
from cs_framework.errors import MissingApiKey, ProviderError, mask_secret, redact
from cs_framework.impl.embedding_openai import OpenAIEmbeddings
from cs_framework.impl.llm_openai import OpenAIChatModel, to_openai_messages
from cs_framework.pipeline import PipelineConfig, RagPipeline
from cs_framework.profiles import build_stack
from tests.conftest import FIXTURE
from tests.fake_provider import REPLY, FakeProvider

KEY = "sk-test-secret-1234567890"


@pytest.fixture(scope="module")
def fake():
    with FakeProvider() as p:
        yield p


def chat_model(fake, **over):
    kw = dict(base_url=fake.base_url, api_key=KEY, model="fake-model")
    kw.update(over)
    return OpenAIChatModel(**kw)


def embed_model(fake, **over):
    kw = dict(base_url=fake.base_url, api_key=KEY, model="fake-embed")
    kw.update(over)
    return OpenAIEmbeddings(**kw)


# ── 消息转换 ────────────────────────────────────────────────────────────────
def test_message_conversion_maps_roles_and_flattens_content():
    from cs_framework.compat.lc import AIMessage, HumanMessage, SystemMessage

    msgs = to_openai_messages([SystemMessage(content="你是客服"),
                               HumanMessage(content="营业时间"),
                               AIMessage(content="9:00-21:00")])
    assert [m["role"] for m in msgs] == ["system", "user", "assistant"]
    assert msgs[1]["content"] == "营业时间"
    assert to_openai_messages("直接给字符串")[0]["role"] == "user"
    # 分片式 content（多模态/富文本）也必须拍平成文本
    assert to_openai_messages([HumanMessage(content=[{"type": "text", "text": "分段"}])])[0][
        "content"] == "分段"


# ── 生成 ────────────────────────────────────────────────────────────────────
def test_stream_assembles_chunks_and_tolerates_role_only_frames(fake):
    chunks = [c.content for c in chat_model(fake).stream("营业时间")]
    assert "".join(chunks) == REPLY, "首帧只有 role、尾帧只有 usage，都必须被跳过"
    assert len(chunks) > 1, "必须是真流式，而不是一次性返回"


def test_generate_returns_content_and_metadata(fake):
    msg = chat_model(fake).invoke("营业时间")
    assert msg.content == REPLY
    assert msg.response_metadata["finish_reason"] == "stop"


def test_reasoning_content_is_not_leaked_into_the_answer():
    """思维链（deepseek-reasoner 风格）不得混进回答正文。"""

    class _Delta:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    class _Choice:
        def __init__(self, delta):
            self.delta = delta

    class _Chunk:
        def __init__(self, delta):
            self.choices = [_Choice(delta)]

    class _Completions:
        @staticmethod
        def create(**kw):
            return [_Chunk(_Delta(reasoning_content="先想一下")),
                    _Chunk(_Delta(content="答案"))]

    class _Chat:
        completions = _Completions

    class _Client:
        chat = _Chat

    m = OpenAIChatModel(base_url="http://127.0.0.1:9/v1", model="m", api_key=KEY,
                        client=_Client())
    chunks = list(m.stream("问"))
    assert "".join(c.content for c in chunks) == "答案"
    assert any(c.additional_kwargs.get("reasoning_content") for c in chunks), \
        "推理内容应放进 additional_kwargs，而不是丢掉"


def test_missing_key_fails_fast_with_actionable_message(fake):
    with pytest.raises(MissingApiKey) as ei:
        OpenAIChatModel(base_url=fake.base_url, model="fake-model")
    assert ".env" in str(ei.value), "报错必须告诉人「去哪儿填什么」"


def test_local_provider_needs_no_key(fake):
    """本地服务（Ollama/LM Studio）没有 key 也应可用。"""
    m = OpenAIChatModel(base_url=fake.base_url, model="fake-model", requires_key=False)
    assert m.invoke("在吗").content == REPLY


def test_upstream_error_is_wrapped_and_the_api_key_is_redacted():
    with FakeProvider(fail_chat=401) as p:
        with pytest.raises(ProviderError) as ei:
            chat_model(p).invoke("x")
    assert ei.value.status == 401
    assert KEY not in str(ei.value), "上游 401 会回显 Authorization，绝不能原样带出去"
    assert "已脱敏" in str(ei.value)


def test_redact_covers_common_secret_shapes():
    assert "sk-abc" not in redact("token sk-abcdefghijklmnop")
    assert "abc12345" not in redact("Authorization: Bearer abc123456789")
    assert mask_secret("") == "（未配置）"
    assert mask_secret("sk-1234567890").endswith("7890")
    assert "sk-1" not in mask_secret("sk-1234567890")


# ── 向量 ────────────────────────────────────────────────────────────────────
def test_embed_documents_sorts_by_index_not_by_arrival_order(fake):
    """假上游故意倒序返回：不按 index 排就会「第 1 条文本拿到第 2 条的向量」。"""
    e = embed_model(fake)
    vecs = e.embed_documents(["你好", "退款"])
    assert vecs[0] == pytest.approx(fake.vector("你好"))
    assert vecs[1] == pytest.approx(fake.vector("退款"))


def test_embed_query_matches_document_vector_for_same_text(fake):
    e = embed_model(fake)
    q = e.embed_query("你好")
    assert q == pytest.approx(e.embed_documents(["你好"])[0])


def test_batching_splits_requests(fake):
    e = embed_model(fake, batch_size=2)
    before = len(fake.requests)
    vecs = e.embed_documents([f"文本{i}" for i in range(5)])
    assert len(vecs) == 5
    posts = fake.requests[before:]
    assert len(posts) == 3, "5 条按 batch_size=2 应切成 3 次请求"
    assert all(len(r["body"]["input"]) <= 2 for r in posts)


def test_blank_strings_are_replaced_before_leaving(fake):
    """空串上游会 400；这里必须由我们兜住。"""
    e = embed_model(fake)
    vecs = e.embed_documents(["", "   ", "正常"])
    assert len(vecs) == 3 and all(len(v) == 8 for v in vecs)


def test_dim_is_probed_once_and_cached(fake):
    e = embed_model(fake)
    before = len(fake.requests)
    assert e.dim == 8
    found = len(fake.requests) - before
    assert found == 1, "维度探测只应发生一次"
    e.embed_query("再问")
    assert len(fake.requests) - before - found == 1, "探到之后不得再探测"


def test_dim_change_is_rejected_loudly(fake):
    """声明 4 维、上游给 8 维：必须报错，而不是把错维度的向量写进集合。"""
    with pytest.raises(ProviderError) as ei:
        embed_model(fake, declared_dim=4).embed_documents(["a"])
    assert "维度" in str(ei.value)


def test_embed_upstream_error_is_wrapped_and_redacted():
    with FakeProvider(fail_embed=429) as p:
        with pytest.raises(ProviderError) as ei:
            embed_model(p).embed_documents(["a"])
    assert ei.value.status == 429
    assert KEY not in str(ei.value)


def test_embedder_can_be_built_without_a_key_for_local_service(fake):
    e = embed_model(fake, api_key="", requires_key=False)
    assert len(e.embed_query("在吗")) == 8


# ── 与骨架的装配 ────────────────────────────────────────────────────────────
def _config_for(tmp_path, fake, *, key: str | None = KEY, dim: int = 8):
    toml = tmp_path / "models.toml"
    toml.write_text(
        "[active]\nllm = \"fake\"\nembedder = \"fake\"\n\n"
        "[providers.fake]\n"
        "label = \"假上游\"\n"
        f"base_url = \"{fake.base_url}\"\n"
        "api_key_env = \"FAKE_API_KEY\"\n"
        "llm_model = \"fake-model\"\n"
        "embed_model = \"fake-embed\"\n"
        f"embed_dim = {dim}\n",
        encoding="utf-8",
    )
    env = {"FAKE_API_KEY": key} if key else {}
    return load_model_config(toml, env=env, read_env_files=False)


def test_stack_selects_real_impls_when_configured(tmp_path, fake):
    stack = build_stack(model_config=_config_for(tmp_path, fake))
    assert stack.config.llm == "openai" and stack.config.embedder == "openai"
    assert stack.warnings == [], stack.warnings
    assert stack.namespace, "换向量模型必须换集合名"
    assert KEY not in str(stack)


def test_stack_falls_back_to_placeholders_with_reasons(tmp_path, fake):
    stack = build_stack(model_config=_config_for(tmp_path, fake, key=None))
    assert stack.config.llm == "template", "没 key 时生成层退回占位"
    assert stack.config.embedder == "hash"
    joined = " ".join(stack.warnings)
    assert "FAKE_API_KEY" in joined and ".env" in joined, joined


def test_pipeline_end_to_end_on_real_impls(tmp_path, fake):
    """真·端到端：假上游提供向量与生成，走完 索引 → 召回 → prompt → 流式回答。"""
    client = QdrantClient(":memory:")
    stack = build_stack(model_config=_config_for(tmp_path, fake))
    pipeline = stack.pipeline(client=client)
    report = pipeline.index([str(FIXTURE)])
    assert report.chunks >= 1
    assert pipeline.retriever.collection_name == f"kb__{stack.namespace}"
    hits = pipeline.retrieve("营业时间")
    assert hits, "真实向量路径必须能召回"
    prompt = pipeline.build_prompt("营业时间", hits)
    text = "".join(c.content for c in
                   pipeline.llm.stream([HumanMessage(content=prompt)]))
    assert text == REPLY
    assert "<context>" in prompt, "prompt 必须仍然带上下文块（占位实现的解析口味不变）"


def test_local_service_that_is_down_degrades_at_assembly_time(tmp_path):
    """本机服务没起来时，必须在**装配期**就说清楚，而不是等第一条用户消息才炸。"""
    toml = tmp_path / "models.toml"
    toml.write_text('[active]\nllm = "local"\nembedder = "local"\n\n'
                    '[providers.local]\n'
                    'base_url = "http://127.0.0.1:9/v1"\n'
                    'api_key_env = ""\n'
                    'llm_model = "m"\nembed_model = "m"\n', encoding="utf-8")
    cfg = load_model_config(toml, read_env_files=False)
    assert cfg.llm.ready, "配置本身是完整的（本地服务不需要 key）"

    degraded = build_stack(model_config=cfg)
    assert degraded.config.llm == "template" and degraded.config.embedder == "hash"
    assert any("本地服务不可达" in w for w in degraded.warnings), degraded.warnings
    assert any("ollama serve" in w for w in degraded.warnings), "告警要给出下一步动作"

    # 离线环境/测试里可以关掉探活
    forced = build_stack(model_config=cfg, probe_local_services=False)
    assert forced.config.llm == "openai" and forced.config.embedder == "openai"


def test_switching_embedder_changes_the_collection_name(tmp_path):
    """同一份知识库、两个不同供应商：集合名必须不同（否则会静默串味）。"""
    other = FakeProvider(dim=16)
    with other:
        toml = tmp_path / "models.toml"
        toml.write_text("[active]\nllm = \"a\"\nembedder = \"a\"\n\n"
                        "[providers.a]\n"
                        f"base_url = \"{other.base_url}\"\napi_key_env = \"K\"\n"
                        "llm_model = \"m-a\"\nembed_model = \"m-a\"\nembed_dim = 8\n\n"
                        "[providers.b]\n"
                        f"base_url = \"{other.base_url}\"\napi_key_env = \"K\"\n"
                        "llm_model = \"m-b\"\nembed_model = \"m-b\"\nembed_dim = 16\n",
                        encoding="utf-8")
        cfg_a = load_model_config(toml, env={"K": KEY}, read_env_files=False)
        assert collection_namespace(cfg_a.embedder) != collection_namespace(
            load_model_config(toml, env={"K": KEY, "CS_MODEL_EMBEDDER_PROVIDER": "b"},
                              read_env_files=False).embedder)
