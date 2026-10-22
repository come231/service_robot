# 项目推进待办

按优先级排列。每项只有在验收标准被实测满足后才能勾掉。优先级来自 `README.md`「已知缺口」与 v3 §6 风险表。

状态标记：`[ ]` 未完成 / `[x]` 已完成（注明日期与证据）/ `[?]` 需用户决策 / `[-]` 明确不做。

## P0 · 阻塞性（当前功能实际不可用）

- [ ] **PromptLoader 接入 build_prompt**（2026-10-22 定为 P0）
  - 现状：`app.state.prompt_loader` 已加载，`prompts.toml` 已编写，但 `RagPipeline.build_prompt()` 仍硬编码 `"你是一个客服助手。只依据 <context> 内的资料作答。"`——提示词配置系统是**死代码**。
  - 做法：RagPipeline 持有 prompt_loader 引用（或从 app.state 传入）；`build_prompt()` 从 loader 取模板而非硬编码；保留硬编码为 fallback。
  - 验收：改 prompts.toml 后，实际生成 prompt 随之变化；不配或加载失败时退回硬编码默认值；测试覆盖两条路径。

## P1 · 高价值（打通已有基础设施）

- [x] **SQLite 会话记忆（缺口 5 / H1）**（2026-10-21，已实现未提交）
  - 证据：`backend/src/cs_framework/impl/memory_sqlite.py` — 持久化会话/消息；管理端方法（list_sessions/session_count/session_detail/delete_session/update_title）；统计方法（stats/record_handoff/record_refusal）；已在 profiles.py 注册为 "sqlite"；PipelineConfig.memory 默认值已改为 "sqlite"。

- [x] **管理端 API 只读端点**（2026-10-21，已实现未提交）
  - 证据：`backend/src/cs_framework/api/admin.py` — 11 个端点（dashboard/sessions CRUD/models/rag/knowledge/prompts/functions/skills/security-events）；已挂载到 app。

- [x] **提示词模板化**（2026-10-21，已实现未提交）
  - 证据：`backend/config/prompts.toml` + `backend/src/cs_framework/prompts.py`（PromptLoader）；已挂载到 app.state；⚠ 但 Pipeline 未接入（见 P0）。

- [x] **统计埋点**（2026-10-21，已实现未提交）
  - 证据：转人工自动 `record_handoff()`；拒答自动 `record_refusal()`。

- [x] **最小黄金评测集（风险 #7 / 缺口 6）**（2026-10-19）
  - 证据：11 条用例；离线 11/11、`--live` 11/11；完整套件 136 passed / 4 skipped。

- [x] **流式生成段的降级路径（H6 / 一期验收物 5）**（2026-10-19）
  - 证据：未吐字→受控拒答，已吐字→受控 error 帧；HTTP 均为 200；138 passed / 4 skipped。

- [ ] **min_score 全链路打通**
  - 做法：① `build_stack` 传 min_score 到 PipelineConfig（目前只在默认值生效）；② `models.toml` 加 `[rag]` 段配置 min_score；③ 补低分拒答与默认关闭两组测试。
  - 验收：配置阈值后低分命中走 `low_score` 拒答；不配置时行为不变。

- [ ] **配置写操作（CLI 驱动）**
  - 提示词写操作：`cs_framework.config prompt set <profile> <key> <value>`
  - 模型配置写操作：修改 models.toml 并热重载（需设计并发安全）
  - 不依赖管理端前端；FastAPI `/docs` 即为交互界面

- [ ] **审计留痕独立于 checkpoint（NFR：全量留痕可回放）**
  - 做法：核对现有留痕范围；不足则补逐轮审计记录（输入、召回、决策、工具调用、输出），与 checkpointer 分开存储。
  - 验收：一次对话后能按 `thread_id` 回放完整决策链；删除 checkpoint 不影响审计记录。

## P2 · 增强（提升框架的"可被集成"程度）

- [x] **可观测性基础**（2026-10-22）
  - 证据：`cs_framework/metrics.py` — 零依赖 Counter + Histogram；`GET /metrics` Prometheus 端点。

- [x] **集成者文档**（2026-10-22）
  - 证据：`docs/integration-guide.md` — 快速集成、写扩展点、配置、提示词、调试、API 速查。

- [x] **版本策略**（2026-10-22）
  - 证据：`VERSIONING.md` — semver、0.x 规则、breaking change 白名单、弃用流程、发布清单。

## 需用户决策

- [?] **供应商与向量库热切换（缺口 7）**
  - 现状：改 `models.toml` 需重启进程。
  - 需决定：是否接受重启，或要求运行时切换与连接排空策略。

- [?] **组件分发形式与宿主技术栈（§7-3 / §7-4）**
  - 需决定：单文件 JS / npm 包 / 两者；Vue 3 / React / 裸 HTML 的优先级。

- [?] **第二条业务线夹具（§7-6）**
  - 需决定：是否按「查单只读 + 退款敏感」准备玩具夹具。

## 远期（等第一个接入方上线后按需启动）

- [ ] **Vue 3 + Element Plus 管理端 SPA**（frontend/admin/）
  - 仪表盘 · 会话管理 · 模型配置 · RAG 策略 · 知识库管理 · 提示词管理（共 6 页）
  - 当前用 FastAPI `/docs`（Swagger UI）覆盖全部管理端 API 的交互；CLI 覆盖日常配置操作

- [?] **3D 模型减面与压缩（风险 #8）**：83MB → <10MB
- [?] **命名动画 Idle / Talk（风险 #9 / §7-1）**：依赖模型方

## 环境备注

- **Milvus 容器起不来（2026-10-18）**：`milvus-standalone` 处于 `Exited (134)`；需重启 Docker Desktop 或重建容器后，才能跑 4 项 Milvus 集成用例。当前后端基线的 4 个跳过全部由此产生。

## 明确暂不做

- [-] **多租户**：已定为后续迭代（v3 附录 A）。
- [-] **H5 缓存 / H6 完整降级**：只留了位置；等目标并发量级确定后再排期。
