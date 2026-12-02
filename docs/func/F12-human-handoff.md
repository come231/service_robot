# F12 转人工触发、挂起与恢复

> 状态：图中断与恢复 API 已实现；完整人工工作台未实现。难度：4/5。核对日期：2026-11-28；源码核对。

## 功能作用

用户要求人工、表达负面情绪或重复提问时停止自动生成，保存上下文，等待人工回复后恢复流程。

## 实现方式与技术

`should_handoff()` 检查中英文关键词、负面词及历史相同问题次数。LangGraph `interrupt(payload)` 携带当前问题、召回结果与历史；checkpoint 按 thread_id 保存图状态。恢复接口使用 `Command(resume=reply)`，将人工回复写为 agent 角色。

路由条件优先人工再拒答，但图从 retrieve 开始，所以人工请求仍先经历检索。checkpoint 支持 SQLite 或内存开发模式。

## 业务流程

消息 → 检索 → 命中人工规则 → interrupt → SSE handoff + done(stage=handoff) → 人工 POST resume → 图得到回复并完成 → 返回 JSON。

## 难度与亮点

难点是等待跨越一次 HTTP 请求，并需保留可序列化状态。亮点是把人工介入作为流程状态，而非仅输出一句“请联系人工”。空知识库下，路由仍优先人工。

## 关联功能

使用 [F13 记忆](./F13-session-memory.md) 判断重复；经 [F10 SSE](./F10-sse-chat.md) 通知；与 [F09 拒答](./F09-refusal-policy.md) 共享路由；[F16](./F16-admin-diagnostics.md) 可汇总次数。

## 当前边界与完善方向

没有客服队列、分配、超时、角色权限和前端人工回复订阅；resume 成功不等于浏览器自动显示人工消息。关键词“退钱”“agent”等可能误触发；检索异常也会阻止到达人工路由。应先处理明确人工意图，并加入接管权限、交互状态和用户端通知。

## 接口与数据表

接口：`POST /api/chat` 的handoff事件，`POST /api/handoff/resume` 接收thread_id/reply。SQLite checkpoint模式依赖LangGraph维护的checkpoints、writes表；结构由依赖管理，不在功能SQL重复建表。人工消息和次数间接写F13表；没有接管队列表或工单表。

## 源码与验证入口

- [规则与 interrupt](../../backend/src/cs_framework/graph.py)、[恢复接口](../../backend/src/cs_framework/api/app.py)。
- [人工优先与恢复测试](../../backend/tests/test_api.py)、[人工黄金用例](../../backend/evals/cases.jsonl)。
