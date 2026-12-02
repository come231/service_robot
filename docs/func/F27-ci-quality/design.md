# F27 Gitee三阶段CI设计

## 2026-12-03 Milvus启动失败修复规格（实现前）

PR #5的运行46933199285在拉取minio/minio时被拒绝，本地用同配置复现；Quay候选标签也未能通过公开manifest检查。因此不添加Docker凭据或跳过集成测试。

CI改用官方支持的Milvus单容器模式：固定milvusdb/milvus:v2.6.25，嵌入etcd、本地存储，移除外部MinIO和etcd镜像。嵌入配置在ci/embed-etcd.yml，临时数据卷按Compose项目隔离。默认端口仍为127.0.0.1:19530，可通过CI_MILVUS_PORT覆盖以便无冲突复现。该模式只验证Milvus客户端读写，不再覆盖外部S3服务。

验收：保留原镜像拉取失败证据，实际启动新Compose、执行新容器向量写入/召回/删除检查；最终严格测试→构建→产物启动全部通过才提交。无新增业务接口或数据库表，SQL仍无DDL。CI失败时额外打印容器状态和日志，保留原始非零退出码。

## GitHub迁移扩展规格（2026-12-02，编码前）

使用GitHub托管Ubuntu执行器：pull_request创建、追加提交、重新打开与ready_for_review触发前三步；push保留三步。检出精确源SHA，Milvus通过固定版本Compose在每次临时机器启动，按原严格规则测试、构建、产物启动，始终上传诊断产物。

按用户追加要求，AI使用GitHub原生Copilot Code Review，通过仓库ruleset自动请求并开启Review new pushes。审查评论由Copilot保存在PR原生review中，不使用自建模型API或Gitee评论脚本。Copilot与Actions独立触发，不能承诺严格排在启动验收之后；原先自建模型第四阶段方案在GitHub不实施。

新增.github/workflows/quality.yml、ci/milvus-compose.yml和.github/copilot-instructions.md；无新增业务CLI、数据库或DDL。Actions仅contents:read，不需模型密钥。Copilot原生意见不等于自建high/critical门禁；通过平台要求解决审查对话并保留人工确认。需账号具备相应Copilot权益、管理员开启自动审查和保护规则，再实测新建PR与追加commit。旧Gitee配置保留作为历史兼容。

> 2026-11-28，开发前规格。用户已确认使用当前Python构建，而非Maven。

业务：代码推送触发，先全量严格测试，再生成应用ZIP，最后从该ZIP启动并验收HTTP/SSE；任一失败不进入下阶段。不部署生产，不读取模型key，不把平台未启用说成CI已运行。

数据：无业务表。schema.sql记录无DDL。按平台唯一构建ID保存.quality/ci/下JSON状态、JUnit、产物与日志。状态固定tests/build/service，绑定代码指纹、commit及构建产物哈希，禁止跳阶段、跨构建复用、改源码后继续和替换ZIP。

接口：scripts/ci_stage.py tests|build|service --run-id ID --commit SHA。成功0失败1；非法参数非零。复用test_python/build_project/smoke_service的实际实现，不复制业务测试。

部署约束：Gitee Go shell@agent专用Linux主机组仅包含一台测试主机；预先有Python3.12、Node、Git、flock、Milvus及只读仓库凭据。流水线每次为精确commit创建独立detached worktree和venv，三阶段共享同一目录。Milvus已有测试使用固定集合，因此测试阶段用主机锁串行。平台只启用可信push，不启用外部PR执行。

验收：顺序拒绝、输入变化拒绝、ZIP篡改拒绝、失败不放行；本地三阶段实际执行；YAML结构与官方插件语法核对。远程主机绑定及平台运行是单独待验证项。

测试临时目录使用每次运行创建的独立basetemp，避免共享Windows pytest用户目录的所有权或跨运行清理冲突；这只改变隔离位置，不改变测试和跳过判定。

## 2026-12-02 PR与AI审查扩展（开发前规格）

原push流程独立保留；quality.yml变为PR创建／更新触发，测试GITEE_SOURCE_COMMIT而非代表目标提交的GITEE_COMMIT。目标提交一并记录。只执行源提交可在本仓库远程功能分支找到的可信内部PR；fork新代码拒绝，不把它交给带凭据的测试主机。

增加第四阶段AI审查：独立主机组、管理员固定安装的脚本，不执行PR中的审查脚本；通过Gitee API读取精确PR元数据和patch，调用显式配置的OpenAI兼容接口，校验JSON结论及变更行位置，保存review.json／review.md，使用专门评论凭据向PR写总结评论。模型与评论密钥只注入审查主机，不注入前三阶段或全局流水线变量。

缺配置、空/截断patch、超预算、无效模型JSON、陈旧提交或评论失败均不放行；high/critical问题记录评论后使AI阶段失败。模型仅提供辅助审查，不作为正确性或安全保证。每次输出绑定source/target SHA；发布评论前再次核对PR最新提交，旧任务不能给新commit标绿。

新增接口：可信ci/pr_checkout.py准备内部源提交；可信ci/ai_review.py执行审查与评论。均为文件／CLI接口，无数据库、无DDL。平台启用、机器人评论权限、分支保护与真实模型连接必须单独验证；没有实际PR运行证据不能声称已保证线上触发。
