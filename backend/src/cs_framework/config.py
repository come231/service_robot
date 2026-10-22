"""模型接入配置：一份配置 + 一个 key，任意 OpenAI 兼容厂商自由切换。

设计（对应《v3》§4.5 前置要求与 §2.3 可替换性）：

  * **只认协议，不认厂商**。生成与向量两层都用 OpenAI 兼容接口，
    所以「换供应商」= 改 `backend/config/models.toml` 里的 base_url + 模型名，
    「上生产」= 往 `backend/.env` 填一个 key。骨架代码一行不动。
  * **生成与向量分开选**。现实里很多厂商只提供其中一种
    （DeepSeek 有对话无 embedding；bge-m3 只有本地或少数云），
    所以两个角色各有独立的 provider，而不是绑成一家。
  * **没配就退回占位实现**，服务照样起、对话照样通 —— 但会明确告警，
    绝不让「占位当真实」静默发生（占位实现本身也一直标着 note）。

优先级（从高到低，逐字段独立生效）：

    1. 进程环境变量 CS_MODEL_<ROLE>_*（BASE_URL / API_KEY / MODEL / DIM / PROVIDER）
    2. `backend/.env` 或仓库根 `.env` 里定义的变量（不覆盖已有环境变量）
    3. `config/models.toml` 里选中的 provider 段
    4. 代码默认值

命令行：

    python -m cs_framework.config show         # 当前生效（key 打码）
    python -m cs_framework.config providers    # 所有预设
    python -m cs_framework.config use llm qwen # 切换并写回配置文件
    python -m cs_framework.config check --live # 真连一次，验 key 与模型名
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .errors import MissingApiKey, ModelConfigError, mask_secret, redact

CONFIG_ENV = "CS_MODEL_CONFIG"
ENV_PREFIX = "CS_MODEL_"
ROLES = ("llm", "embedder")
ROLE_CN = {"llm": "生成", "embedder": "向量"}
# 配置段里「该角色的模型名」用的键名不同：llm → llm_model，embedder → embed_model
MODEL_KEY = {"llm": "llm_model", "embedder": "embed_model"}
DEFAULT_ACTIVE = {"llm": "deepseek", "embedder": "ollama"}
DEFAULT_TIMEOUT_S = 30.0
DEFAULT_MAX_RETRIES = 2


# ── 路径解析 ────────────────────────────────────────────────────────────────
def find_root(start: Path | str | None = None) -> Path:
    """定位仓库根：向上找带 `pyproject.toml`（name = cs-framework）的目录。

    找不到就退回本文件的固定位置（src/cs_framework/config.py → 上三层）。
    """
    cur = Path(start or Path.cwd()).expanduser().resolve()
    for cand in (cur, *cur.parents):
        py = cand / "pyproject.toml"
        if py.is_file():
            try:
                if "cs-framework" in py.read_text(encoding="utf-8", errors="ignore"):
                    return cand
            except OSError:
                pass
        if (cand / "backend" / "pyproject.toml").is_file():
            return cand
    return Path(__file__).resolve().parents[3]


def default_config_path(root: Path | str | None = None) -> Path:
    env = os.environ.get(CONFIG_ENV)
    if env:
        return Path(env).expanduser()
    root = Path(root).expanduser() if root else find_root()
    candidates = (
        root / "config" / "models.toml",
        root / "backend" / "config" / "models.toml",
        root / "models.toml",
    )
    for c in candidates:
        if c.is_file():
            return c
    return candidates[0]


def _parse_dotenv(path: Path) -> dict[str, str]:
    """极简 .env 解析：KEY=VALUE、支持引号与 # 注释、支持 `export `。"""
    out: dict[str, str] = {}
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        if key:
            out[key] = val
    return out


def load_env_files(root: Path | str | None = None, *, env: Mapping[str, str] | None = None
                   ) -> dict[str, str]:
    """加载 .env 到进程环境（**不覆盖**已存在的变量），返回「本次真正注入」的 key → 文件。

    不覆盖是刻意的：命令行临时 `CS_MODEL_LLM_MODEL=xxx python ...` 必须赢过 .env。
    返回值只含真正从 .env 生效的键 —— 否则诊断信息会谎报 key 的来源。
    """
    root = Path(root).expanduser() if root else find_root()
    environ = os.environ if env is None else env
    sources: dict[str, str] = {}
    for cand in (root / ".env", root / "backend" / ".env"):
        if not cand.is_file():
            continue
        for k, v in _parse_dotenv(cand).items():
            if k not in environ:
                environ[k] = v           # 只在真的没设过时注入
                sources[k] = str(cand)
    return sources


