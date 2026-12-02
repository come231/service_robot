"""模型接入配置的行为验证：优先级、打码、报错可操作性、切换写回、自检。

这些是「只给一个 key 就能切」这句话的可执行版本 —— 配置解析错了，
后面接真模型时最难查（表现是「答得不对」而不是「报错」）。
"""

from __future__ import annotations

import json
import os
import re
import time

import pytest

from cs_framework.config import (CONFIG_ENV, ModelConfig, collection_namespace,
                                 default_config_path, load_model_config, main, probe,
                                 set_active)
from cs_framework.errors import ModelConfigError, mask_secret
from tests.fake_provider import FakeProvider

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """配置解析会读环境变量，也会往 os.environ 注入 .env —— 每例前后还原。"""
    saved = dict(os.environ)
    for k in list(os.environ):
        if k.startswith("CS_MODEL_") or k.endswith("_API_KEY"):
            monkeypatch.delenv(k, raising=False)
    yield
    os.environ.clear()
    os.environ.update(saved)


def write_toml(tmp_path, text: str):
    p = tmp_path / "models.toml"
    p.write_text(text, encoding="utf-8")
    return p


TWO_PROVIDERS = """
[active]
llm = "alpha"
embedder = "beta"

[providers.alpha]
label = "阿尔法"
base_url = "https://alpha.example.com/v1"
api_key_env = "ALPHA_API_KEY"
llm_model = "alpha-chat"

[providers.beta]
label = "贝塔"
base_url = "https://beta.example.com/v1"
api_key_env = "BETA_API_KEY"
embed_model = "beta-embed"
embed_dim = 1024

[providers.local]
label = "本地"
base_url = "http://127.0.0.1:11434/v1"
api_key_env = ""
llm_model = "qwen2.5:7b"
embed_model = "bge-m3"
"""


# ── 仓库自带的配置本身要能解析 ──────────────────────────────────────────────
def test_shipped_config_parses_and_defaults_are_sane():
    """仓库自带的配置必须能解析，且默认值符合预期。

    read_env_files=False：**不读 backend/.env**，否则本机真 key 会进测试
    （测试不该依赖、也不该碰到真凭据）。
    """
    cfg = load_model_config(root=REPO, read_env_files=False)
    assert cfg.source and cfg.source.name == "models.toml"
    assert "deepseek" in cfg.providers and "qwen" in cfg.providers
    assert cfg.llm.provider == "deepseek"
    assert cfg.embedder.provider == "qwen", "向量默认走阿里云百炼（Qwen3-Embedding）"
    assert cfg.embedder.model == "text-embedding-v4"
    assert cfg.vectorstore.kind == "milvus", "默认接真实向量库 Milvus"
    assert cfg.vectorstore.collection == "kb"
    # 两个远程供应商都需要 key，所以「没配 key」时都应该如实报缺
    assert not cfg.llm.ready and not cfg.embedder.ready
    assert any("DEEPSEEK_API_KEY" in p and ".env" in p for p in cfg.llm.problems), \
        cfg.llm.problems
    assert any("DASHSCOPE_API_KEY" in p for p in cfg.embedder.problems), cfg.embedder.problems


def test_every_shipped_preset_has_a_complete_shape():
    from cs_framework.config import _read_toml

    data = _read_toml(load_model_config(root=REPO).source)
    for name, sec in data["providers"].items():
        assert sec.get("label"), f"{name} 缺 label"
        assert "api_key_env" in sec, f"{name} 缺 api_key_env（本地服务写空串）"
        if name == "custom":
            # custom 就是留给「不在预设列表里的服务」的模板：故意留空
            continue
        url = sec.get("base_url", "")
        assert url.startswith("http"), f"{name} 的 base_url 不是 http(s)：{url!r}"
        assert sec.get("llm_model") or sec.get("embed_model"), f"{name} 两个模型都没填"


# ── 优先级 ──────────────────────────────────────────────────────────────────
def test_env_overrides_config_field_by_field(tmp_path):
    p = write_toml(tmp_path, TWO_PROVIDERS)
    cfg = load_model_config(p, env={
        "ALPHA_API_KEY": "k-alpha-123456",
        "BETA_API_KEY": "k-beta-123456",
        "CS_MODEL_LLM_MODEL": "临时模型",
    }, read_env_files=False)
    assert cfg.llm.model == "临时模型"           # 角色级覆盖
    assert cfg.llm.base_url == "https://alpha.example.com/v1"   # 未覆盖的字段保持原样
    assert cfg.embedder.model == "beta-embed"


