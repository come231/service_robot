# F14 工具注册、调用校验与敏感操作门禁

> 状态：模块及测试已实现；未进入聊天自动工具循环。难度：4/5。核对日期：2026-11-28；源码核对。

## 功能作用

将工具调用集中到受控入口，避免调用未知功能、携带非法参数或未确认就触发敏感操作。

## 实现方式与技术

FunctionRegistry 保存 FunctionSpec，可从 LangChain BaseTool 推导简单参数声明。LocalToolGateway 按白名单、保留身份字段、未知参数、必填／基础类型、敏感确认顺序检查，再调用 handler 并包装 ToolResult。

模型传入 user_id、tenant、thread_id 等被移除并记录 SecurityEvent；网关将服务端 identity 放入 `__identity__`。但 BaseTool 包装 handler 当前会移除这个字段后再调用工具，真实对象授权尚未贯通。

## 业务流程

显式程序调用 gateway → 查注册表 → 清理伪造身份 → 校验参数 → sensitive 且未确认则拒绝 → 调用 handler → 返回成功／错误与安全事件。

## 难度与亮点

难点是把模型建议和服务器授权分开。亮点是工具必须通过白名单与参数门禁，敏感操作有明确阻止路径，并有针对性安全测试。

## 关联功能

经 [F01 扩展注册](./F01-extension-registry.md) 装入工具；供 [F15 能力包](./F15-skills-prompts.md) 引用；未来接入 [F10 聊天](./F10-sse-chat.md) 前需实现完整工具循环。

## 当前边界与完善方向

OrderStatusTool、RefundTool 仅返回示例字符串；没有真实订单、退款或工单。`confirmed=True` 是程序参数，不是可审计审批；不能暴露给客户端当授权证据。暂无持久确认、幂等、执行账本、对象归属和完整 JSON Schema。安全事件仅进程内存保留。

## 接口与数据表

接口：FunctionRegistry、ToolGateway.invoke；`GET /api/functions` 仅发现工具，不执行工具。直接表：无；安全事件在内存，当前无tool_executions、approvals或订单／退款表。

## 源码与验证入口

- [注册表与网关](../../backend/src/cs_framework/tools.py)、[示例工具](../../backend/src/cs_framework/impl/tools_builtin.py)、[工具类型](../../backend/src/cs_framework/interfaces/types.py)。
- [网关测试](../../backend/tests/test_gateway.py)：未知工具、身份伪造、参数错误、确认和异常。
