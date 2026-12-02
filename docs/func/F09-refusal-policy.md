# F09 空库、低分与模型不可用拒答

> 状态：规则已实现；低分规则需显式配置并标定。难度：3/5。核对日期：2026-11-28；源码核对。

## 功能作用

区分正常作答与资料不足，避免无法作答时仍伪装为正常答案；模型尚未输出正文就不可用时也返回受控拒答。

## 实现方式与技术

`RagPipeline.judge()` 在结果为空时返回 `no_hit`，设置 min_score 后检查首条分数并返回 `low_score`。默认 min_score 为 None，不启用分数门槛。图路由优先人工，再判拒答，最后生成。

API 发 refusal 帧与 `done(stage=refused)`，记录占位消息并在规则拒答路径统计次数。模型零 token 失败走 `model_unavailable`，属于不同原因。

## 业务流程

召回／压缩 → 判断是否人工接管 → 无命中或低分 → refusal 原因与分数 → 写历史／适用统计 → done；满足条件才进入生成。

## 难度与亮点

难点是判断“证据不足”，不只是判断数据库非空。亮点是业务拒答有独立语义，且没有把不同检索器的分数混为统一概率。规则简单、可复现，但需要业务标定才能可靠。

## 关联功能

受 [F07 检索分数](./F07-hybrid-retrieval.md) 影响；与 [F12 人工](./F12-human-handoff.md) 有优先级关系；与 [F11 模型故障](./F11-error-degradation.md) 共享 refusal 事件；由 [F20 评测](./F20-testing-evaluation.md) 验证。

## 当前边界与完善方向

最小黄金集仅覆盖空库拒答；非空库通常能召回内容，不能保证识别无答案。RRF／BM25／dense 的阈值不可通用。模型不可用拒答路径未调用 record_refusal，管理端计数口径不完整。应加入证据充分性、澄清、冲突规则及分类统计。

## 接口与数据表

接口：judge及 `POST /api/chat` 的refusal/done帧。直接表：无；规则拒答通过F13更新session_messages和sessions.refusal_count；模型故障路径的统计差异见本篇边界。

## 源码与验证入口

- [judge](../../backend/src/cs_framework/pipeline.py)、[路由](../../backend/src/cs_framework/graph.py)、[拒答事件](../../backend/src/cs_framework/api/app.py)。
- [低分规则测试](../../backend/tests/test_pipeline.py)、[空库与模型故障测试](../../backend/tests/test_api.py)、[黄金集](../../backend/evals/cases.jsonl)。
