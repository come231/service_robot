# 智能客服框架（单租户 · 可替换可组装）

> 协议与闭环验收入口：[框架接入与闭环验收手册](docs/framework-integration.md)。业务系统部署、低侵入前端接入、Skill/Prompt 替换、知识切分、管理后台和上线检查见 [生产接入操作手册](docs/production-integration-manual.md)。
> 已补齐 Skill 调度、统一 HTTP/Python 能力接口、独立会话归属、敏感操作人工审核、异常核实及人工回复回传。
> 不依赖真实业务平台即可运行两个独立进程的协议验收：见手册 §3。下方早期实测记录保留为历史依据；当前运行能力与边界以新手册为准。

决策与选型见 `智能客服框架-需求与选型-v3.md`（当前有效版本）。
模型接入（OpenAI 兼容协议）见 `智能客服框架-模型接入说明.md`。
调研与可行性依据见 `智能客服核心技术调研报告.md`、`智能客服通用框架可行性分析.md`。

```
backend/    Python 3.12 · FastAPI · LangGraph · Milvus / Qdrant · 采用 LangChain 公共接口
            config/models.toml  生成与向量两层各选一家供应商（OpenAI 兼容协议）
            .env                真 key 放这里（已 gitignore）
frontend/   原生 Web Component（零构建）· model-viewer 3D 层
docs 与决策 见根目录各 .md
```

## 跑起来

```bash
# 后端（端口 8123）
cd backend
PYTHONPATH=src ../.venv/Scripts/python.exe -m uvicorn app:app --port 8123

# 前端（端口 8124，另开一个终端）
cd frontend
../.venv/Scripts/python.exe -m http.server 8124
```

- 原生 HTML 演示：http://127.0.0.1:8124/demo/plain.html（**启动器模式**：默认只显示机器人，可自由拖动；点击机器人展开对话，对话卡可拖动标题栏调整相对位置）
- Vue 3 演示：http://127.0.0.1:8124/demo/vue3/index.html
- SSE 解析器回归：http://127.0.0.1:8124/demo/test-parser.html
- 3D 状态机与降级回归：http://127.0.0.1:8124/demo/test-robot.html
- 启动器开合回归：http://127.0.0.1:8124/demo/test-launcher.html

```bash
# 测试
cd backend && ../.venv/Scripts/python.exe -m pytest -q      # 142 项（Milvus 未运行时 138 通过 + 4 跳过）
```

## 评测（最小黄金集）

11 条用例覆盖作答 / 拒答 / 转人工 / 引用出处。默认离线（占位模型，不联网、不花钱）：

```bash
cd backend
../.venv/Scripts/python.exe -m evals.run          # 离线
../.venv/Scripts/python.exe -m evals.run --live   # 真实模型（需 .env 里的 key）
```

逐条输出 PASS/FAIL 与汇总；退出码 `0` 全过、`1` 有失败、`2` 无法开始。
用例在 `evals/cases.jsonl`，知识库在 `evals/fixtures/kb/`，口径见 `evals/README.md`。

## 接真实模型与向量库（只差一个 key）

```bash
cd backend
PYTHONPATH=src ../.venv/Scripts/python.exe -m cs_framework.config show        # 现在在跑什么（key 打码）
PYTHONPATH=src ../.venv/Scripts/python.exe -m cs_framework.config use llm qwen
PYTHONPATH=src ../.venv/Scripts/python.exe -m cs_framework.config use embedder qwen
cp .env.example .env        # 填 DASHSCOPE_API_KEY=sk-xxxx
PYTHONPATH=src ../.venv/Scripts/python.exe -m cs_framework.config check --live  # 真连一次
```

向量库在 `models.toml` 的 `[vectorstore]` 段切换（`milvus` / `qdrant` / `memory`）：

```toml
[vectorstore]
kind = "milvus"                    # 默认接 Docker 里的真 Milvus
milvus_uri = "http://127.0.0.1:19530"
on_unreachable = "fail"            # fail（默认）| memory
```

没配 key / 本地服务没起来时，**模型层**自动退回占位实现并告警（`GET /api/config` 可查原因）；
**向量库**默认不降级：连不上就启动失败并说明怎么修（数据存在哪里是有后果的，
所以不静默换成内存库）。实况看 `GET /api/store/stats`。

## 当前状态（已实测，非声称）

