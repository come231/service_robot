"""能力层：Function 注册与执行网关 + Skill（决策 5）。

安全要点（《v3》§2.3(a)、调研 :479）：
  1. 白名单：不在注册表里的 function 一律不可调用；
  2. 身份由**服务端注入**：模型参数里的 user_id / tenant / thread_id 一律剥除并记安全事件；
  3. 参数按声明校验，未知参数拒绝；
  4. 敏感操作（退款、改单）默认要求人工确认，未经确认不执行。
"""

from __future__ import annotations

import json
import hashlib
from dataclasses import dataclass, field
from typing import Any, Callable

from .interfaces.types import SkillSpec, ToolCall, ToolResult

# 这些参数只允许服务端提供，模型给的一律不可信（调研 :479 的延伸）
RESERVED_ARGUMENTS = frozenset({"user_id", "tenant", "tenant_id", "thread_id", "identity", "operation_id", "__identity__"})


class FunctionNotFound(KeyError):
    pass


class SkillDefinitionError(ValueError):
    pass


@dataclass(frozen=True)
class FunctionSpec:
    name: str
    description: str
    params: dict[str, type] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    sensitive: bool = False
    handler: Callable[..., Any] | None = None
    revision: str = "v1"


def spec_from_tool(tool, *, sensitive: bool | None = None) -> FunctionSpec:
    """从 LangChain BaseTool 派生 FunctionSpec（决策 4 = B）。

    LangChain 的 BaseTool 表达不了「敏感操作需人工确认」，所以敏感标记由工具上的
    `sensitive` 字段或调用方显式给出。参数与必填由 args_schema 推导。
    """
    schema = getattr(tool, "args_schema", None)
    params: dict[str, type] = {}
    required: list[str] = []
    fields = getattr(schema, "model_fields", {}) if schema is not None else {}
    for fname, finfo in fields.items():
        ann = finfo.annotation
        params[fname] = ann if ann in (str, int, float, bool) else str
        if finfo.is_required():
            required.append(fname)
    if sensitive is None:
        sensitive = bool(getattr(tool, "sensitive", False))

    def _handler(**kw):
        identity = kw.pop("__identity__", {})
        return tool.invoke(kw, config={"configurable": {"identity": identity}})

    return FunctionSpec(name=tool.name, description=tool.description, params=params,
                        required=tuple(required), sensitive=sensitive, handler=_handler)


class FunctionRegistry:
    def __init__(self) -> None:
        self._fns: dict[str, FunctionSpec] = {}

    def register_tool(self, tool, *, sensitive: bool | None = None) -> FunctionSpec:
        spec = spec_from_tool(tool, sensitive=sensitive)
        self.register(spec)
        return spec

    def register(self, spec: FunctionSpec) -> None:
        if not spec.name:
            raise ValueError("function 必须有名字")
        self._fns[spec.name] = spec

    def get(self, name: str) -> FunctionSpec:
        try:
            return self._fns[name]
        except KeyError:
            raise FunctionNotFound(
                f"function {name!r} 不在白名单内；已注册：{sorted(self._fns)}"
            ) from None

    def names(self) -> list[str]:
        return sorted(self._fns)

    def schemas(self, names: tuple[str, ...]) -> list[dict]:
        kinds = {str: "string", int: "integer", float: "number", bool: "boolean"}
        result = []
        for name in names:
            spec = self.get(name)
            result.append({"type": "function", "function": {
                "name": name, "description": spec.description,
                "parameters": {"type": "object", "properties": {
                    k: {"type": kinds[t]} for k, t in spec.params.items() if k not in RESERVED_ARGUMENTS},
                    "required": [k for k in spec.required if k not in RESERVED_ARGUMENTS],
                    "additionalProperties": False}}})
        return result

    def fingerprint(self, name: str) -> str:
        spec = self.get(name)
        description = {"schema": self.schemas((name,)), "sensitive": spec.sensitive, "revision": spec.revision}
        return hashlib.sha256(json.dumps(description, sort_keys=True).encode()).hexdigest()

    def describe(self) -> list[dict]:
        return [
            {"name": s.name, "description": s.description,
             "params": {k: v.__name__ for k, v in s.params.items()},
             "required": list(s.required), "sensitive": s.sensitive}
            for s in sorted(self._fns.values(), key=lambda x: x.name)
        ]


