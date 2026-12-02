# F24 管理接口Request注入与管理员访问门禁

> 状态：已实现，专项63项通过；完整门禁结果见本轮证据。难度：3/5。日期：2026-11-28。

## 功能作用

将管理路由从缺少访问控制和错误Request解析的雏形推进为可明确启用的服务端管理入口。默认关闭管理功能，普通聊天与健康接口继续可访问。

## 实现方式与技术

应用构建时读取环境变量CS_ADMIN_TOKEN；管理员发送Authorization: Bearer凭据。FastAPI Depends为管理router统一挂载依赖，旧/api/admin/index单独使用相同依赖；secrets.compare_digest比较UTF-8凭据。admin.py以Request注入请求，不再声明request查询参数。

管理未启用503；缺少或错误认证方案401并返回WWW-Authenticate；错误令牌403。管理索引和提示词错误使用固定安全描述；安全事件隐藏原始参数和未知工具名，避免回显攻击者输入。

## 业务流程

配置环境并启动 → 请求管理路由 → 检查是否启用 → 检查Bearer与令牌 → 正确才执行原管理处理；错误在读取业务数据或执行索引前拒绝。令牌变更需要重新构建应用／重启。

## 接口与数据表

覆盖全部14项管理操作，包括dashboard、sessions CRUD、models、rag、knowledge/index、knowledge/stats、prompts、functions、skills、security-events和旧index。没有新数据表；[设计](./F24-admin-access/design.md)与[无DDL说明](./F24-admin-access/schema.sql)留存业务、状态码和边界。

## 难度与亮点

关键是新旧路由使用同一个安全判定且默认拒绝，避免遗漏历史索引入口。路由清单测试从OpenAPI核对完整覆盖；公开接口回归确认没有误禁聊天。正确Request注入同时修复管理查询实际不可用问题。

## 关联功能

保护 [F16管理诊断](./F16-admin-diagnostics.md)，间接访问 [F13会话数据](./F13-session-memory.md) 和 [F05知识索引](./F05-knowledge-ingestion.md)。

## 当前边界与完善方向

这是一部署共享管理员令牌，不是完整用户身份、RBAC、会话对象归属、持久审计或细粒度生产变更审批。管理索引仍可操作管理员指定的服务器路径，必须保管令牌并在生产使用TLS与受控网络。公开config等自描述接口未纳入本功能，后续应按部署隐私策略决定范围。

## 源码与验证入口

- [认证依赖](../../backend/src/cs_framework/api/admin_auth.py)、[管理路由](../../backend/src/cs_framework/api/admin.py)、[旧index接线](../../backend/src/cs_framework/api/app.py)。
- [专项HTTP测试](../../backend/tests/test_admin_access.py)：63项通过；初始测试观察到60失败／1通过后实施修复。