def test_env_can_switch_provider_without_touching_the_file(tmp_path):
    p = write_toml(tmp_path, TWO_PROVIDERS)
    cfg = load_model_config(p, env={"CS_MODEL_LLM_PROVIDER": "local",
                                    "CS_MODEL_EMBEDDER_PROVIDER": "local"},
                            read_env_files=False)
    assert cfg.llm.provider == "local" and cfg.llm.model == "qwen2.5:7b"
    assert cfg.llm.ready and cfg.embedder.ready, "本地供应商不该因为「没有 key」被判未就绪"


def test_explicit_api_key_env_wins_over_named_env(tmp_path):
    p = write_toml(tmp_path, TWO_PROVIDERS)
    cfg = load_model_config(p, env={"ALPHA_API_KEY": "named-1234567890",
                                    "CS_MODEL_LLM_API_KEY": "explicit-1234567890"},
                            read_env_files=False)
    assert cfg.llm.api_key == "explicit-1234567890"
    assert "CS_MODEL_LLM_API_KEY" in cfg.llm.key_source


def test_dotenv_is_loaded_but_never_overrides_real_env(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("# 注释\nALPHA_API_KEY=from-dotenv-123456\n"
                                   "BETA_API_KEY=from-dotenv-123456\n", encoding="utf-8")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "models.toml").write_text(TWO_PROVIDERS, encoding="utf-8")
    monkeypatch.setenv("ALPHA_API_KEY", "from-process-123456")

    cfg = load_model_config(root=tmp_path)
    assert cfg.llm.api_key == "from-process-123456", "已存在的环境变量必须赢过 .env"
    assert cfg.llm.key_source == "环境变量 ALPHA_API_KEY"
    assert cfg.embedder.api_key == "from-dotenv-123456"
    assert cfg.embedder.key_source.endswith(".env"), cfg.embedder.key_source


def test_config_path_can_be_pointed_by_env(tmp_path, monkeypatch):
    p = write_toml(tmp_path, TWO_PROVIDERS)
    monkeypatch.setenv(CONFIG_ENV, str(p))
    assert default_config_path() == p


# ── 报错必须可操作 ──────────────────────────────────────────────────────────
def test_unknown_provider_lists_what_is_available(tmp_path):
    p = write_toml(tmp_path, TWO_PROVIDERS.replace('llm = "alpha"', 'llm = "不存在的家"'))
    with pytest.raises(ModelConfigError) as ei:
        load_model_config(p, read_env_files=False)
    msg = str(ei.value)
    assert "不存在的家" in msg and "alpha" in msg and "local" in msg
    assert "config use" in msg, "报错要给出下一步动作"


def test_missing_config_file_is_reported_with_a_path(tmp_path):
    with pytest.raises(ModelConfigError) as ei:
        load_model_config(tmp_path / "nope.toml", read_env_files=False)
    assert "nope.toml" in str(ei.value)


def test_broken_toml_is_reported_not_crashed(tmp_path):
    p = write_toml(tmp_path, "[active\nllm = ")
    with pytest.raises(ModelConfigError) as ei:
        load_model_config(p, read_env_files=False)
    assert "解析失败" in str(ei.value)


def test_missing_providers_section_is_reported(tmp_path):
    p = write_toml(tmp_path, "[active]\nllm = \"a\"\n")
    with pytest.raises(ModelConfigError) as ei:
        load_model_config(p, read_env_files=False)
    assert "providers" in str(ei.value)


# ── 打码 ────────────────────────────────────────────────────────────────────
def test_describe_never_contains_the_raw_key(tmp_path):
    p = write_toml(tmp_path, TWO_PROVIDERS)
    cfg = load_model_config(p, env={"ALPHA_API_KEY": "sk-super-secret-value-9999",
                                    "BETA_API_KEY": "sk-another-secret-8888"},
                            read_env_files=False)
    blob = json.dumps(cfg.describe(), ensure_ascii=False)
    assert "super-secret" not in blob and "another-secret" not in blob
    assert "9999" in blob, "打码要保留尾 4 位，否则人无法核对是不是那把 key"
    assert mask_secret("") == "（未配置）"


