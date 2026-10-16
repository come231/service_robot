"""工具网关的安全属性（《v3》P0 #7、§2.3(a)）。"""

from __future__ import annotations

import pytest

from cs_framework.interfaces.types import SkillSpec
from cs_framework.profiles import build_registry
from cs_framework.tools import (FunctionRegistry, FunctionSpec, LocalToolGateway,
                                SkillDefinitionError, SkillRegistry)


@pytest.fixture
def functions():
    fr = FunctionRegistry()
    fr.register(FunctionSpec("query_order", "查询订单状态",
                             params={"order_id": str}, required=("order_id",),
                             handler=lambda order_id, **kw: f"订单 {order_id} 已发货"))
    fr.register(FunctionSpec("refund", "发起退款", params={"order_id": str},
                             required=("order_id",), sensitive=True,
                             handler=lambda order_id, **kw: f"已退款 {order_id}"))
    return fr


@pytest.fixture
def gateway(functions):
    return LocalToolGateway(functions)


def test_not_whitelisted_is_denied(gateway):
    r = gateway.invoke("drop_database", {})
    assert not r.ok and "白名单" in r.error
    assert gateway.security_events[-1].kind == "not_whitelisted"


def test_model_supplied_identity_is_stripped_and_logged(gateway):
    r = gateway.invoke("query_order", {"order_id": "A1", "user_id": "attacker"},
                       identity={"user_id": "server-side-real"})
    assert r.ok
    assert gateway.security_events, "剥除伪造身份必须留下安全事件"
    ev = gateway.security_events[-1]
    assert ev.kind == "identity_spoofing" and "user_id" in ev.detail
    # 工具本身是安全的：它的签名里没有身份参数，模型也就无法覆盖
    assert "attacker" not in r.output


def test_unknown_argument_is_rejected(gateway):
    r = gateway.invoke("query_order", {"order_id": "A1", "extra": 1})
    assert not r.ok and "未知参数" in r.error


def test_missing_required_argument_is_rejected(gateway):
    r = gateway.invoke("query_order", {})
    assert not r.ok and "缺少必填参数" in r.error


def test_wrong_type_is_rejected(gateway):
    r = gateway.invoke("query_order", {"order_id": 123})
    assert not r.ok and "类型" in r.error


def test_sensitive_action_requires_confirmation(gateway):
    r = gateway.invoke("refund", {"order_id": "A1"})
    assert not r.ok and "人工确认" in r.error
    assert gateway.security_events[-1].kind == "sensitive_needs_confirmation"


def test_sensitive_action_runs_when_confirmed(gateway):
    r = gateway.invoke("refund", {"order_id": "A1"}, confirmed=True)
    assert r.ok and "已退款" in r.output


def test_handler_exception_does_not_propagate(functions):
    functions.register(FunctionSpec("boom", "会抛异常", handler=lambda **kw: 1 / 0))
    r = LocalToolGateway(functions).invoke("boom", {})
    assert not r.ok and "ZeroDivisionError" in r.error


def test_skill_referencing_unknown_function_is_rejected(functions):
    sr = SkillRegistry(functions)
    with pytest.raises(SkillDefinitionError) as e:
        sr.register(SkillSpec(name="bad", description="x", functions=("nope",)))
    assert "nope" in str(e.value)


def test_skill_declaration_injects_functions_and_prompt():
    """决策 5：skill = 一组 function + 一段 prompt 片段 + 触发条件。"""
    fr = FunctionRegistry()
    fr.register(FunctionSpec("query_order", "查订单", handler=lambda **kw: "ok"))
    sr = SkillRegistry(fr)
    sr.register(SkillSpec(name="order_skill", description="订单技能",
                          functions=("query_order",),
                          prompt_fragment="回答订单问题时必须给出订单号与物流状态。",
                          triggers=("订单", "物流")))
    hit = sr.match("帮我查一下订单")
    assert hit is not None and hit.name == "order_skill"
    assert sr.match("今天天气") is None
    assert sr.describe()[0]["prompt_fragment"].startswith("回答订单问题")