# ── 数据结构 ────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class ProviderSettings:
    """一个角色（生成 / 向量）解析后的最终设置。api_key 只活在内存里。"""

    role: str
    provider: str
    label: str = ""
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    api_key_env: str = ""
    key_source: str = ""
    dim: int = 0
    timeout_s: float = DEFAULT_TIMEOUT_S
    max_retries: int = DEFAULT_MAX_RETRIES
    extra_headers: dict[str, str] = field(default_factory=dict)
    note: str = ""
    problems: tuple[str, ...] = ()

    def __repr__(self) -> str:
        """**故意覆盖 dataclass 的默认 repr**：key 不得因为一次 print/日志泄漏。

        需要真实值请用属性；需要给人看请用 masked()。
        """
        inner = ", ".join(f"{k}={v!r}" for k, v in self.masked().items() if k != "problems")
        return f"ProviderSettings({inner})"

    @property
    def requires_key(self) -> bool:
        return bool(self.api_key_env) or bool(self.api_key)

    @property
    def ready(self) -> bool:
        """能不能真的用起来。缺任何一项都算未就绪，并给出可执行的原因。"""
        return not self.problems

    def masked(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "role_cn": ROLE_CN.get(self.role, self.role),
            "provider": self.provider,
            "label": self.label,
            "base_url": self.base_url,
            "model": self.model,
            "api_key": mask_secret(self.api_key),
            "api_key_env": self.api_key_env,
            "key_source": self.key_source,
            "dim": self.dim or None,
            "timeout_s": self.timeout_s,
            "max_retries": self.max_retries,
            "ready": self.ready,
            "problems": list(self.problems),
        }

    def factory_kwargs(self) -> dict[str, Any]:
        """给扩展点工厂用的参数（key 会被传下去，但绝不打印/记录）。"""
        kwargs: dict[str, Any] = {
            "base_url": self.base_url,
            "api_key": self.api_key,
            "model": self.model,
            "requires_key": self.requires_key,
            "timeout_s": self.timeout_s,
            "max_retries": self.max_retries,
        }
        if self.extra_headers:
            kwargs["extra_headers"] = dict(self.extra_headers)
        if self.role == "embedder" and self.dim:
            kwargs["declared_dim"] = self.dim
        return kwargs


@dataclass(frozen=True)
class VectorStoreSettings:
    """向量库配置（Milvus / Qdrant / 内存）。与模型供应商同一份文件、同一套优先级。

    为什么它也要「就绪判定」：向量库与模型不同 —— 它不是可以随便换掉的可选项，
    数据存在哪里是**有后果**的。所以默认 `on_unreachable = "fail"`：
    配了 Milvus 却连不上时直接启动失败并说明怎么修，而不是悄悄换成内存库让人以为数据进了 Milvus。
    """

    kind: str = "qdrant"
    collection: str = "kb"
    milvus_uri: str = "http://127.0.0.1:19530"
    milvus_token: str = ""
    qdrant_url: str = ""
    qdrant_path: str = ""
    timeout_s: float = 10.0
    on_unreachable: str = "fail"          # fail | memory
    problems: tuple[str, ...] = ()

    @property
    def ready(self) -> bool:
        return not self.problems

    @property
    def endpoint(self) -> str:
        if self.kind == "milvus":
            return self.milvus_uri
        if self.kind == "qdrant" and self.qdrant_url:
            return self.qdrant_url
        return ""

    def masked(self) -> dict:
        return {
            "kind": self.kind,
            "collection": self.collection,
            "endpoint": self.endpoint or "（进程内）",
            "milvus_token": mask_secret(self.milvus_token),
            "qdrant_path": self.qdrant_path or None,
            "timeout_s": self.timeout_s,
            "on_unreachable": self.on_unreachable,
            "ready": self.ready,
            "problems": list(self.problems),
        }

    def factory_kwargs(self, *, dim: int = 0) -> dict[str, Any]:
        """给 vectorstore 扩展点工厂的参数。不同后端的参数名不同，按 kind 裁剪。"""
        if self.kind == "milvus":
            kw: dict[str, Any] = {"uri": self.milvus_uri, "token": self.milvus_token,
                                  "timeout_s": self.timeout_s}
        elif self.kind == "qdrant":
            kw = {"url": self.qdrant_url, "path": self.qdrant_path}
        else:
            kw = {}
        kw["collection"] = self.collection
        if dim:
            kw["dim"] = dim
        return kw


