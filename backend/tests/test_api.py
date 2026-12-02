"""HTTP + SSE 契约（前后端唯一的耦合点）。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from cs_framework.api.app import build_app
from cs_framework.api.events import ALL_EVENTS
from tests.conftest import FIXTURE


def parse_sse(text: str) -> list[tuple[str, dict]]:
    out = []
    event = None
    for line in text.splitlines():
        if line.startswith("event:"):
            event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            raw = line.split(":", 1)[1].strip()
            out.append((event, json.loads(raw) if raw else {}))
    return out


def _offline_model_config():
    """按「没配 key」解析项目配置，不受开发机 .env / 进程环境影响。

    回归：本机一旦填了真 key，`ready` 变成 True，下面两个「如实报告未就绪」的
    用例就会红 —— 测试结果不该取决于跑测试的人有没有买 key。
    """
    from cs_framework.config import load_model_config

    base = load_model_config(read_env_files=False)
    blank = {name: "" for name in (base.llm.api_key_env, base.embedder.api_key_env,
                                   "CS_MODEL_LLM_API_KEY", "CS_MODEL_EMBEDDER_API_KEY")
             if name}
    return load_model_config(env=blank, read_env_files=False)


@pytest.fixture
def app_with_kb(tmp_path):
    # 单元测试要两件「不去碰外部世界」的保证：
    #   vectorstore_kind="qdrant" → 用注入的内存 client，不连 Docker；
    #   force_placeholders=True   → 不读真 key、不真调模型（否则跑测试会真花钱、还依赖网络）
    return build_app(kb_path=str(FIXTURE), checkpointer_kind="memory",
                     vectorstore_kind="qdrant", force_placeholders=True,
                     model_config=_offline_model_config())


@pytest.fixture
def app_empty_kb(tmp_path):
    return build_app(kb_path=str(tmp_path / "does-not-exist"), checkpointer_kind="memory",
                     vectorstore_kind="qdrant", force_placeholders=True,
                     model_config=_offline_model_config())


def test_health_reports_extension_counts(app_with_kb):
    """health 只负责如实报数；「每点 ≥2 实现」的硬约束由 contract 测试把关。

    2026-10 起 embedder/llm 各有真实模型实现（openai 协议），
    所以这里断言 ≥2；「默认 profile 无缺口」由
    test_extension_points.DEFAULT_INCOMPLETE 为空来把关。
    """
    from cs_framework.interfaces.ports import EXTENSION_POINTS

    with TestClient(app_with_kb) as c:
        r = c.get("/api/health")
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True
        counts = body["extensions"]
        assert set(counts) == {ep.key for ep in EXTENSION_POINTS}, "health 必须如实覆盖所有扩展点"
        assert all(v >= 2 for v in counts.values()), counts
        assert body["models"]["llm"]["ready"] is False, "测试环境没有真 key，应如实报未就绪"


def test_config_endpoint_is_honest_about_placeholders(app_with_kb):
    """/api/config 必须让人一眼看出「现在跑的是真模型还是占位 / 数据进了哪个库」。"""
    with TestClient(app_with_kb) as c:
        cfg = c.get("/api/config").json()
        assert cfg["pipeline"]["llm"] in {"template", "echo", "openai"}
        assert cfg["pipeline"]["vectorstore"] == "qdrant"
        assert cfg["store"]["kind"] == "qdrant"
        active = cfg["active"]
        assert active and active["active"]["llm"]["provider"]
        assert active["vectorstore"]["kind"] == "milvus", "配置里写的是 Milvus，应如实转述"
        assert cfg["warnings"], "没配 key 时必须给出告警，不能静默"
        assert any(".env" in w for w in cfg["warnings"]), cfg["warnings"]


def test_config_endpoint_masks_secrets(app_with_kb):
    """打码必须是**遮蔽**而不是「换个前缀」：真 key 的完整值绝不能出现在响应里。"""
    from cs_framework.errors import mask_secret

    with TestClient(app_with_kb) as c:
        blob = json.dumps(c.get("/api/config").json(), ensure_ascii=False)
    cfg = app_with_kb.state.model_config
    real_keys = [cfg.by_role(role).api_key for role in ("llm", "embedder")
                 if cfg.by_role(role).api_key]
    for key in real_keys:
        assert key not in blob, "完整 key 不得出现在 /api/config"
        assert mask_secret(key) in blob or "…" in blob, "应显示打码形态"


def test_real_model_stack_serves_a_streamed_answer(tmp_path):
    """真·端到端：配置指向假上游 → 后端用 openai 实现 → SSE 吐出假模型的回答。"""
    from cs_framework.config import load_model_config
    from tests.fake_provider import REPLY, FakeProvider

    with FakeProvider() as fake:
        toml = tmp_path / "models.toml"
        toml.write_text("[active]\nllm = \"fake\"\nembedder = \"fake\"\n\n"
                        "[providers.fake]\n"
                        f"base_url = \"{fake.base_url}\"\n"
                        "api_key_env = \"FAKE_API_KEY\"\n"
                        "llm_model = \"fake-model\"\n"
                        "embed_model = \"fake-embed\"\n"
                        "embed_dim = 8\n", encoding="utf-8")
        cfg = load_model_config(toml, env={"FAKE_API_KEY": "sk-test-secret-1234567890"},
                                read_env_files=False)
        app = build_app(kb_path=str(FIXTURE), checkpointer_kind="memory", model_config=cfg)
        with TestClient(app) as c:
            assert c.get("/api/health").json()["models"]["llm"]["ready"] is True
            r = c.post("/api/chat", json={"message": "营业时间是几点"})
            frames = parse_sse(r.text)
        names = [e for e, _ in frames]
        assert "token" in names and names[-1] == "done", names
        text = "".join(d.get("text", "") for e, d in frames if e == "token")
        assert text == REPLY, text
        done = next(d for e, d in frames if e == "done")
        assert done["stage"] == "answered" and done["citations"]


def test_extensions_endpoint_is_self_describing(app_with_kb):
    with TestClient(app_with_kb) as c:
        eps = c.get("/api/extensions").json()["extension_points"]
        keys = {e["key"] for e in eps}
        assert {"knowledge_connector", "splitter", "embedder", "retriever",
                "reranker", "llm"} <= keys
        for e in eps:
            assert e["implementations"], f"{e['key']} 没有实现"


def test_empty_knowledge_base_yields_refusal(app_empty_kb):
    with TestClient(app_empty_kb) as c:
        r = c.post("/api/chat", json={"message": "营业时间是几点"})
        assert r.status_code == 200
        frames = parse_sse(r.text)
        names = [e for e, _ in frames]
        assert "refusal" in names, f"空索引必须走拒答，实际事件：{names}"
        payload = next(d for e, d in frames if e == "refusal")
        assert payload["reason"] == "no_hit"
        assert payload["detail"]


class _FailingStreamLLM:
    """流式生成段抛错的 LLM 桩：先吐 `after` 个 token，再抛指定异常。"""

    def __init__(self, exc: BaseException, *, after: int = 0):
        self.exc = exc
        self.after = after

    def stream(self, messages):
        for _ in range(self.after):
            yield SimpleNamespace(content="半句")
        raise self.exc


def test_stream_timeout_degrades_to_refusal(app_with_kb):
    """H6：模型超时且尚未吐字 → 受控拒答，HTTP 200，不返回 500/断流。"""
    app_with_kb.state.pipeline.llm = _FailingStreamLLM(TimeoutError("模拟上游超时"))
    with TestClient(app_with_kb) as c:
        r = c.post("/api/chat", json={"message": "营业时间是几点", "thread_id": "T-timeout"})
        assert r.status_code == 200
        frames = parse_sse(r.text)

    names = [e for e, _ in frames]
    assert names[-1] == "done" and "error" not in names, names
    refusal = next(d for e, d in frames if e == "refusal")
    assert refusal["reason"] == "model_unavailable"
    assert "TimeoutError" in refusal["detail"]
    done = next(d for e, d in frames if e == "done")
    assert done["stage"] == "refused"


def test_stream_failure_after_tokens_is_controlled_error(app_with_kb):
    """已经吐字后再失败，不能事后伪装成拒答；发受控 error 帧并正常收尾。"""
    app_with_kb.state.pipeline.llm = _FailingStreamLLM(
        RuntimeError("429 Too Many Requests"), after=1)
    with TestClient(app_with_kb) as c:
        r = c.post("/api/chat", json={"message": "营业时间是几点", "thread_id": "T-mid"})
        assert r.status_code == 200
        frames = parse_sse(r.text)

    names = [e for e, _ in frames]
    assert "token" in names and "error" in names and names[-1] == "done", names
    done = next(d for e, d in frames if e == "done")
    assert done["stage"] == "error"


def test_answered_flow_streams_tokens_then_done(app_with_kb):
    with TestClient(app_with_kb) as c:
        r = c.post("/api/chat", json={"message": "营业时间是几点"})
        frames = parse_sse(r.text)
        names = [e for e, _ in frames]
        assert "token" in names, f"应流式吐 token，实际：{names}"
        assert names[-1] == "done"
        text = "".join(d.get("text", "") for e, d in frames if e == "token")
        assert "9:00" in text or "营业" in text
        done = next(d for e, d in frames if e == "done")
        assert done["stage"] == "answered" and done["citations"]


def test_handoff_takes_priority_over_refusal(app_empty_kb):
    """用户明确要求人工时，即使知识库为空也必须转人工 —— 路由优先级回归测试。"""
    with TestClient(app_empty_kb) as c:
        r = c.post("/api/chat", json={"message": "我要转人工"})
        frames = parse_sse(r.text)
        names = [e for e, _ in frames]
        assert "handoff" in names and "refusal" not in names, names
        ho = next(d for e, d in frames if e == "handoff")
        assert "人工" in ho["reason"]
        assert "pack" in ho and "hits" in ho["pack"], "交接包必须带上上下文"


def test_handoff_can_be_resumed(app_empty_kb):
    with TestClient(app_empty_kb) as c:
        r = c.post("/api/chat", json={"message": "转人工", "thread_id": "T1"})
        frames = parse_sse(r.text)
        assert any(e == "handoff" for e, _ in frames)
        rr = c.post("/api/handoff/resume", json={"thread_id": "T1", "reply": "已接入人工"})
        assert rr.status_code == 200 and rr.json()["ok"] is True


def test_thread_id_is_returned_for_continuity(app_with_kb):
    with TestClient(app_with_kb) as c:
        r = c.post("/api/chat", json={"message": "营业时间"})
        frames = parse_sse(r.text)
        tid = frames[0][1]["thread_id"]
        assert tid, "必须回传 thread_id，否则前端无法续话"
        r2 = c.post("/api/chat", json={"message": "退款怎么弄", "thread_id": tid})
        assert r2.status_code == 200


def test_empty_message_is_400(app_with_kb):
    with TestClient(app_with_kb) as c:
        assert c.post("/api/chat", json={"message": "   "}).status_code == 400


def test_all_emitted_events_are_in_the_declared_contract(app_with_kb, app_empty_kb):
    seen = set()
    for app in (app_with_kb, app_empty_kb):
        with TestClient(app) as c:
            for msg in ("营业时间", "转人工"):
                r = c.post("/api/chat", json={"message": msg})
                seen |= {e for e, _ in parse_sse(r.text)}
    assert seen <= set(ALL_EVENTS), f"发出了未声明的事件：{seen - set(ALL_EVENTS)}"
