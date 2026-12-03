# F28 运行记录与事件仓储设计

> 2026-12-03，编码前规格。M1第一项纵向基础能力；分支codex/feat/run-event-store。

## 业务与边界

宿主未来提交一次任务时，运行创建和订阅应分离：重复请求返回同一个运行，状态与事件落库，重建仓储后可继续读取。作用域为服务端确定的project_id、assistant_id、subject_id、conversation_id；调用方必须先验证身份和对象归属，本模块不把客户端自报的scope当作认证。

本轮提供Python仓储接口与SQLite实现，不新增HTTP路由、不启动模型或工具、不接管旧/api/chat。后续Runtime/v1接口复用此仓储；不宣称已实现后台执行、审批授权、任务恢复执行或生产多租户认证。

## 接口契约与测试边界

公共边界为SqliteRunStore，测试通过create/get/transition/append_event/events和重建实例观察结果，不依赖私有实现。

- create(scope, request, idempotency_key) → (RunRecord, created)：同作用域与key只创建一次，相同业务输入返回原运行，不同输入抛RunConflict。
- get(scope, run_id) → RunRecord：不同作用域或不存在统一RunNotFound，不泄露跨项目对象。
- transition(scope, run_id, status, expected_version) → RunRecord：乐观版本比较；状态和状态事件同事务提交。版本不符RunConflict，非法流转InvalidTransition。
- append_event(scope, run_id, event_type, payload, expected_version) → RunEvent：仅running状态可追加业务事件；事件类型白名单，保留run.created/run.status_changed由仓储写入。
- events(scope, run_id, after_seq=0, limit=100) → list[RunEvent]：按seq升序分页，limit为1～200，游标超过当前版本拒绝；读订阅不创建或启动运行。

标识和幂等key为1～128字符ASCII标识（字母数字开头，允许_.:-）；message非空且最多16000字符。context/payload为JSON对象，UTF-8序列化最多32768字节，拒绝NaN等非标准JSON。版本、游标和limit必须是整数且拒绝bool。核心类型不引用供应商SDK。

## 状态与事务

queued → running/failed/cancelled；running → waiting_input/waiting_approval/succeeded/failed/cancelled；waiting_input/waiting_approval → running/failed/cancelled。终态succeeded/failed/cancelled不可再变更或追加业务事件。waiting_approval仅是状态，不提供批准动作或执行权限。

首次创建原子写入queued运行及seq=1的run.created。每次追加或状态转换令version加1，事件seq等于新version。SQLite BEGIN IMMEDIATE串行化写入，CAS拒绝并发旧版本，避免跨进程重复建Run和重复seq。事件与运行元数据共享提交/回滚；这不提供外部副作用exactly-once。

## 数据与SQL

SQLite独立新文件，不能复用旧消息或checkpoint数据库；无旧数据迁移。本轮schema_version为PRAGMA user_version=1，拒绝未知版本，不自动降级。

- assistant_runs：UUID主键、四维作用域、runtime_key、idempotency_key、规范化request_json及SHA256、status、version、UTC创建/更新时间。作用域+幂等key唯一。
- run_events：UUID主键、run_id外键、seq、event_type、payload_json、UTC创建时间；run_id+seq唯一。读取按该唯一索引分页。外键ON DELETE RESTRICT，无删除API，保留策略后续实现。

[schema.sql](./schema.sql)是唯一建表源；开发从该文件加载，构建时复制为包内只读run_store.sql，不维护第二份手写DDL。应用ZIP启动检查必须验证包内SQL可在没有docs目录的环境创建并重读运行。

不记录认证密钥，不主动保存宿主全量上下文；调用方应最小化输入并定义保留期。WAL和5秒busy timeout适用于单机SQLite，不适用于网络文件系统或多机共享。

## 验收

覆盖持久化重开、幂等冲突、作用域隔离、状态与终态约束、游标重放、并发幂等创建与CAS、非法JSON/参数、失败不产生额外事件。最终执行全量测试→构建→产物启动，推送功能分支并等待线上CI；PR由用户手动创建。