@dataclass(frozen=True)
class RagSettings:
    """RAG 管线参数（拒答阈值、召回/重排条数）。与模型/向量库供应商无关。"""

    min_score: float | None = None      # None = 不做分数判定
    top_k: int = 5
    rerank_k: int = 3


def _load_rag(data: dict[str, Any], environ: Mapping[str, str]) -> RagSettings:
    """解析 [rag] 段。不存在或解析失败时返回默认值，不阻塞启动。"""
    sec = dict(data.get("rag") or {})
    min_score_raw = (environ.get("CS_RAG_MIN_SCORE")
                     or str(sec.get("min_score") or "")).strip()
    min_score: float | None = None
    if min_score_raw:
        try:
            min_score = float(min_score_raw)
        except ValueError:
            pass  # 非法值当 None
    return RagSettings(
        min_score=min_score,
        top_k=int(environ.get("CS_RAG_TOP_K") or sec.get("top_k") or 5),
        rerank_k=int(environ.get("CS_RAG_RERANK_K") or sec.get("rerank_k") or 3),
    )


VECTORSTORE_KINDS = ("milvus", "qdrant", "memory")


def _load_vectorstore(data: dict[str, Any], environ: Mapping[str, str],
                      where: Path) -> VectorStoreSettings:
    sec = dict(data.get("vectorstore") or {})
    kind = (environ.get("CS_VECTORSTORE_KIND") or str(sec.get("kind") or "qdrant")).lower()
    if kind not in VECTORSTORE_KINDS:
        raise ModelConfigError(
            f"未知的向量库后端 {kind!r}（{where} 的 [vectorstore].kind）。"
            f"可用：{list(VECTORSTORE_KINDS)}　或设 CS_VECTORSTORE_KIND"
        )
    problems: list[str] = []
    on_unreachable = (environ.get("CS_VECTORSTORE_ON_UNREACHABLE")
                      or str(sec.get("on_unreachable") or "fail")).lower()
    if on_unreachable not in ("fail", "memory"):
        problems.append(f"on_unreachable 只能是 fail 或 memory，收到 {on_unreachable!r}")
    milvus_uri = (environ.get("CS_VECTORSTORE_MILVUS_URI")
                  or str(sec.get("milvus_uri") or "")).rstrip("/")
    if kind == "milvus" and not milvus_uri.startswith("http"):
        problems.append(f"Milvus 的 uri 不合法：{milvus_uri!r}"
                        f"（应在 {where} 的 [vectorstore].milvus_uri 填 http://主机:19530）")
    return VectorStoreSettings(
        kind=kind,
        collection=str(environ.get("CS_VECTORSTORE_COLLECTION")
                       or sec.get("collection") or "kb"),
        milvus_uri=milvus_uri or "http://127.0.0.1:19530",
        milvus_token=str(environ.get("CS_VECTORSTORE_MILVUS_TOKEN")
                         or sec.get("milvus_token") or ""),
        qdrant_url=str(environ.get("CS_VECTORSTORE_QDRANT_URL")
                       or sec.get("qdrant_url") or ""),
        qdrant_path=str(environ.get("CS_VECTORSTORE_QDRANT_PATH")
                        or sec.get("qdrant_path") or ""),
        timeout_s=float(environ.get("CS_VECTORSTORE_TIMEOUT_S")
                        or sec.get("timeout_s") or 10.0),
        on_unreachable=on_unreachable,
        problems=tuple(problems),
    )


