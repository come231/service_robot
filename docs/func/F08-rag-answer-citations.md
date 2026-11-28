# F08 基于知识作答与来源引用

> 状态：问答与召回来源展示已贯通；逐结论证据校验未实现。难度：3/5。核对日期：2026-11-28；本轮未重跑模型质量评测。

## 功能作用

在检索资料限定范围内回答用户问题，让用户查看本轮使用的来源标识，而不是只收到无法定位依据的文本。

## 实现方式与技术

`RagPipeline.build_messages()` 将来源、doc_id 和分块正文交给配置的用户模板，附当前问题；系统模板与近期历史保持独立角色。`build_prompt()` 保留字符串兼容接口，可追加显式传入的 SkillSpec.prompt_fragment。图的 prepare 节点准备可序列化消息与 citations，API负责真实生成，结束帧携带引用。

Document 元数据要求 doc_id、source、chunk_index；检索候选转换为可序列化 dict，避免把框架对象直接塞入图状态。前端在 done 后显示来源、文档 ID 和分数。

## 业务流程

问题 → 召回压缩 → 拒答判定 → 图 prepare → 构建 prompt → 模型生成 → token 输出 → done 带候选引用 → 前端展示依据。

## 难度与亮点

难点是来源字段从索引到界面的连续性。亮点是控制流、prompt 与流传输职责分开，引用随同本轮结果交付。提供来源是可追踪基础，并不等于自动证明回答正确。

## 关联功能

依赖 [F05 元数据](./F05-knowledge-ingestion.md)、[F07 检索](./F07-hybrid-retrieval.md)、[F09 拒答](./F09-refusal-policy.md)、[F03 生成](./F03-chat-model.md)；经 [F10 SSE](./F10-sse-chat.md) 发送。

## 当前边界与完善方向

citations 当前取自检索命中列表，未对应每条结论，也未验证模型实际使用这些证据。[F23](./F23-dialogue-context.md) 已把近期历史接入生成，但检索仍只使用当前问题，不能据此声称完整指代理解。前端引用来源用 innerHTML 拼接，应改安全文本节点或转义，不能直接展示不可信来源。未来加入证据片段、政策版本与访问授权。

## 接口与数据表

接口：`POST /api/chat` 的token与done.citations；内部 build_prompt/answer。直接表：无；通过F13间接记录sessions/session_messages，来源从F05元数据和F06集合获得，当前无独立引用表。

## 源码与验证入口

- [prompt 与 Retrieved 处理](../../backend/src/cs_framework/pipeline.py)、[prepare 节点](../../backend/src/cs_framework/graph.py)、[引用显示](../../frontend/dist/ai-cs-bot.js)。
- [prompt 测试](../../backend/tests/test_pipeline.py)、[引用评测判分](../../backend/evals/run.py)。
