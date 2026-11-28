# F20 契约测试、接口回归与黄金评测

> 状态：验证入口已实现；覆盖面仍为原型规模。难度：4/5。核对日期：2026-11-28；本轮未执行 pytest、浏览器或实时模型评测。

## 功能作用

分别检查扩展实现是否遵守契约、主流程是否回归、给定资料上的回答是否满足预期，降低修改框架后静默退化的概率。

## 实现方式与技术

pytest 覆盖 API、管线、网关、配置、模型适配与存储；契约测试遍历登记实现，AST 分层检查限制接口导入与 impl 互相依赖。可注入 fake provider 复现空帧、超时与错误，避免所有测试都依赖真实网络。

evals 从 JSONL 加载 11 条黄金用例，用 FastAPI TestClient 请求 SSE；根据 stage、必须包含／禁止包含短事实及来源判分。默认占位生成＋哈希向量＋内存 Qdrant；live 检查真实适配器就绪再请求。三份 HTML 回归页在真实浏览器验证前端行为。

## 业务流程

代码变更 → 契约／单元／接口回归 → 离线黄金烟测 → 按改动运行浏览器页 → 有条件时真实模型／服务集成 → 记录环境、通过、失败、跳过与证据。

## 难度与亮点

难点是把“机制正确”与“模型质量”分开。亮点是契约可执行、假供应商可复现故障、评测退出码可用于门禁。现有检查是基础，不应把用例数量当作业务覆盖率。

## 关联功能

覆盖 [F01 注册](./F01-extension-registry.md)、[F07 检索](./F07-hybrid-retrieval.md)、[F09 拒答](./F09-refusal-policy.md)、[F11 异常](./F11-error-degradation.md) 及前端 [F18](./F18-robot-avatar.md)、[F19](./F19-launcher-drag.md)。

## 当前边界与完善方向

黄金集是受控短文本夹具，主要证明单轮流程，不代表真实业务效果。live 评测仍使用内存 Qdrant，不证明真实 Milvus 集成；包含真实适配类的 fake 测试也不等于真实网络。新增 SQLite 管理、模板接线、跨项目、外部 Agent、独立 2D 和任务恢复尚需专门测试。本轮不把 README 历史成绩作为重新执行的结果。

## 接口与数据表

接口：pytest CLI、`python -m evals.run`、浏览器回归页；评测调用现有chat接口，不新增生产端点。无评测业务表；JSONL夹具与控制台报告不是线上数据，测试使用临时或专用测试存储。提交门禁报告归F21。

## 源码与验证入口

- [pytest 配置](../../backend/pyproject.toml)、[契约测试目录入口](../../backend/tests/contract/test_extension_points.py)、[评测运行器](../../backend/evals/run.py)、[评测说明](../../backend/evals/README.md)。
- 可在 backend 执行 `../.venv/Scripts/python.exe -m pytest -q`、`../.venv/Scripts/python.exe -m evals.run`；真实验证需另确认环境与费用条件。