@dataclass(frozen=True)
class ModelConfig:
    llm: ProviderSettings
    embedder: ProviderSettings
    vectorstore: VectorStoreSettings = field(default_factory=VectorStoreSettings)
    rag: RagSettings = field(default_factory=RagSettings)
    source: Path | None = None
    providers: tuple[str, ...] = ()

    def by_role(self, role: str) -> ProviderSettings:
        if role == "llm":
            return self.llm
        if role == "embedder":
            return self.embedder
        raise ModelConfigError(f"未知角色 {role!r}，可选：{list(ROLES)}")

    def ready_roles(self) -> list[str]:
        return [r for r in ROLES if self.by_role(r).ready]

    def missing(self) -> list[str]:
        out = [f"{ROLE_CN.get(r, r)}：{p}" for r in ROLES
               for p in self.by_role(r).problems]
        out += [f"向量库：{p}" for p in self.vectorstore.problems]
        return out

    def describe(self) -> dict[str, Any]:
        return {
            "source": str(self.source) if self.source else None,
            "ready_roles": self.ready_roles(),
            "missing": self.missing(),
            "providers": list(self.providers),
            "active": {r: self.by_role(r).masked() for r in ROLES},
            "vectorstore": self.vectorstore.masked(),
            "rag": {"min_score": self.rag.min_score,
                    "top_k": self.rag.top_k,
                    "rerank_k": self.rag.rerank_k},
        }


# ── 解析 ────────────────────────────────────────────────────────────────────
def _read_toml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ModelConfigError(
            f"配置文件不存在：{path}\n"
            f"可从模板复制：{path.parent / 'models.toml'}（或设 {CONFIG_ENV} 指向别处）"
        )
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ModelConfigError(f"配置文件解析失败：{path} → {e}") from e
    if "providers" not in data:
        raise ModelConfigError(f"配置文件缺少 [providers.*] 段：{path}")
    return data


def _merge_env(env: Mapping[str, str], role: str, section: dict[str, Any],
               sources: Mapping[str, str], where: Path) -> dict[str, Any]:
    up = role.upper()
    model_key = MODEL_KEY[role]          # llm → llm_model；embedder → embed_model
    out = {
        "base_url": str(section.get("base_url") or ""),
        "model": str(section.get(model_key) or ""),
        "dim": int(section.get("embed_dim") or 0),
        "api_key_env": str(section.get("api_key_env") or ""),
        "label": str(section.get("label") or ""),
        "note": str(section.get("note") or ""),
        "timeout_s": float(section.get("timeout_s") or DEFAULT_TIMEOUT_S),
        "max_retries": int(section.get("max_retries") or DEFAULT_MAX_RETRIES),
        "extra_headers": dict(section.get("extra_headers") or {}),
    }

    def env_get(name: str) -> str | None:
        v = env.get(name)
        return v if v not in (None, "") else None

    if (v := env_get(f"{ENV_PREFIX}{up}_BASE_URL")):
        out["base_url"] = v
    if (v := env_get(f"{ENV_PREFIX}{up}_MODEL")):
        out["model"] = v
    if (v := env_get(f"{ENV_PREFIX}{up}_DIM")):
        out["dim"] = int(v)
    if (v := env_get(f"{ENV_PREFIX}{up}_API_KEY_ENV")):
        out["api_key_env"] = v
    if (v := env_get(f"{ENV_PREFIX}{up}_TIMEOUT_S")):
        out["timeout_s"] = float(v)

    # key：先看角色级显式覆盖，再按 api_key_env 指名的变量取
    api_key, key_source = "", ""
    if (v := env_get(f"{ENV_PREFIX}{up}_API_KEY")):
        api_key, key_source = v, f"环境变量 {ENV_PREFIX}{up}_API_KEY"
    elif out["api_key_env"] and (v := env_get(out["api_key_env"])):
        api_key = v
        src_file = sources.get(out["api_key_env"])
        key_source = f"{src_file}" if src_file else f"环境变量 {out['api_key_env']}"

    out["api_key"], out["key_source"] = api_key, key_source
    return out


def _problems_for(role: str, prov: str, merged: Mapping[str, Any], where: Path) -> tuple[str, ...]:
    """未就绪的原因 —— 每条都必须是「照着做就能解决」的句子。"""
    p: list[str] = []
    model_key = MODEL_KEY[role]
    if not merged["base_url"]:
        p.append(f"preset {prov!r} 里 base_url 为空"
                 f"（在 {where} 填上，或设 {ENV_PREFIX}{role.upper()}_BASE_URL）")
    elif not re.match(r"^https?://", str(merged["base_url"])):
        p.append(f"base_url 不是 http(s) 地址：{merged['base_url']!r}")
    if not merged["model"]:
        p.append(f"没有模型名（在 {where} 的 {prov}.{model_key} 填，"
                 f"或设 {ENV_PREFIX}{role.upper()}_MODEL）")
    if merged["api_key_env"] and not merged["api_key"]:
        p.append(f"缺少 API key：把 key 填进 backend/.env 的 {merged['api_key_env']}=… "
                 f"（或设环境变量 {ENV_PREFIX}{role.upper()}_API_KEY）")
    # 向量维度不算问题：留空时由首次调用自动探测（见 impl/embedding_openai.py）
    return tuple(p)


