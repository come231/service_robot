# F28 运行记录与事件持久化

> 状态：Python仓储基础已实现；未接入聊天HTTP、Runtime执行器或前端订阅。难度：4/5。更新：2026-12-03。

## 作用与业务流程

为商城、运维和外部Agent接入提供共同的运行元数据：一次提交创建一个Run，重复提交复用原Run，执行进度以有序事件保留。重新打开仓储可以读取运行快照和按游标重放事件，不依赖一次HTTP连接的存活。

可信应用层确定项目、助手、用户和会话作用域 → 携带幂等key创建queued运行 → 执行器以版本号推进running → 追加文本/证据/进度事件 → 推进终态 → 客户端通过未来通道查询快照及重放事件。本模块负责持久化，不负责启动执行器；读取事件不会重启工作。

## 实现方式与技术

核心数据类仅使用Python标准库，无供应商SDK依赖。SQLite独立数据库使用WAL、短事务与外键；BEGIN IMMEDIATE和作用域唯一约束使并发重试只创建一个Run。规范化请求JSON及SHA256检测同key不同输入，JSON对象拒绝非字符串key、隐式元组转换和非有限浮点数。

每个状态转换/业务事件都校验expected_version，状态元数据和对应事件原子提交。version与事件seq同步递增；旧版本写入冲突、写事件失败回滚、终态不能被重新激活。每次操作独立连接，支持受控线程池中的多连接访问，不共享跨线程SQLite连接。

建表SQL只有[设计目录](./F28-run-event-store/schema.sql)这一份权威源。构建脚本自动复制为包内run_store.sql；打包测试和启动门禁在无docs目录的解包环境中实际创建及重开数据库。

## 接口与数据表

无新增HTTP接口。公共Python接口、输入限制、错误、事务和完整状态图见[设计](./F28-run-event-store/design.md)。

| 接口 | 作用 |
|---|---|
| create(scope, request, idempotency_key) | 返回运行和是否新建标志；相同key不同输入拒绝 |
| get(scope, run_id) | 查询作用域内快照；越界与不存在统一RunNotFound |
| transition(..., expected_version) | 合法状态流转和版本校验 |
| append_event(..., expected_version) | running期间追加白名单业务事件 |
| events(..., after_seq, limit) | 按序分页重放；limit为1～200 |

| 表 | 职责与约束 |
|---|---|
| assistant_runs | 四维作用域、输入快照、幂等key、运行状态和版本；作用域+key唯一 |
| run_events | 外键关联运行、递增seq、类型和JSON内容；run_id+seq唯一，无删除接口 |

数据库使用专用新文件，schema版本为1，未知版本拒绝打开，不迁移或覆盖旧消息/checkpoint数据库。

## 使用示例

在已配置backend/src导入路径的Python环境中：

```python
from cs_framework.domain.runs import RunRequest, RunScope
from cs_framework.persistence.run_store import SqliteRunStore

store = SqliteRunStore("data/runtime.sqlite3")
scope = RunScope("commerce", "support", "user-1", "conversation-1")
run, created = store.create(scope, RunRequest("查询订单进度", "builtin"), "submission-1")
running = store.transition(scope, run.id, "running", expected_version=run.version)
event = store.append_event(scope, run.id, "progress.updated", {"step": "received"},
                           expected_version=running.version)
snapshot = store.get(scope, run.id)
replay = store.events(scope, run.id, after_seq=event.seq)
```

示例只记录进度，不会实际查询订单。scope必须来自经过认证和对象授权的服务端调用方，不能将客户端填写这些字段视为已授权。

## 难点、亮点与边界

重点是让幂等、状态、事件序号和事务回滚彼此一致，而不只是保存一份任务JSON。并发创建、CAS竞争及SQLite故障注入测试验证了可观察行为。运行记录、聊天历史和图checkpoint分开，避免将数据库持久化误解为外部副作用exactly-once或安全恢复执行。

当前没有后台调度、租约、恢复执行、取消外部调用、审批授权、HTTP/SSE重连、保留期清理、内容加密或生产身份体系。waiting_approval只是状态。SQLite适用于本机文件，锁等待超过5秒会抛数据库错误，调用方需处理；多机部署应另实现仓储。上下文与事件可能含业务数据，调用方须最小化内容并控制数据库文件权限。

## 关联与验证

关联[F13聊天记忆](./F13-session-memory.md)、[F12人工接管](./F12-human-handoff.md)与[F27 CI](./F27-ci-quality.md)。后续Runtime和v1服务复用此基础；当前旧聊天不自动生成Run记录。

- [领域类型](../../backend/src/cs_framework/domain/runs.py)、[SQLite仓储](../../backend/src/cs_framework/persistence/run_store.py)。
- [业务与并发测试](../../backend/tests/test_run_store.py)、[产物独立运行测试](../../scripts/tests/test_run_store_package.py)：本轮专项40项通过，包含重开、作用域、幂等、重放、终态、CAS和回滚。
- [构建](../../scripts/build_project.py)及[产物启动](../../scripts/smoke_service.py)额外验证包内SQL和运行记录持久化。最终全量门禁与线上CI以当次执行报告为准，真实模型不在本轮范围。
