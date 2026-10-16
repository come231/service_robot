"""扩展点注册表：注册 / 发现 / 装配（《v3》§3.1 #8）。

设计要点：扩展点本身是数据（interfaces/ports.py 的 EXTENSION_POINTS），
注册表只负责「哪个 key 下有哪些实现、每个实现是否满足契约」。
新增一个实现不需要改骨架，只需要在 profile 里注册一行。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable

from .interfaces.ports import EXTENSION_POINT_BY_KEY, EXTENSION_POINTS


class UnknownExtensionPoint(KeyError):
    pass


class UnknownImplementation(KeyError):
    pass


class ContractViolation(TypeError):
    pass


@dataclass
class Registration:
    key: str
    name: str
    factory: Callable[..., Any]
    origin: str = "builtin"          # builtin | local | tricky
    note: str = ""


@dataclass
class Registry:
    _impls: dict[str, dict[str, Registration]] = field(default_factory=lambda: defaultdict(dict))

    # ── 注册 ────────────────────────────────────────────────────────────
    def register(self, key: str, name: str, factory: Callable[..., Any],
                 *, origin: str = "builtin", note: str = "") -> None:
        if key not in EXTENSION_POINT_BY_KEY:
            raise UnknownExtensionPoint(
                f"未知扩展点 {key!r}。已定义：{sorted(EXTENSION_POINT_BY_KEY)}"
            )
        self._impls[key][name] = Registration(key, name, factory, origin, note)

    def names(self, key: str) -> list[str]:
        if key not in EXTENSION_POINT_BY_KEY:
            raise UnknownExtensionPoint(key)
        return sorted(self._impls.get(key, {}))

    def get(self, key: str, name: str) -> Registration:
        try:
            return self._impls[key][name]
        except KeyError:
            raise UnknownImplementation(
                f"扩展点 {key!r} 下没有实现 {name!r}；可用：{self.names(key)}"
            ) from None

    # ── 装配 ────────────────────────────────────────────────────────────
    def create(self, key: str, name: str, **kwargs) -> Any:
        reg = self.get(key, name)
        obj = reg.factory(**kwargs)
        self.check_contract(key, obj)
        return obj

    def check_contract(self, key: str, obj: Any) -> None:
        """契约检查：实现必须是对应 LangChain 公共类型的实例。"""
        ep = EXTENSION_POINT_BY_KEY[key]
        if not isinstance(obj, ep.base):
            raise ContractViolation(
                f"{type(obj).__name__} 不满足扩展点 {key!r} 的契约："
                f"应当是 {ep.base.__module__}.{ep.base.__name__} 的子类"
            )
        missing = [m for m in ep.required_methods if not hasattr(obj, m)]
        if missing:
            raise ContractViolation(f"{type(obj).__name__} 缺少 {key!r} 要求的方法：{missing}")

    # ── 自描述：可组装性的对外体现 ───────────────────────────────────────
    def describe(self) -> dict[str, Any]:
        out = []
        for ep in EXTENSION_POINTS:
            out.append({
                "key": ep.key,
                "layer": ep.layer,
                "base": f"{ep.base.__module__}.{ep.base.__name__}",
                "from_langchain": ep.from_langchain,
                "required_methods": list(ep.required_methods),
                "implementations": [
                    {"name": r.name, "origin": r.origin, "note": r.note}
                    for r in sorted(self._impls.get(ep.key, {}).values(), key=lambda x: x.name)
                ],
            })
        return {"extension_points": out}

    # ── 本地自定义实现的发现入口（二期：多种方案选择或本地自定义）──────────
    def discover_entry_points(self, group: str = "cs_framework.extensions") -> int:
        """从已安装发行包的 entry_points 里发现第三方实现。

        约定：entry point 名形如 "<扩展点 key>:<实现名>"，值是可直接调用的工厂。
        一期不注册任何 entry point，接口先留好。
        """
        from importlib.metadata import entry_points

        found = 0
        for ep in entry_points(group=group):
            if ":" not in ep.name:
                continue
            key, name = ep.name.split(":", 1)
            if key not in EXTENSION_POINT_BY_KEY:
                continue
            self.register(key, name.strip(), ep.load(), origin="local",
                          note=f"entry point {group}:{ep.name}")
            found += 1
        return found