def load_model_config(path: Path | None = None, *,
                      env: Mapping[str, str] | None = None,
                      root: Path | None = None,
                      read_env_files: bool = True) -> ModelConfig:
    """解析当前生效的模型配置（`describe()` 是打码后的可打印形态）。"""
    results = load_env_files(root) if read_env_files else {}
    environ: dict[str, str] = dict(os.environ)
    if env is not None:
        environ.update(env)          # 显式传入的环境变量优先于 .env 与进程环境
    sources = results

    where = path or default_config_path(root)
    data = _read_toml(where)
    providers: dict[str, Any] = data.get("providers") or {}
    active: dict[str, Any] = data.get("active") or {}

    resolved: dict[str, ProviderSettings] = {}
    for role in ROLES:
        up = role.upper()
        chosen = (environ.get(f"{ENV_PREFIX}{up}_PROVIDER")
                  or str(active.get(role) or DEFAULT_ACTIVE[role]))
        if chosen not in providers:
            raise ModelConfigError(
                f"未知的 {ROLE_CN[role]}供应商 {chosen!r}。{where} 里可用的有："
                f"{sorted(providers)}\n"
                f"（也可以设 {ENV_PREFIX}{up}_PROVIDER 指定，或 `config use {role} <名称>`）"
            )
        merged = _merge_env(environ, role, providers[chosen] or {}, sources, where)
        resolved[role] = ProviderSettings(
            role=role, provider=chosen,
            label=merged["label"] or chosen,
            base_url=merged["base_url"].rstrip("/"),
            model=merged["model"],
            api_key=merged["api_key"],
            api_key_env=merged["api_key_env"],
            key_source=merged["key_source"],
            dim=merged["dim"],
            timeout_s=merged["timeout_s"],
            max_retries=merged["max_retries"],
            extra_headers=merged["extra_headers"],
            note=merged["note"],
            problems=_problems_for(role, chosen, merged, where),
        )
    return ModelConfig(llm=resolved["llm"], embedder=resolved["embedder"],
                       vectorstore=_load_vectorstore(data, environ, where),
                       rag=_load_rag(data, environ),
                       source=where, providers=tuple(sorted(providers)))


# ── 切换：写回 [active] ──────────────────────────────────────────────────────
def _patch_active(text: str, role: str, provider: str, *, other_default: str) -> str:
    """在 [active] 段里改一行，保留其他注释与格式（不重写整个 TOML）。

    没有 [active] 段时补一个，同时给另一个角色填一个**该文件确实存在**的供应商名，
    否则补完的配置会立刻因为「选了不存在的供应商」而解析失败。
    """
    lines = text.splitlines()
    try:
        start = next(i for i, ln in enumerate(lines) if ln.strip() == "[active]")
    except StopIteration:
        tail = "" if (text.endswith("\n") or not text) else "\n"
        values = {r: (provider if r == role else other_default) for r in ROLES}
        body = "\n".join(f'{r} = "{values[r]}"' for r in ROLES)
        return f"{text}{tail}\n[active]\n{body}\n"
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if lines[i].lstrip().startswith("["):
            end = i
            break
    pattern = re.compile(rf"^\s*{role}\s*=")
    for i in range(start + 1, end):
        if pattern.match(lines[i]):
            lines[i] = f'{role} = "{provider}"'
            break
    else:
        lines.insert(end, f'{role} = "{provider}"')
    return "\n".join(lines) + "\n"


def set_active(role: str, provider: str, path: Path | None = None) -> Path:
    """把某个角色的供应商写回配置文件，返回被改的文件路径。"""
    if role not in ROLES:
        raise ModelConfigError(f"角色只能是 {list(ROLES)}，收到 {role!r}")
    where = Path(path).expanduser() if path else default_config_path()
    data = _read_toml(where)
    names = sorted(data.get("providers") or {})
    if provider not in names:
        raise ModelConfigError(
            f"未知供应商 {provider!r}。可用：{names}")
    other_role = "embedder" if role == "llm" else "llm"
    other_default = (str((data.get("active") or {}).get(other_role) or "")
                     or (names[0] if names else DEFAULT_ACTIVE[other_role]))
    text = where.read_text(encoding="utf-8")
    new = _patch_active(text, role, provider, other_default=other_default)
    where.write_text(new, encoding="utf-8")
    return where