| 项 | 状态 |
|---|---|
| 后端测试 | **169 通过 / 0 跳过 / 0 失败**（2026-11-04 实测，包含真实 Milvus 集成） |
| 黄金评测集 | **11 条：离线 11/11**；真实业务接入后应扩充为业务标注集 |
| 模型超时/限流降级 | 未吐字 → 受控拒答；吐字后失败 → 受控 `error` 帧。两种都保持 HTTP 200、SSE 正常收尾（`tests/test_api.py`） |
| SSE 解析器回归 | **7 通过 / 0 失败**（真实浏览器内执行） |
| 3D 状态机与降级回归 | **12 通过 / 0 失败**（真实浏览器内执行，`demo/test-robot.html`） |
| 启动器开合回归 | **15 通过 / 0 失败**（真实浏览器内执行，`demo/test-launcher.html`） |
| 端到端 | 浏览器 → SSE → LangGraph → 拒答/作答/转人工，**全部真跑通** |
| 端到端（真实模型实现） | 真 uvicorn + 真 HTTP + 真 SSE，`token` 流式吐字 → `done` 带 citations |
| 真实生成模型 | 阿里百炼 `qwen-plus`，真实流式回答与 citations 已通过 `verify_real_stack.py` |
| 真实向量模型 | 阿里百炼 `text-embedding-v4`，实测 dim=1024 |
| 真实向量库 | **Milvus**：建索引、计数、召回、维度守卫与临时集合清理均通过 |
| 3D 形象 | `dist/robot.glb` 已就位并加载成功（83MB / 约 1.5–2.4s）；**无命名动画，四态暂用 CSS 反馈** |
| 转人工 interrupt/resume | 已验证（挂起 → 提交人工回复 → 恢复） |
| 管理后台 | `/admin/` 独立运营台，浏览器导航/API/控制台错误检查通过 |
| 扩展点 | 9 个公开扩展点；`GET /api/extensions` 自描述 |
| 模型接入 | 生成/向量两层各 2 个实现（占位 + OpenAI 兼容协议的真实实现），可自由切换供应商 |
| 向量库 | 3 个实现：Milvus（真服务）/ Qdrant（可内存可服务）/ 内存（离线测试与临时演示） |
| 架构门禁 | 分层与依赖方向由 `tests/contract/test_layering.py` 强制 |

## 已知缺口（不是「暂时」，是需要你决策）

1. **key 只在本机 `.env`（不入库）** —— 当前默认使用 Qwen 生成与向量模型，
   已跑通真实 SSE 问答；新克隆/换机器仍需按上文自行填 key，
   否则该层按设计退回占位实现（`template` 抽取式）并在 `/api/config` 与日志里如实说明。
   向量数据落入 Milvus；其他供应商预设仍可在管理后台选择，重启后生效。
2. **模型缺命名动画** —— `dist/robot.glb` 一个命名动画都没有（也没有骨骼），
   所以「说话/思考/出错」目前是 CSS 反馈而非真动画。补上 `Idle` / `Talk`
   后不改代码即自动切换（详见 `frontend/README.md`）。
   另外 83MB / 150 万三角面 / 35MB 贴图对移动端不现实，需要减面与压缩。
3. **低置信阈值必须按真实语料标定**。管理后台可配置阈值并运行 Recall@K 标注评测，但仓库夹具得出的阈值不能直接用于生产。
4. **无多租户**（已定为后续迭代，实测资料存于 v3 附录 A）。
5. **默认会话存储为 SQLite**，适合单实例与中小规模部署；多实例生产部署应实现共享数据库 MemoryStore。
6. **评测集仍是最小夹具** —— 已有 11 条黄金集（离线/实时均 11/11，见 `evals/README.md`），
   但覆盖的是夹具而非真实业务分布；接真实语料后仍需扩充，并据此标定低置信拒答（v3 风险 #7）。
7. **供应商与向量库尚未热切换**：改配置需重启进程（理由见《模型接入说明》§8）。
8. **模型本体与参考图未入库**（`Robot/`、`images/`、`frontend/dist/*.glb` 已 gitignore）：
   83MB 单文件进 git 历史后很难清。要入库建议走 Git LFS 或 Release 附件。
9. **Milvus 无鉴权**（本地容器默认）；生产要开 token 并走 TLS（`milvus_token` 已留好入口）。

## 还没做的性能工程

按决策：一期先把链路跑通，性能优化放后面。但已刻意避开妨碍高并发的写法：
会话状态走 LangGraph checkpointer（非进程内存）、LLM/embedding 走 async、向量库走接口。
缓存（H5）与降级（H6）只留了位置，未实现。
