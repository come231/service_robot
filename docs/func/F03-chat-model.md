# F03 生成模型适配与增量输出

> 状态：真实适配器及占位实现已实现。难度：3/5。核对日期：2026-11-28；未重跑真实供应商请求。

## 功能作用

把通用消息转换为 OpenAI 兼容请求，支持一次性生成和逐块输出；没有真实模型时可以用占位模型验证流程。

## 实现方式与技术

`OpenAIChatModel` 实现 LangChain BaseChatModel，经 OpenAI 客户端传入 base_url、模型、温度、超时与重试参数。`to_openai_messages()` 映射角色并归一文本内容；`_generate()` 返回结果，`_stream()` 产出消息块。

流中容忍 content 为空及仅角色帧；供应商 reasoning_content 不作为正文输出。上游异常包装为 ProviderError。Template 和 Echo 是独立占位实现，不能代表真实生成质量。

## 业务流程

RAG 准备 prompt → API 构造 HumanMessage → 模型适配 → 上游分块返回 → 提取文本 → API 发 token 帧 → 完整文本写会话历史。

## 难度与亮点

难点是兼容流分块、空值、异常与角色转换。亮点是将供应商结构限制在适配层，并防止将推理字段直接展示给用户。框架适配与供应商服务可靠性需要分别评价。

## 关联功能

由 [F02 配置](./F02-model-configuration.md) 创建；使用 [F08 证据问答](./F08-rag-answer-citations.md) 的 prompt；通过 [F10 SSE](./F10-sse-chat.md) 输出，失败进入 [F11 异常处理](./F11-error-degradation.md)。

## 当前边界与完善方向

当前主路径使用同步客户端和同步 `stream()`；不能因 FastAPI 路由是 async 就声称模型调用非阻塞。没有贯通结构化工具调用循环、外部 Agent 适配或语音。换兼容地址不保证所有扩展参数和能力通用。

## 接口与数据表

接口：BaseChatModel 的 invoke/stream，由 `POST /api/chat` 间接使用；上游调用经OpenAI兼容SDK。数据表：无；最终消息由F13保存，本适配器不直接写会话表。

## 源码与验证入口

- [真实模型](../../backend/src/cs_framework/impl/llm_openai.py)、[占位模型](../../backend/src/cs_framework/impl/llm.py)。
- [供应商适配测试](../../backend/tests/test_openai_providers.py)、[API 流式测试](../../backend/tests/test_api.py)。