class SkillRegistry:
    """Skill = 能力包（function 组 + prompt 片段 + 触发条件）。

    「声明式定义 → 自动注册 function + 注入 prompt 片段 + 挂触发条件」的机制在这里。
    """

    def __init__(self, functions: FunctionRegistry) -> None:
        self.functions = functions
        self._skills: dict[str, SkillSpec] = {}

    def register(self, spec: SkillSpec) -> None:
        missing = [f for f in spec.functions if f not in self.functions.names()]
        if missing:
            raise SkillDefinitionError(
                f"skill {spec.name!r} 引用了未注册的 function {missing}；"
                f"已注册：{self.functions.names()}"
            )
        self._skills[spec.name] = spec

    def get(self, name: str) -> SkillSpec:
        if name not in self._skills:
            raise SkillDefinitionError(f"未注册的 skill {name!r}；可用：{sorted(self._skills)}")
        return self._skills[name]

    def match(self, query: str) -> SkillSpec | None:
        """按触发条件粗匹配。一期是关键词级，二期可换成模型路由。"""
        for s in self._skills.values():
            if any(t and t.casefold() in query.casefold() for t in s.triggers):
                return s
        return None

    def describe(self) -> list[dict]:
        return [
            {"name": s.name, "description": s.description,
             "functions": list(s.functions), "triggers": list(s.triggers),
             "prompt_fragment": s.prompt_fragment}
            for s in sorted(self._skills.values(), key=lambda x: x.name)
        ]


@dataclass
class SecurityEvent:
    kind: str
    function: str
    detail: str


class LocalToolGateway:
    """工具执行网关。实现 ports.ToolGateway。"""

    def __init__(self, functions: FunctionRegistry) -> None:
        self.functions = functions
        self.security_events: list[SecurityEvent] = []

    def invoke(self, name: str, arguments: dict, *, identity: dict | None = None,
               confirmed: bool = False, validate_only: bool = False) -> ToolResult:
        identity = dict(identity or {})
        try:
            spec = self.functions.get(name)
        except FunctionNotFound as e:
            self.security_events.append(SecurityEvent("not_whitelisted", name, str(e)))
            return ToolResult(call=ToolCall(name, dict(arguments)), ok=False, error=str(e))

        args = dict(arguments or {})

        # ① 剥除模型伪造的身份参数（不静默——记安全事件）
        spoofed = sorted(set(args) & RESERVED_ARGUMENTS)
        for k in spoofed:
            args.pop(k, None)
            self.security_events.append(
                SecurityEvent("identity_spoofing", name,
                              f"模型传入 {k}={arguments.get(k)!r}，已剥除并改用服务端身份")
            )

        # ② 未知参数拒绝
        unknown = [k for k in args if k not in spec.params]
        if unknown:
            return ToolResult(call=ToolCall(name, args), ok=False,
                              error=f"未知参数 {unknown}；允许：{sorted(spec.params)}")

        # ③ 必填校验与类型校验
        missing = [k for k in spec.required if args.get(k) in (None, "")]
        if missing:
            return ToolResult(call=ToolCall(name, args), ok=False,
                              error=f"缺少必填参数 {missing}")
        for k, v in args.items():
            want = spec.params[k]
            if not (type(v) is want or (want is float and type(v) is int)):
                return ToolResult(call=ToolCall(name, args), ok=False,
                                  error=f"参数 {k} 类型应为 {want.__name__}，实际 {type(v).__name__}")

        if validate_only:
            return ToolResult(call=ToolCall(name, args), ok=True)

        # ④ 敏感操作需人工确认
        if spec.sensitive and not confirmed:
            self.security_events.append(
                SecurityEvent("sensitive_needs_confirmation", name, "未经人工确认，已拒绝执行"))
            return ToolResult(call=ToolCall(name, args), ok=False,
                              error="敏感操作需人工确认（confirmed=True）")

        # ⑤ 执行：身份以服务端上下文注入，不经由模型参数
        if spec.handler is None:
            return ToolResult(call=ToolCall(name, args), ok=False, error="该 function 未绑定实现")
        ctx = dict(args)
        ctx["__identity__"] = identity
        try:
            out = spec.handler(**ctx)
        except Exception as e:  # 工具异常不得冒泡成 500
            return ToolResult(call=ToolCall(name, args), ok=False, error=f"{type(e).__name__}: {e}")
        return ToolResult(call=ToolCall(name, args), ok=True, output=out)