def test_show_cli_does_not_print_the_key(tmp_path, capsys):
    p = write_toml(tmp_path, TWO_PROVIDERS)
    os.environ["ALPHA_API_KEY"] = "sk-super-secret-value-9999"
    assert main(["--config", str(p), "show"]) == 0
    out = capsys.readouterr().out
    assert "super-secret" not in out
    assert "阿尔法" in out and "未就绪" in out


def test_show_cli_survives_non_utf8_stdout(tmp_path, monkeypatch):
    """Windows GBK 控制台/管道下 `show` 必须仍能输出。

    回归：stdout 被重定向时 Python 按 locale（简体中文 Windows = gbk）编码，
    打印 ⚠/✅ 会抛 UnicodeEncodeError —— 用户看到 traceback，而不是「哪层没就绪」。
    """
    import io
    import sys as _sys

    p = write_toml(tmp_path, TWO_PROVIDERS)       # 没配 key → 一定会打印 ⚠
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="gbk", newline="")
    monkeypatch.setattr(_sys, "stdout", stream)

    assert main(["--config", str(p), "show"]) == 0
    stream.flush()
    out = raw.getvalue().decode("utf-8")
    assert "未就绪" in out and "⚠" in out


# ── 切换与写回 ──────────────────────────────────────────────────────────────
def test_use_switches_provider_and_stays_loadable(tmp_path):
    p = write_toml(tmp_path, "# 顶部注释\n" + TWO_PROVIDERS + "\n# 底部注释\n")
    set_active("llm", "local", p)
    text = p.read_text(encoding="utf-8")
    assert "# 顶部注释" in text and "# 底部注释" in text, "写回不得吃掉注释"
    cfg = load_model_config(p, read_env_files=False)
    assert cfg.llm.provider == "local"
    assert cfg.embedder.provider == "beta", "只改一个角色，另一个不受影响"


def test_use_is_idempotent(tmp_path):
    p = write_toml(tmp_path, TWO_PROVIDERS)
    set_active("embedder", "local", p)
    once = p.read_text(encoding="utf-8")
    set_active("embedder", "local", p)
    assert p.read_text(encoding="utf-8") == once


def test_use_on_file_without_active_section_appends_one(tmp_path):
    p = write_toml(tmp_path, "[providers.only]\nbase_url = \"http://x/v1\"\n"
                             "llm_model = \"m\"\n")
    set_active("llm", "only", p)
    cfg = load_model_config(p, read_env_files=False)
    assert cfg.llm.provider == "only"


def test_use_rejects_unknown_provider(tmp_path):
    p = write_toml(tmp_path, TWO_PROVIDERS)
    with pytest.raises(ModelConfigError):
        set_active("llm", "没有这家", p)


def test_use_cli_writes_and_reports(tmp_path, capsys):
    p = write_toml(tmp_path, TWO_PROVIDERS)
    assert main(["--config", str(p), "use", "llm", "local"]) == 0
    assert "已把" in capsys.readouterr().out
    assert load_model_config(p, read_env_files=False).llm.provider == "local"


def test_providers_cli_lists_presets(capsys):
    assert main(["providers"]) == 0
    out = capsys.readouterr().out
    assert "deepseek" in out and "ollama" in out


# ── 集合命名空间 ────────────────────────────────────────────────────────────
def test_namespace_is_safe_for_qdrant_and_distinguishes_models(tmp_path):
    p = write_toml(tmp_path, TWO_PROVIDERS)
    cfg = load_model_config(p, env={"BETA_API_KEY": "k-1234567890"}, read_env_files=False)
    ns = collection_namespace(cfg.embedder)
    # 只允许 [A-Za-z0-9_]：Milvus 的集合名不接受连字符（Qdrant 接受），按最严的来
    assert ns and re.fullmatch(r"[A-Za-z0-9_]+", ns), ns
    assert "-" not in ns and ns != ""
    renamed = load_model_config(p, env={"BETA_API_KEY": "k-1234567890",
                                        "CS_MODEL_EMBEDDER_MODEL": "BAAI/bge-m3"},
                                read_env_files=False)
    assert collection_namespace(renamed.embedder) != ns, "换模型必须换集合"


