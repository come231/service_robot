# F27 PR持续集成与Copilot审查

> 状态：GitHub PR #5已触发，旧MinIO镜像拉取失败已复现；修复配置经本地验证后仍需远程重跑。难度：4/5。更新：2026-12-03。

## 功能作用

PR创建／更新和受支持分支Push对源commit执行测试、构建及产物启动验收。Copilot原生审查独立触发并记录PR评论，不作为第四个串行Actions阶段。

## 实现方式与技术

三阶段复用F21，以源SHA、代码指纹、运行ID和ZIP哈希约束。GitHub托管执行器仅有contents:read；Milvus 2.6.25嵌入etcd并使用本地存储，避免拉取已不可用的外部MinIO镜像。Copilot通过平台规则和仓库中文指引审查，不向测试步骤注入模型密钥。

## 业务流程

PR事件 → 源commit检出 → 启动测试Milvus → 严格测试 → ZIP构建 → HTTP/SSE验收 → 归档证据与清理。Copilot通过独立平台事件发起审查，追加push需开启Review new pushes。必需CI检查和审查对话处理要求另由平台规则约束。

## 难度与亮点

难点是不同阶段可能复用错误代码或产物，以及共享测试服务相互干扰。阶段前置状态、输入哈希、产物校验和测试锁共同约束，避免只把三条命令摆在界面上。

## 接口与数据表

无关系表或新业务HTTP接口。CLI、状态文件与运行限制见 [设计](./F27-ci-quality/design.md)和 [SQL说明](./F27-ci-quality/schema.sql)。

## 关联与边界

复用 [F21](./F21-precommit-quality.md)，不改变本地提交规则；其他功能分支需合入CI配置。GitHub已配置证据上传；依赖锁、生产部署、外部S3验证仍不在当前范围。Gitee自建模型审查代码保留兼容，不能把其high/critical阻断规则当作Copilot行为。

## 源码与验证入口

[GitHub配置](../../.github/workflows/quality.yml)、[测试服务](../../ci/milvus-compose.yml)、[阶段适配](../../scripts/ci_stage.py)、[Copilot指引](../../.github/copilot-instructions.md)、[门禁测试](../../scripts/tests/test_ci_stage.py)、[启用说明](../CI配置说明.md)。