# ── 命名空间：换向量模型时别把两种维度的向量混进同一个集合 ────────────────────
def collection_namespace(settings: ProviderSettings) -> str:
    """由「供应商 + 模型 + 维度」推导集合前缀，保证换模型后不会污染旧向量。

    ⚠ 只用 `[A-Za-z0-9_]`：**Milvus 的集合名不接受连字符**（只允许数字、字母、下划线），
    而 Qdrant 接受。这里按最严的那个来，免得「Qdrant 上跑得好好的名字换了 Milvus 就报错」
    —— 这个坑是接真 Milvus 时实测撞出来的（`kb__qwen-text-embedding-v4-1024` 被拒）。
    """
    raw = f"{settings.provider}_{settings.model}_{settings.dim or 'auto'}"
    return re.sub(r"[^A-Za-z0-9_]+", "_", raw).strip("_")[:60]


# ── 本地服务可达性 ──────────────────────────────────────────────────────────
_LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1", "0.0.0.0")


def is_local_base_url(base_url: str) -> bool:
    try:
        from urllib.parse import urlparse

        host = urlparse(base_url).hostname or ""
    except ValueError:
        return False
    return host in _LOCAL_HOSTS


def local_endpoint_reachable(base_url: str, *, timeout: float = 0.6) -> bool:
    """本地模型服务（Ollama / LM Studio / vLLM）在不在监听。

    为什么要做这一步：本机服务没起来时，应用会「看起来正常」直到第一条用户消息
    才炸（连接被拒 → 拒答或 500）。启动时花 0.6 秒把这件事问清楚，
    比让用户去猜便宜得多。
    """
    import socket
    from urllib.parse import urlparse

    u = urlparse(base_url)
    host, port = u.hostname or "", u.port or (443 if u.scheme == "https" else 80)
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def effective_problems(settings: ProviderSettings, *, probe_local: bool = True
                       ) -> tuple[str, ...]:
    """装配时**真正**生效的未就绪原因（= 配置问题 + 本地服务探活结果）。

    `settings.problems` 只看配置本身；本地服务（Ollama/LM Studio/vLLM）没起来时
    配置是「完整」的，但那时候启动服务只会在第一条消息上炸。所以把探活并进这里，
    让「装配用的判据」与「show/check 给你看的判据」是同一个，
    绝不允许出现「show 说就绪、一跑就报错」。
    """
    problems = list(settings.problems)
    if (not problems and probe_local and settings.base_url
            and is_local_base_url(settings.base_url)
            and not local_endpoint_reachable(settings.base_url)):
        problems.append(
            f"本地服务不可达：{settings.base_url} —— 先把服务起起来"
            f"（Ollama 是 `ollama serve`，并确认模型 {settings.model!r} 已 pull），"
            f"或换一个供应商（`python -m cs_framework.config use {settings.role} <名称>`）"
        )
    return tuple(problems)


def is_ready(settings: ProviderSettings, *, probe_local: bool = True) -> bool:
    return not effective_problems(settings, probe_local=probe_local)


# ── 真连自检 ────────────────────────────────────────────────────────────────
def _client_for(settings: ProviderSettings):
    from openai import OpenAI                       # 延迟导入：不用真实模型时不依赖它

    if settings.requires_key and not settings.api_key:
        raise MissingApiKey(
            f"{ROLE_CN[settings.role]}供应商 {settings.provider!r} 需要 key，但没有取到。"
            f"请把 key 填进 backend/.env 的 {settings.api_key_env or 'CS_MODEL_*_API_KEY'}=…"
        )
    return OpenAI(api_key=settings.api_key or "not-needed",
                  base_url=settings.base_url or None,
                  timeout=settings.timeout_s,
                  max_retries=settings.max_retries,
                  default_headers=settings.extra_headers or None)