def test_namespace_from_the_real_defaults_is_milvus_legal():
    """按仓库默认配置（qwen/text-embedding-v4）算出来的集合名必须能被 Milvus 接受。

    这条是被真 Milvus 拒过的：`kb__qwen-text-embedding-v4-1024` 里的连字符不合法。
    """
    cfg = load_model_config(root=REPO, read_env_files=False)
    ns = collection_namespace(cfg.embedder)
    assert re.fullmatch(r"[A-Za-z0-9_]+", ns), f"{ns!r} 含非法字符"


# ── 真连自检 ────────────────────────────────────────────────────────────────
def test_probe_reports_success_with_latency(tmp_path):
    with FakeProvider() as fake:
        p = write_toml(tmp_path, f"""
[active]
llm = "fake"
embedder = "fake"

[providers.fake]
base_url = "{fake.base_url}"
api_key_env = "FAKE_API_KEY"
llm_model = "fake-model"
embed_model = "fake-embed"
""")
        cfg = load_model_config(p, env={"FAKE_API_KEY": "sk-test-secret-1234567890"},
                                read_env_files=False)
        assert cfg.ready_roles() == ["llm", "embedder"]
        chat = probe(cfg.llm)
        assert chat["ok"] and chat["reply"]
        assert isinstance(chat["latency_s"], float)
        emb = probe(cfg.embedder)
        assert emb["ok"] and emb["dim"] == 8


def test_probe_reports_failure_without_leaking_the_key(tmp_path):
    cfg_provider = """
[active]
llm = "dead"
embedder = "dead"

[providers.dead]
base_url = "http://127.0.0.1:9/v1"
api_key_env = "DEAD_API_KEY"
llm_model = "m"
embed_model = "m"
"""
    p = write_toml(tmp_path, cfg_provider)
    cfg = load_model_config(p, env={"DEAD_API_KEY": "sk-secret-dead-1234567890"},
                            read_env_files=False)
    res = probe(cfg.llm)
    assert res["ok"] is False and res["error"]
    assert "dead-1234567890" not in json.dumps(res, ensure_ascii=False)


def test_check_without_live_makes_no_network_call(tmp_path, capsys):
    with FakeProvider() as fake:
        p = write_toml(tmp_path, f"""
[active]
llm = "fake"
embedder = "fake"

[providers.fake]
base_url = "{fake.base_url}"
api_key_env = "FAKE_API_KEY"
llm_model = "fake-model"
embed_model = "fake-embed"
""")
        os.environ["FAKE_API_KEY"] = "sk-test-secret-1234567890"
        assert main(["--config", str(p), "check"]) == 0
        assert fake.requests == [], "没加 --live 就不该联网"
        assert "没有联网" in capsys.readouterr().out


def test_check_live_reports_ok_and_exit_code(tmp_path, capsys):
    with FakeProvider() as fake:
        p = write_toml(tmp_path, f"""
[active]
llm = "fake"
embedder = "fake"

[providers.fake]
base_url = "{fake.base_url}"
api_key_env = "FAKE_API_KEY"
llm_model = "fake-model"
embed_model = "fake-embed"
""")
        os.environ["FAKE_API_KEY"] = "sk-test-secret-1234567890"
        assert main(["--config", str(p), "check", "--live"]) == 0
        out = capsys.readouterr().out
        assert "✅" in out and "真连自检" in out
        assert "sk-test-secret" not in out
        assert len(fake.requests) == 2, fake.requests


def test_check_live_returns_nonzero_when_provider_is_broken(tmp_path, capsys):
    with FakeProvider(fail_chat=500) as fake:
        p = write_toml(tmp_path, f"""
[active]
llm = "fake"
embedder = "fake"

[providers.fake]
base_url = "{fake.base_url}"
api_key_env = "FAKE_API_KEY"
llm_model = "fake-model"
embed_model = "fake-embed"
""")
        os.environ["FAKE_API_KEY"] = "sk-test-secret-1234567890"
        assert main(["--config", str(p), "check", "--live"]) == 1
