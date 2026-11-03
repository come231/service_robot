"""提示词模板加载器 —— 从 config/prompts.toml 读取可配置的提示词。

用法：
    loader = PromptLoader()
    loader.load()                           # 默认 profile
    loader.load(profile="ecommerce")        # 切换场景
    system = loader.format_system()         # 系统提示词
    user = loader.format_user(context="...", question="...")  # 用户提示词
    system = loader.format_system_with_skill(name="订单查询", prompt="...")

环境变量 CS_PROMPT_PROFILE 可指定默认 profile。

写操作（CLI / 管理端）：
    loader.set("default", "system", "new prompt")   # 更新并写回文件
    loader.set("refusal_messages", "no_hit", "...") # 更新拒答话术
"""

from __future__ import annotations

import os
import re
import json
import tempfile
import tomllib
from pathlib import Path
from typing import Any


# ── TOML 写入 ────────────────────────────────────────────────────────────
# Parse and normalize the prompt-only TOML subset before atomic replacement.
# Values are preserved; comments/formatting are normalized on API writes.

def _patch_toml_key(text: str, section: str, key: str, value: str) -> str:
    """在 TOML 文本中，更新 [section] 下 key 的值为 value。

    section 支持点号路径，如 "profile.ecommerce" 匹配 [profile.ecommerce]。
    若 section/key 不存在则在 section 末尾追加。
    """
    if not re.fullmatch(r"default|refusal_messages|profile\.[A-Za-z0-9_-]+", section):
        raise ValueError("Unsupported prompt section")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
        raise ValueError("Invalid prompt key")
    data = tomllib.loads(text)
    target = data
    for part in section.split("."):
        target = target.setdefault(part, {})
    target[key] = value
    lines = []

    def emit(table, parts):
        scalars = {k: v for k, v in table.items() if not isinstance(v, dict)}
        if scalars:
            lines.append("[" + ".".join(json.dumps(p) for p in parts) + "]")
            for name, content in scalars.items():
                if not isinstance(content, str):
                    raise ValueError("Prompt configuration values must be strings")
                lines.append(json.dumps(name) + " = " + json.dumps(content, ensure_ascii=False))
            lines.append("")
        for name, child in table.items():
            if isinstance(child, dict):
                emit(child, parts + [name])

    emit(data, [])
    result = "\n".join(lines)
    tomllib.loads(result)
    return result


def _toml_value(value: str) -> str:
    """将字符串值编码为 TOML 字面量。多行用 triple-quote。"""
    if "\n" in value:
        safe = value.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
        return f'"""\n{safe}\n"""'
    safe = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{safe}"'


class PromptLoader:
    """从 TOML 文件加载提示词模板，支持多 profile 切换与写回。"""

    def __init__(self, path: str | None = None):
        self._path = Path(path) if path else Path(__file__).resolve().parent.parent.parent / "config" / "prompts.toml"
        self._data: dict[str, Any] = {}
        self._profile: str = ""
        self._loaded = False

    def load(self, profile: str | None = None) -> None:
        """加载提示词配置。profile=None 时从环境变量 CS_PROMPT_PROFILE 取，默认 'default'。"""
        import tomllib

        profile = profile or os.getenv("CS_PROMPT_PROFILE", "default")
        if self._loaded and self._profile == profile:
            return

        with open(self._path, "rb") as f:
            self._data = tomllib.load(f)
        self._profile = profile
        self._loaded = True

    @property
    def _templates(self) -> dict:
        if self._profile == "default":
            return self._data.get("default", {})
        profile_data = self._data.get("profile", {}).get(self._profile, {})
        default = self._data.get("default", {})
        merged = dict(default)
        merged.update(profile_data)
        return merged

    @property
    def refusal_messages(self) -> dict:
        return self._data.get("refusal_messages", {})

    def format_system(self) -> str:
        return self._templates.get("system", "")

    def format_user(self, *, context: str, question: str) -> str:
        template = self._templates.get("user", "{context}\n\n{question}")
        return template.format(context=context, question=question)

    def format_system_with_skill(self, *, skill_name: str, skill_prompt: str) -> str:
        template = self._templates.get("system_with_skill", self._templates.get("system", ""))
        if "{skill_name}" in template:
            return template.format(skill_name=skill_name, skill_prompt=skill_prompt)
        return template + f"\n\n[技能：{skill_name}] {skill_prompt}"

    def refusal_message(self, reason: str) -> str:
        return self.refusal_messages.get(reason, "抱歉，暂时无法回答该问题。")

    def describe(self) -> dict:
        """供管理端展示当前提示词配置。"""
        return {
            "profile": self._profile,
            "system": self.format_system(),
            "user_template": self._templates.get("user", ""),
            "refusal_messages": dict(self.refusal_messages),
        }

    # ── 写操作 ──────────────────────────────────────────────────────────

    def get_raw(self, section: str, key: str) -> str | None:
        """读取原始 TOML 中某个 section 下的键值（不经过 profile 合并）。"""
        if section.startswith("profile."):
            profile_name = section.split(".", 1)[1]
            return (self._data.get("profile", {}).get(profile_name, {}).get(key))
        sec = self._data.get(section, {})
        return sec.get(key) if isinstance(sec, dict) else None

    def set(self, section: str, key: str, value: str) -> bool:
        """更新 prompts.toml 中某个 section 下的键值并写回文件。

        section: "default" | "refusal_messages" | "profile.ecommerce"
        返回 True 表示写入成功。
        """
        try:
            text = self._path.read_text(encoding="utf-8")
            new_text = _patch_toml_key(text, section, key, value)
            parsed = tomllib.loads(new_text)
            profiles = [parsed.get("default", {})] + [dict(parsed.get("default", {}), **p)
                       for p in parsed.get("profile", {}).values()]
            for profile in profiles:
                try:
                    profile.get("user", "{context}{question}").format(context="", question="")
                    profile.get("system_with_skill", "").format(skill_name="", skill_prompt="")
                except (KeyError, IndexError) as exc:
                    raise ValueError("Unsupported prompt template variable") from exc
            # Never leave a half-written TOML file for a concurrent reader.
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self._path.parent,
                                             suffix=".tmp", delete=False) as temporary:
                temporary.write(new_text)
                temporary_path = Path(temporary.name)
            try:
                os.replace(temporary_path, self._path)
            finally:
                temporary_path.unlink(missing_ok=True)
            # 重载以同步内存状态
            self._loaded = False
            self.load(self._profile)
            return True
        except OSError:
            return False

    def list_profiles(self) -> list[str]:
        """列出所有可用的 prompt profile。"""
        return list(self._data.get("profile", {}).keys()) if self._loaded else []

    @property
    def path(self) -> Path:
        return self._path
