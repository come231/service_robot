# F16 运行自描述、管理查询与仪表盘雏形

> 状态：公共诊断与管理查询已接通；F24提供最小管理员门禁，仍不是完整后台。难度：3/5。核对日期：2026-11-28；管理专项63项通过。

## 功能作用

查看当前模型、向量后端、扩展点、索引情况与消息统计，减少出现“答不出但不知道原因”的排查成本。

## 实现方式与技术

FastAPI 公共接口含 `/api/health`、`/api/config`、`/api/extensions`、`/api/store/stats`、`/api/functions` 和 `/api/skills`。应用状态保存 pipeline、stack、registry 与索引报告，查询时组装快照。

admin.py 声明 dashboard、sessions 查询／删除／改名、models、rag、knowledge、prompts 与 security-events 路由；数据主要来自 SqliteMemory 与现有模块自描述。现已使用FastAPI Request注入；全部管理路由由F24的Bearer依赖保护，CS_ADMIN_TOKEN未配置则默认禁用。

## 业务流程

运维／开发者请求诊断 → 读取实际装配与数据库状态 → 返回配置与失败原因；管理路由目标流程为鉴权 → 获取 Request.app → 业务模块查询，Request注入和共享管理员令牌门禁已由F24实现。

## 难度与亮点

难点是解释配置与真实实例的差异。亮点是提供占位原因、数据落点和索引错误，而非只返回一个健康布尔值。管理视图已有后端查询基础，但尚无管理端 SPA。

## 关联功能

聚合 [F02 配置](./F02-model-configuration.md)、[F05 索引](./F05-knowledge-ingestion.md)、[F06 存储](./F06-vector-storage.md)、[F13 会话](./F13-session-memory.md) 与 [F14 安全事件](./F14-tool-gateway.md)。

## 当前边界与完善方向

health 的 ok 不证明模型和索引可服务；部分 ready 为配置就绪而非实时探测。统计“转人工率／拒答率”用次数除会话数，可超过 100%，不是业务解决率。大部分配置接口只读，不能称支持在线编辑。Request和最小鉴权已修复；仍需完善统计口径、对象归属与后台UI；索引条目计数也不等于原文档数。

## 接口与数据表

公共GET：health/config/extensions/store/stats/functions/skills；管理前缀 `/api/admin` 下有GET dashboard、sessions、sessions/{thread_id}、models、rag、knowledge/stats、prompts、functions、skills、security-events；DELETE/PATCH sessions/{thread_id}；POST knowledge/index；公共装配另有POST /api/admin/index。访问状态码与Request修复见F24。无专属管理表；读写F13两表、读F06集合和F14内存事件，不拥有这些结构。

## 源码与验证入口

- [公共诊断](../../backend/src/cs_framework/api/app.py)、[管理路由](../../backend/src/cs_framework/api/admin.py)、[统计查询](../../backend/src/cs_framework/impl/memory_sqlite.py)。
- [公共 API 测试](../../backend/tests/test_api.py)；[管理专项测试](../../backend/tests/test_admin_access.py)覆盖全部管理路由与认证失败分支。
