# F27 PR四阶段持续集成与AI审查

> 状态：PR／Push配置与AI审查实现已补齐；平台启用、真实模型和评论联调待验证。难度：4/5。更新：2026-12-02。

## 功能作用

PR创建／更新时对源commit执行测试、构建、产物启动验收和AI审查，记录评论；Push独立保留三步。

## 实现方式与技术

前三阶段复用F21，以源SHA、代码指纹、运行ID和ZIP哈希约束。PR准备脚本验证内部来源，第四阶段在独立可信主机通过API取patch、调用兼容模型、校验问题位置并写PR评论，密钥不进入PR测试。

## 业务流程

PR事件 → 源commit检出 → 严格测试 → ZIP构建 → HTTP/SSE验收 → AI审查 → 复核最新提交 → 记录评论。high/critical、失联或陈旧结果均不放行；平台启用和必需检查另需配置。

## 难度与亮点

难点是不同阶段可能复用错误代码或产物，以及共享测试服务相互干扰。阶段前置状态、输入哈希、产物校验和测试锁共同约束，避免只把三条命令摆在界面上。

## 接口与数据表

无关系表或新业务HTTP接口。CLI、状态文件与运行限制见 [设计](./F27-ci-quality/design.md)和 [SQL说明](./F27-ci-quality/schema.sql)。

## 关联与边界

复用 [F21](./F21-precommit-quality.md)，不改变其本地提交规则；当前分支不自动合并F23～F26，其他分支需要合并CI配置后才能继承。本地验证不证明远程平台通过，依赖锁、制品上传与正式部署仍是后续工作。

## 源码与验证入口

[PR配置](../../.workflow/quality.yml)、[Push配置](../../.workflow/quality-push.yml)、[阶段适配](../../scripts/ci_stage.py)、[AI审查器](../../ci/ai_review.py)、[审查测试](../../scripts/tests/test_ai_review.py)、[源提交测试](../../scripts/tests/test_pr_checkout.py)、[启用说明](../CI配置说明.md)。