def probe(settings: ProviderSettings) -> dict[str, Any]:
    """真连一次：生成发一句最小 prompt，向量嵌一条最短文本。返回实测结果。"""
    out: dict[str, Any] = {"role": settings.role, "provider": settings.provider,
                           "model": settings.model, "ok": False}
    t0 = time.perf_counter()
    try:
        client = _client_for(settings)
        if settings.role == "llm":
            r = client.chat.completions.create(
                model=settings.model,
                messages=[{"role": "user", "content": "回复「在」一个字即可"}],
                max_tokens=8,
            )
            text = (r.choices[0].message.content or "").strip()
            out.update(ok=True, reply=text[:80], latency_s=round(time.perf_counter() - t0, 2))
        else:
            r = client.embeddings.create(model=settings.model, input=["连通性测试"])
            vec = (r.data or [])
            out.update(ok=bool(vec), dim=len(vec[0].embedding) if vec else 0,
                       latency_s=round(time.perf_counter() - t0, 2))
    except Exception as e:                          # noqa: BLE001 —— 自检就是要把错误原样报给人
        out.update(error=f"{type(e).__name__}: {redact(str(e))}",
                   latency_s=round(time.perf_counter() - t0, 2),
                   hint=getattr(e, "status_code", None) and f"HTTP {e.status_code}")
    return out


# ── CLI ─────────────────────────────────────────────────────────────────────
def _print_show(cfg: ModelConfig) -> None:
    print(f"配置文件：{cfg.source}")
    for role in ROLES:
        s = cfg.by_role(role)
        problems = effective_problems(s)          # 与装配用的是同一个判据
        flag = "✅ 就绪" if not problems else "⚠ 未就绪（该层退回占位实现）"
        print(f"\n[{ROLE_CN[role]} · {role}] {flag}")
        print(f"  供应商        {s.provider}（{s.label}）")
        print(f"  base_url      {s.base_url or '（空）'}")
        print(f"  模型          {s.model or '（空）'}")
        print(f"  key           {mask_secret(s.api_key)}　来源：{s.key_source or '—'}")
        if role == "embedder":
            print(f"  向量维度      {s.dim or '自动探测'}")
        for p in problems:
            print(f"  ✗ {p}")
    missing = [f"{ROLE_CN[r]}：{p}" for r in ROLES for p in effective_problems(cfg.by_role(r))]
    if missing:
        print("\n未就绪项：")
        for m in missing:
            print(f"  · {m}")
    else:
        print("\n两层都已就绪 —— 启动后会走真实模型。")


def _print_providers(data: dict[str, Any]) -> None:
    print(f"{'名称':<14}{'生成模型':<34}{'向量模型':<26}说明")
    for name in sorted(data["providers"]):
        s = data["providers"].get(name) or {}
        print(f"{name:<14}{str(s.get('llm_model') or '—'):<34}"
              f"{str(s.get('embed_model') or '—'):<26}{s.get('label') or ''}")


def _print_check(cfg: ModelConfig, *, live: bool, only: str | None) -> int:
    _print_show(cfg)
    roles = [only] if only else list(ROLES)
    if not live:
        print("\n（未加 --live，只做了配置解析，没有联网。加 --live 会真连一次。）")
        return 0
    print("\n── 真连自检 ─────────────────────────────────────────────")
    failures = 0
    for role in roles:
        s = cfg.by_role(role)
        problems = effective_problems(s)
        if problems:
            print(f"[{ROLE_CN[role]}] 跳过（未就绪）：{problems[0]}")
            continue
        res = probe(s)
        tag = "✅" if res.get("ok") else "❌"
        extra = res.get("reply") or (f"dim={res.get('dim')}" if role == "embedder" else "")
        print(f"{tag} [{ROLE_CN[role]}] {res['provider']}/{res['model']} "
              f"{res.get('latency_s')}s  {extra}")
        if not res.get("ok"):
            failures += 1
            print(f"   错误：{res.get('error')}")
            if res.get("hint"):
                print(f"   {res['hint']}")
    return 1 if failures else 0


