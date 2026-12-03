# 智能客服框架（单租户 · 可替换可组装）

原客服阶段决策与选型见 [需求与选型 v3](./docs/reference/智能客服框架-需求与选型-v3.md)。
模型接入（OpenAI 兼容协议）见 [模型接入说明](./docs/reference/智能客服框架-模型接入说明.md)。
调研与可行性依据见 [核心技术调研](./docs/reference/智能客服核心技术调研报告.md)、[原框架可行性分析](./docs/reference/智能客服通用框架可行性分析.md)。

## 文档与功能导航

| 位置 | 作用 |
|---|---|
| [docs/README.md](./docs/README.md) | 文档总入口，区分当前功能、未来方案与参考记录 |
| [docs/功能分析总览.md](./docs/功能分析总览.md) | 当前26项功能的状态、难度、亮点缩影和组合业务流程；每项链接详情 |
| [docs/func/](./docs/func/) | 一项功能一篇说明，包含作用、实现技术、流程、关联、边界与源码证据 |
| [docs/reference/](./docs/reference/) | 原根目录的需求、选型、调研、模型接入及 V1 进度；历史结论需对照当前源码 |
| docs/ 根目录三份通用助手方案 | 通用架构、实施路线、多项目接入与自定义 2D／3D 形象的目标设计，入口见 docs/README |
| [AGENT.md](./AGENT.md) | 项目 Agent 规则与技能统一入口；AGENTS.md 提供自动发现引用 |
| [skills/feature-docs/](./skills/feature-docs/SKILL.md) | 功能开发／变更后同步详情、总览缩影和导航的项目技能 |
| [docs/开发规范.md](./docs/开发规范.md) | 业务梳理、数据库／接口先设计留存、SQL归属、目录命名、SDD与TDD规范 |
| [scripts/](./scripts/) 与 [提交前检查](./docs/提交前检查.md) | Python测试、构建与从产物启动验收；结果位于被忽略的.quality/ |
| [skills/precommit-quality/](./skills/precommit-quality/SKILL.md) | 每次提交前三步全部成功才放行的技能；可选.githooks钩子未自动安装 |
| [skillpack/](./skillpack/README.md) | 可安装的10项中文开发技能、选装安装器与命令速查；独立于本项目业务 |
| [.github/workflows/quality.yml](./.github/workflows/quality.yml) 与 [CI说明](./docs/CI配置说明.md) | GitHub PR／Push三步检查、隔离Milvus及证据归档；Copilot评论由平台规则独立触发 |
| [docs/开发批次-M1.md](./docs/开发批次-M1.md) | 通用运行内核的分批实现顺序；首项运行/事件仓储基础，后续接入Runtime、v1与宿主 |

功能说明于 2026-11-28 按当前工作区核对；最新质量门禁结果见 `.quality/precommit-report.json`（运行后生成）。下文原有实测数字保留为历史记录，不代表最新门禁放行。当前接线与缺口优先查功能总览，未来能力按方案中的“未实施”状态阅读。

提交前执行 `.venv/Scripts/python.exe -X utf8 scripts/precommit_check.py`；真正提交前加 `--require-staged`。测试、构建、启动验收依次全部成功才允许提交；任何失败或跳过均阻断，不自动提交代码。

