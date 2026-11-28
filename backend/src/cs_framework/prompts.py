"""提示词模板加载器 —— 从 config/prompts.toml 读取可配置的提示词。

用法：
    loader = PromptLoader()
    loader.load()                           # 默认 profile
    loader.load(profile="ecommerce")        # 切换场景
    system = loader.format_system()         # 系统提示词
    user = loader.format_user(context="...", question="...")  # 用户提示词
    system = loader.format_system_with_skill(name="订单查询", prompt="...")

环境变量 CS_PROMPT_PROFILE 可指定默认 profile。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any


class PromptLoader:
    """从 TOML 文件加载提示词模板，支持多 profile 切换。"""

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
        # 未覆盖的字段 fallback 到 default
        default = self._data.get("default", {})
        merged = dict(default)
        merged.update(profile_data)
        return merged

    @property
    def refusal_messages(self) -> dict:
        return self._data.get("refusal_messages", {})

    def format_system(self) -> str:
        return self._templates.get("system", "你是一个客服助手。只依据本轮 <context> 内的资料作答。")

    def format_user(self, *, context: str, question: str) -> str:
        template = self._templates.get("user", "<context>\n{context}\n</context>\n<question>{question}</question>")
        return template.format(context=context, question=question)

    def format_system_with_skill(self, *, skill_name: str, skill_prompt: str) -> str:
        template = self._templates.get("system_with_skill", self.format_system())
        if "{skill_name}" in template:
            return template.format(skill_name=skill_name, skill_prompt=skill_prompt)
        # fallback：老模板没有 skill 占位符，直接追加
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