def _configure_stdio() -> None:
    """让 CLI 输出在非 UTF-8 控制台/管道（如 Windows GBK、CI 捕获）下也不崩。

    `show` 会打印 ✅/⚠/✗。stdout 被重定向时 Python 按 locale 编码（简体中文
    Windows 上是 gbk），这些字符直接触发 UnicodeEncodeError —— 用户看到的是
    traceback，而不是「哪一层没就绪」。改 UTF-8 输出，控制台本身（PEP 528）
    不受影响；不支持 reconfigure 的流（pytest 捕获）原样跳过。
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def _handle_prompt(args: argparse.Namespace) -> int:
    """提示词管理 CLI：show / set / profile。"""
    from .prompts import PromptLoader

    loader = PromptLoader()
    try:
        loader.load()
    except Exception as e:
        print(f"提示词配置加载失败：{e}", file=sys.stderr)
        return 2

    if args.prompt_cmd == "show":
        desc = loader.describe()
        print(f"当前 profile：{desc['profile']}")
        print(f"\n── 系统提示词 ──\n{desc['system']}")
        print(f"\n── 用户模板 ──\n{desc['user_template']}")
        print(f"\n── 拒答话术 ──")
        for reason, msg in desc.get("refusal_messages", {}).items():
            print(f"  {reason}: {msg[:80]}{'…' if len(msg) > 80 else ''}")
        if args.all:
            profiles = loader.list_profiles()
            if profiles:
                print(f"\n可用 profile：{', '.join(profiles)}")
                print("（切换：CS_PROMPT_PROFILE=<name> 或 `prompt profile <name>`）")
        return 0

    if args.prompt_cmd == "set":
        if "." not in args.path:
            print("格式：<section>.<key>，如 default.system", file=sys.stderr)
            return 2
        section, _, key = args.path.partition(".")
        ok = loader.set(section, key, args.value)
        if ok:
            print(f"已更新 [{section}] {key} → {loader.path}")
            return 0
        print("写入失败", file=sys.stderr)
        return 1

    if args.prompt_cmd == "profile":
        print(f"切换 prompt profile 到 {args.name!r}：")
        print(f"  export CS_PROMPT_PROFILE={args.name}")
        print(f"（重启服务后生效。或调用 POST /api/admin/reload 热切换。）")
        return 0

    return 0


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    ap = argparse.ArgumentParser(prog="python -m cs_framework.config",
                                description="模型接入配置（OpenAI 兼容协议）")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("show", help="打印当前生效配置（key 打码）")
    sub.add_parser("providers", help="列出所有预设供应商")
    p_use = sub.add_parser("use", help="切换供应商并写回配置文件")
    p_use.add_argument("role", choices=ROLES)
    p_use.add_argument("provider")
    p_check = sub.add_parser("check", help="自检（--live 会真连）")
    p_check.add_argument("--live", action="store_true")
    p_check.add_argument("--role", choices=ROLES, default=None)
    p_check.add_argument("--json", action="store_true")
    p_prompt = sub.add_parser("prompt", help="提示词管理")
    p_prompt_sub = p_prompt.add_subparsers(dest="prompt_cmd")
    p_prompt_show = p_prompt_sub.add_parser("show", help="展示当前提示词")
    p_prompt_show.add_argument("--all", action="store_true", help="列出所有 profile")
    p_prompt_set = p_prompt_sub.add_parser("set", help="更新提示词并写回文件")
    p_prompt_set.add_argument("path", help="<section>.<key>，如 default.system")
    p_prompt_set.add_argument("value", help="新值")
    p_prompt_profile = p_prompt_sub.add_parser("profile", help="切换场景")
    p_prompt_profile.add_argument("name", help="profile 名，如 ecommerce")
    ap.add_argument("--config", default=None, help="指定配置文件路径")
    args = ap.parse_args(argv)

    path = Path(args.config).expanduser() if getattr(args, "config", None) else None

    if args.cmd == "use":
        where = set_active(args.role, args.provider, path)
        print(f"已把 {ROLE_CN[args.role]} 供应商切到 {args.provider} 并写回 {where}")
        return 0

    if args.cmd == "prompt":
        return _handle_prompt(args)

    try:
        cfg = load_model_config(path)
    except ModelConfigError as e:
        print(f"配置错误：{e}", file=sys.stderr)
        return 2

    if args.cmd == "providers":
        _print_providers(_read_toml(cfg.source))   # type: ignore[arg-type]
        return 0
    if args.cmd == "check":
        if args.json:
            print(json.dumps({"active": cfg.describe(),
                              "probe": [probe(cfg.by_role(r)) for r in ROLES
                                        if cfg.by_role(r).ready] if args.live else []},
                             ensure_ascii=False, indent=2))
            return 0
        return _print_check(cfg, live=args.live, only=args.role)
    _print_show(cfg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