```
backend/    Python 3.12 · FastAPI · LangGraph · Milvus / Qdrant · 采用 LangChain 公共接口
            config/models.toml  生成与向量两层各选一家供应商（OpenAI 兼容协议）
            .env                真 key 放这里（已 gitignore）
frontend/   原生 Web Component（零构建）· model-viewer 3D 层
docs/       当前功能说明、通用助手方案与原客服参考记录
skills/     项目内复用流程，统一由 AGENT.md 登记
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
PYTHONPATH=src ../.venv/Scripts/python.exe -m cs_framework.config use llm deepseek
PYTHONPATH=src ../.venv/Scripts/python.exe -m cs_framework.config use embedder qwen   # 阿里百炼 Qwen3-Embedding
cp .env.example .env        # 填 DEEPSEEK_API_KEY=sk-xxxx / DASHSCOPE_API_KEY=sk-xxxx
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
| 后端测试 | **138 通过 / 4 跳过 / 0 失败**（实测；Milvus 容器 `milvus-standalone` 未运行，4 项集成用例跳过，启动后共 142 项） |
| 黄金评测集 | **11 条：离线 11/11，实时 11/11**（2026-10-19 实测，`evals/run.py`） |
| 模型超时/限流降级 | 未吐字 → 受控拒答；吐字后失败 → 受控 `error` 帧。两种都保持 HTTP 200、SSE 正常收尾（`tests/test_api.py`） |
| SSE 解析器回归 | **7 通过 / 0 失败**（真实浏览器内执行） |
| 3D 状态机与降级回归 | **12 通过 / 0 失败**（真实浏览器内执行，`demo/test-robot.html`） |
| 启动器开合回归 | **15 通过 / 0 失败**（真实浏览器内执行，`demo/test-launcher.html`） |
| 端到端 | 浏览器 → SSE → LangGraph → 拒答/作答/转人工，**全部真跑通** |
| 端到端（真实模型实现） | 真 uvicorn + 真 HTTP + 真 SSE，`token` 流式吐字 → `done` 带 citations |
| 真实生成模型 | DeepSeek `deepseek-chat`（`check --live` 实测 3.21s）；真实问答端到端：21 个 token 帧 + `done(stage=answered, citations=1, doc_id=faq.md#0)` |
| 真实向量模型 | 阿里百炼 `text-embedding-v4`（Qwen3-Embedding），实测 dim=1024、2.68s |
| 真实向量库 | **Milvus 2.6.25**（Docker）：集合 `kb__qwen_text_embedding_v4_1024`，dim 1024 |
| 3D 形象 | `dist/robot.glb` 已就位并加载成功（83MB / 约 1.5–2.4s）；**无命名动画，四态暂用 CSS 反馈** |
| 转人工 interrupt/resume | 已验证（挂起 → 提交人工回复 → 恢复） |
| 扩展点 | **9 个**，默认 **20 个**实现；`GET /api/extensions` 自描述 |
| 模型接入 | 生成/向量两层各 2 个实现（占位 + OpenAI 兼容协议的真实实现），可自由切换供应商 |
| 向量库 | 3 个实现：Milvus（真服务）/ Qdrant（可内存可服务）/ 内存（离线测试与临时演示） |
| 架构门禁 | 分层与依赖方向由 `tests/contract/test_layering.py` 强制 |

## 已知缺口（不是「暂时」，是需要你决策）

1. **key 只在本机 `.env`（不入库）** —— 本机已配置 DeepSeek `DEEPSEEK_API_KEY`，
   生成层实测连通并跑通真实 SSE 问答；新克隆/换机器仍需按上文自行填 key，
   否则该层按设计退回占位实现（`template` 抽取式）并在 `/api/config` 与日志里如实说明。
   向量层为百炼 Qwen3-Embedding，数据已落 Milvus。
2. **模型缺命名动画** —— `dist/robot.glb` 一个命名动画都没有（也没有骨骼），
   所以「说话/思考/出错」目前是 CSS 反馈而非真动画。补上 `Idle` / `Talk`
   后不改代码即自动切换（详见 `frontend/README.md`）。
   另外 83MB / 150 万三角面 / 35MB 贴图对移动端不现实，需要减面与压缩。
3. **拒答目前主要靠「空索引」触发**。默认实现下玩具夹具只有 1 个分块，向量召回几乎总是能返回东西，所以「低置信拒答」几乎不会命中。真实语料 + 阈值标定是二期的事。
4. **无多租户**（已定为后续迭代，实测资料存于 v3 附录 A）。
5. **`memory` 默认是进程内存**（`inproc`），违反高并发约束 H1，仅供开发。生产需换成 DB 实现。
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
