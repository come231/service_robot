# F21 提交前三阶段质量门禁

> 状态：脚本已实现，测试／构建／启动分别验证；完整门禁是否通过以本轮报告为准。难度：4/5。日期：2026-11-28。

## 功能作用

每次提交前依次执行测试、构建与从产物启动验收；任何失败或跳过停止后续阶段，避免只凭局部成功就提交。

## 实现方式与技术

Python标准库实现子进程管理、JUnit解析、ZIP与哈希、HTTP请求和JSON报告；复用现有pytest与离线评测，Node.js仅用于JS语法检查。完整门禁固定三个阶段，开始时覆盖旧报告，完成前后检查Git输入指纹。

pytest结果钩子直接检查wasxfail，避免单用例strict=False的XPASS在JUnit中伪装为普通通过；JUnit再拒绝普通跳过、失败和无用例。

构建只收录允许的应用源码、非秘密配置与静态文件；从同一ZIP解包启动离线后端与静态服务，验证真正的HTTP/SSE响应，结束清理自有进程。可选Git hook重新运行门禁，未默认安装。

## 业务流程

核对规格与暂存范围 → 全量Python测试且无跳过 → 构建ZIP → 解包启动 → 检查健康、索引、作答引用、拒答与人工恢复、前端HTTP → 比对输入未变 → passed；否则failed且后续not_run，禁止提交。

## 难度与亮点

难点是成功退出码不一定代表测试全执行，以及工作区／构建产物／提交内容可能不同。亮点是严格检查JUnit、构建哈希、真实进程专属就绪标识与输入指纹，并清晰区别离线冒烟和生产验证。

## 关联功能

扩展 [F20 测试与评测](./F20-testing-evaluation.md)，启动验收覆盖 [F10 SSE](./F10-sse-chat.md)、[F12 人工](./F12-human-handoff.md) 和 [F17 组件静态资源](./F17-web-component.md)。规则由 [precommit-quality](../../skills/precommit-quality/SKILL.md) 执行。

## 接口与数据表

没有新增HTTP接口或业务表。CLI与报告契约、业务梳理、失败规则见 [design.md](./F21-precommit-quality/design.md)；[schema.sql](./F21-precommit-quality/schema.sql) 留存不涉及DDL的结论。报告／日志／ZIP位于被忽略的 `.quality/`。

## 当前边界与完善方向

严格门禁会因既有Milvus测试跳过而受阻，不能放宽为成功。构建包不含依赖，不是wheel／安装包；静态检查不替代浏览器。可选hook未安装时不宣称Git已自动拦截；报告不是防篡改认证。后续在CI复用并按真实部署增加专项验证。

## 源码与验证入口

- [总入口](../../scripts/precommit_check.py)、[测试](../../scripts/test_python.py)、[构建](../../scripts/build_project.py)、[启动](../../scripts/smoke_service.py)、[阶段控制](../../scripts/quality_common.py)。
- [工具回归](../../scripts/tests/test_quality_gate.py)、[使用说明](../提交前检查.md)；业务功能细节不由本门禁重新实现。
