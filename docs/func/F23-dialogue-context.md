# F23 多轮上下文与配置提示词接入

> 状态：已接入聊天主链路；专项与关联回归已执行，严格门禁结果见验证记录。难度：3/5。日期：2026-11-28。

## 功能作用

让近期对话和已配置的系统／用户提示词真正进入本轮生成，保持知识引用及原聊天协议。

## 实现方式与技术

RagPipeline.build_messages统一构造可序列化role/content字典，LangGraph保存普通数据，API恢复为SystemMessage／HumanMessage／AIMessage；系统规则与历史角色分开。PromptLoader在管线加载，app.state引用同一实例，配置缺失时告警并使用内置模板。

历史最多保留20条／20000字符的近期内容，人工agent映射为assistant，未知或system历史被排除；不按文本删除合法重复提问。兼容build_prompt仍返回字符串，真实生成保留角色。占位模型只从最新用户消息提取知识块，防止历史伪造标签干扰离线机制。

## 业务流程

历史读取 → 当前问题检索 → 路由 → 配置系统消息＋近期历史＋当前用户模板 → 流式生成 → 保存回答。

## 难度与亮点

关键是实际接线、角色安全和避免重复追加本轮消息，而不是只展示历史存储。结构化消息不依赖某一家模型，旧prompt接口保持兼容。

## 接口与数据表

HTTP仍是POST /api/chat。内部消息契约、数据库复用和验收见 [design.md](./F23-dialogue-context/design.md)；无DDL见 [schema.sql](./F23-dialogue-context/schema.sql)。

## 关联功能与边界

与[F08证据问答](./F08-rag-answer-citations.md)、[F13历史](./F13-session-memory.md)、[F15模板](./F15-skills-prompts.md)组合。只把历史用于生成，不做检索改写；近期历史不是可替代知识的证据。

## 源码与验证入口

- [消息构造](../../backend/src/cs_framework/pipeline.py)、[模板](../../backend/src/cs_framework/prompts.py)、[图准备](../../backend/src/cs_framework/graph.py)、[API映射](../../backend/src/cs_framework/api/app.py)、[占位模型](../../backend/src/cs_framework/impl/llm.py)。
- [专项回归](../../backend/tests/test_dialogue_context.py)：配置、历史角色与预算、真实两轮HTTP消息、缺文件回退、伪造历史证据与环境profile。
- TDD记录：新接口缺失、历史未加入、API仍只发Human消息、伪造历史标签分别先观察红灯；实现后专项与管线/API组合回归通过。未使用真实模型，不声称模型语义质量已验证。
