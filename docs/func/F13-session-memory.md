# F13 会话记忆持久化与查询

> 状态：SQLite 实现已注册为默认记忆；管理查询接口仍有待修复接线。难度：3/5。核对日期：2026-11-28；未新建运行数据库验证。

## 功能作用

保存用户、助手和人工的消息记录，支持后续消息获取历史，并为会话列表和统计提供数据。

## 实现方式与技术

`SqliteMemory` 使用 sqlite3、WAL 和 thread-local connection。sessions 保存元信息，session_messages 保存消息；append 插入消息并 UPSERT 元信息，history 按倒序取最近若干条后恢复时间顺序。

支持 list_sessions、session_detail、delete_session、update_title 和统计方法。InProcMemory 与 NullMemory 是替换实现。此记忆与 LangGraph checkpoint 分开：前者是消息记录，后者保存图恢复状态。

## 业务流程

thread_id → 查询近期历史 → 追加用户消息 → 图据历史判重复并将允许角色历史交给生成 → 追加助手／人工结果 → 更新会话元信息 → 管理查询。

## 难度与亮点

难点是消息和元信息一致、线程连接管理，以及区分“历史存储”和“推理上下文”。亮点是可以不改主流程替换记忆实现，单机重启后消息具备保留基础。

## 关联功能

服务 [F10 对话](./F10-sse-chat.md)、[F12 人工](./F12-human-handoff.md)、[F16 管理](./F16-admin-diagnostics.md)。经 [F23](./F23-dialogue-context.md) 已贯通历史生成输入。

## 当前边界与完善方向

当前没有用户归属与项目隔离；生成侧使用有预算的近期历史，不等于实现长期记忆或检索改写。SqliteMemory 的 maxlen 尚未实际裁剪，meta 参数未持久化；列表支持消息内容搜索而 session_count 只搜 ID，分页总数可能不一致。删消息不清 LangGraph checkpoint。下一步统一删除、补分页口径和数据库迁移，再考虑生产存储。

## 接口与数据表

内部接口：MemoryStore.append/history与SqliteMemory管理方法；HTTP会话管理由F16暴露且尚有接线缺口。直接表：sessions与session_messages，外层thread_id关联会话；当前建表未声明二者外键。见 [现有表结构留存](./F13-session-memory/schema.sql)，该文件是源码快照，不会自动执行迁移；图checkpoint表归F12。

## 源码与验证入口

- [SQLite 实现](../../backend/src/cs_framework/impl/memory_sqlite.py)、[其他记忆](../../backend/src/cs_framework/impl/memory.py)、[默认选择](../../backend/src/cs_framework/pipeline.py)。
- [会话续传与人工接口测试](../../backend/tests/test_api.py) 只能说明相关路径；当前测试目录未见 SqliteMemory 管理方法的专门测试。
