# 接入指南：从零到跑通

> **当前版本入口已迁移至 [框架接入与闭环验收手册](framework-integration.md)。**
> 请按新手册执行安装、启动、身份认证、Skill 接入与闭环验收。本文保留早期方案与说明，以下旧命令和热重载描述不作为当前执行依据。

> 目标读者：在自己的项目里集成智能客服框架的开发者。
> 预计用时：首次 30 分钟（含模型 key 申请）；之后 5 分钟。

## 核心设计：零侵入

框架对你们的业务代码**几乎没有任何侵入**：

| 维度 | 说明 |
|---|---|
| **数据库** | 客服系统使用独立的 SQLite/PostgreSQL，与业务数据库物理隔离，不共享表结构 |
| **代码依赖** | 业务代码不需要 `import cs_framework`，不需要引入任何框架依赖 |
| **集成方式** | 唯一的交集是 **tool 扩展点**——客服通过 RPC（HTTP/gRPC）远程调用你们已有的业务接口 |
| **可拔插** | 停止客服服务不影响业务系统运行；换另一个客服方案也不需要改动业务代码 |

```
你的业务系统                             智能客服框架
┌──────────────┐                    ┌──────────────────┐
│ 业务数据库    │                    │ cs_memory.sqlite3 │  ← 独立数据库
│ (不动)       │                    │ cs_state.sqlite3  │
├──────────────┤                    ├──────────────────┤
│ 业务接口     │◄──── RPC ──────│ tool 扩展点        │  ← 唯一交汇点
│ POST /orders │    (HTTP/gRPC)    │ QueryOrderTool    │
│ GET  /refunds│                    │ RequestRefundTool │
└──────────────┘                    └──────────────────┘
```

## 目录

1. [环境前提](#1-环境前提)
2. [必做配置（3 步）](#2-必做配置)
3. [可选配置](#3-可选配置)
4. [启动与验证](#4-启动与验证)
5. [前端组件挂载](#5-前端组件挂载)
6. [配置速查表](#6-配置速查表)

---

## 1. 环境前提

| 项 | 要求 | 检查命令 |
|---|---|---|
| Python | 3.12（`>=3.12,<3.14`） | `python --version` |
| pip | 最新即可 | `pip --version` |
| Docker | 可选——用 Milvus 向量库才需要 | `docker ps` |
| 模型 key | 可选——没 key 也能跑（用占位实现） | 见 §2.2 |

```bash
# 安装框架
cd backend
pip install -e .
```

---

## 2. 必做配置

从零到跑通只需 3 步。

### 2.1 知识库目录

**这是唯一没有默认值的配置。** 框架需要知道从哪里读你的业务知识文档。

```
你的知识库目录/
├── faq.md          # 常见问题
├── policy.md       # 政策说明
├── product.md      # 产品手册
└── ...
```

支持的格式：`.md`、`.txt`。编码 UTF-8。

**启动时指定：**

```bash
cd backend
PYTHONPATH=src python -m uvicorn cs_framework.api.app:build_app \
    --factory --port 8123 --kb_path /path/to/your/kb/
```

或在代码中：

```python
from cs_framework.api.app import build_app

app = build_app(kb_path="/path/to/your/kb/")
```

**不配的后果**：检索永远为空，所有问题走拒答路径。适合先跑通骨架再补知识库。

---

### 2.2 模型 API key

框架支持**没 key 也能起服务**——模型层退回占位实现（回答不带真实推理，但链路完整）。

| 你想要 | 怎么做 | 去哪里申请 |
|---|---|---|
| 真实回答 | 配 key | 见下 |
| 先跑通骨架 | 跳过此步 | 服务照样起，回答走占位 |

**生成模型（选一家）：**

```bash
# backend/.env
DEEPSEEK_API_KEY=sk-xxxx           # DeepSeek：https://platform.deepseek.com
# 或
DASHSCOPE_API_KEY=sk-xxxx          # 阿里百炼（通义千问）
# 或
ZHIPU_API_KEY=xxxx                 # 智谱 GLM
# 或
OPENAI_API_KEY=sk-xxxx             # OpenAI（需出口）
# 或
# 本地 Ollama 不需要 key：先 ollama pull qwen2.5:7b，再切过去
```

**向量模型（选一家，通常和生成不同家）：**

```bash
# backend/.env
DASHSCOPE_API_KEY=sk-xxxx          # 阿里百炼 text-embedding-v4（推荐，中文效果好）
# 或
SILICONFLOW_API_KEY=sk-xxxx        # 硅基流动 BAAI/bge-m3
# 或
# 本地 Ollama：ollama pull bge-m3，不需要 key
```

**切换供应商：**

```bash
# 一键切换并写回配置文件
python -m cs_framework.config use llm deepseek       # 生成用 DeepSeek
python -m cs_framework.config use embedder qwen       # 向量用阿里百炼

# 验证 key 是否正确
python -m cs_framework.config check --live
```

**不配的后果**：该层退回占位实现。生成层退回到「模板抽取式回答」（只输出检索到的第一段原文）。向量层退回到 hash（无真实语义）。服务不会报错，`/api/config` 会标明原因。

---

### 2.3 向量库

| 选项 | 适用场景 | 启动方式 |
|---|---|---|
| **memory**（默认） | 开发 / 测试 / 演示 | `CS_VECTORSTORE_KIND=memory` |
| **qdrant** | 单机小规模生产 | 进程内内存或连 Qdrant 服务端 |
| **milvus** | 生产环境 | 需 Docker：`docker run -d --name milvus-standalone -p 19530:19530 milvus/milvus:latest` |

**写死在配置文件中：** 编辑 `backend/config/models.toml` 的 `[vectorstore]` 段：

```toml
[vectorstore]
kind = "qdrant"              # milvus | qdrant | memory
on_unreachable = "fail"      # fail = 连不上就报错；memory = 降级到内存
```

**临时覆盖（不改文件）：**

```bash
CS_VECTORSTORE_KIND=memory python -m uvicorn ...
```

**实操建议**：开发期用 `memory`（零依赖），上线前切 `milvus`（持久化）。`memory` 重启即丢数据，所以每次重启后会自动重建索引。

---

## 3. 可选配置

以下都有合理默认值，不配也能跑。按需调整。

### 3.1 提示词模板

**文件**：`backend/config/prompts.toml`

```toml
[default]
# 系统提示词：定义助手的行为边界
system = """你是一个专业的智能客服助手。请严格遵循以下规则：
1. 只依据 <context> 标签内的资料回答问题，不得使用外部知识。
2. 如果资料不足以回答问题，请明确告知用户"暂时无法回答该问题"，不得编造。
3. 回答要简洁、准确，引用出处时注明来源。"""

# 用户提示词模板：{context} 和 {question} 由框架自动填充
user = """<context>
{context}
</context>

<question>{question}</question>"""

# 带 skill 时的系统提示词
system_with_skill = """你是一个专业的智能客服助手。当前启用了技能「{skill_name}」。
{skill_prompt}
..."""

[refusal_messages]
no_hit = "抱歉，我暂时无法回答这个问题，因为知识库中没有找到相关信息。"
low_score = "抱歉，我找到的资料与您的问题匹配度较低，建议您换一种方式提问或转接人工客服。"

# 可选：不同业务场景的模板
[profile.ecommerce]
system = """你是一个电商平台的智能客服助手。你可以帮助用户：
- 查询订单状态和物流信息
- 了解退换货政策和流程
..."""
```

**生效方式**：
- 改文件后调用 `POST /api/admin/reload` 热生效（不需重启服务）
- 或重启服务自动加载
- 切换场景：`CS_PROMPT_PROFILE=ecommerce`

**API 修改（不需编辑文件）：**

```bash
curl -X PUT http://127.0.0.1:8123/api/admin/prompts \
  -H "Content-Type: application/json" \
  -d '{"section":"default","key":"system","value":"你的新提示词..."}'
```

---

### 3.2 拒答阈值

**文件**：`backend/config/models.toml` → `[rag]` 段

```toml
[rag]
# 取消注释即可启用低分拒答。召回最高分低于此值，自动拒答。
# ⚠ 不同召回器分数尺度不同（dense 0~1、BM25 无上界、RRF ~1/61），
#    换召回器后需重新标定。
min_score = 0.3

top_k = 5        # 召回条数，越大召回越全但越慢
rerank_k = 3     # 重排后保留条数
```

**环境变量覆盖**：

```bash
CS_RAG_MIN_SCORE=0.5 CS_RAG_TOP_K=10 python -m uvicorn ...
```

**建议**：先用默认（不启用），跑一段时间后分析 `/api/admin/audit/{id}` 里的分数分布，再设定一个合理阈值。

---

### 3.3 会话存储后端

**当前默认**：SQLite（`cs_memory.sqlite3`，重启后历史仍在）。

**生产环境可换成 PostgreSQL**：实现 `MemoryStore` 接口（2 个方法：`append`、`history`），注册到 `profiles.py`。

```python
class PostgresMemory:
    def append(self, thread_id: str, role: str, content: str) -> None: ...
    def history(self, thread_id: str, limit: int = 20) -> list[tuple[str, str]]: ...

# 注册
r.register("memory", "postgres", PostgresMemory, note="PostgreSQL 会话记忆")
# PipelineConfig(memory="postgres")
```

**会话数据包含**：
- 消息历史（`session_messages` 表）
- 会话元数据（`sessions` 表——消息数、转人工次数、拒答次数）
- 审计留痕（`audit_trail` 表——每次对话的检索结果、决策路径、生成结果）
- LangGraph checkpoint（`cs_state.sqlite3`——编排层的图状态）

审计留痕独立于 checkpoint：删除 checkpoint 不影响审计记录。

---

### 3.4 扩展点切换

当前 9 个扩展点各有 ≥2 个实现。切换方式：

**方式 A：改配置文件**（对已注册的实现，不改代码）

```toml
# models.toml 的 [active] 段只控制 llm/embedder
# 其他扩展点的切换在 PipelineConfig 中：
```

```python
from cs_framework.pipeline import PipelineConfig

config = PipelineConfig(
    splitter="paragraph",      # 换切分器：fixed_size → paragraph
    retriever="dense_only",    # 换召回器：hybrid → dense_only
    reranker="dedup",          # 换重排器：identity → dedup
    memory="sqlite",           # 换会话存储
)
```

**方式 B：写新实现注册**（见 §3.5）

---

### 3.5 自定义扩展点实现

**知识库连接器示例**——从数据库读知识：

```python
from langchain_core.documents import Document
from langchain_core.document_loaders import BaseLoader

class MyDBLoader(BaseLoader):
    """从你们的数据库加载 FAQ。"""

    def __init__(self, db_url: str = "", **kwargs):
        super().__init__()
        self.db_url = db_url

    def lazy_load(self) -> Iterator[Document]:
        # 连你们的数据库，把每条 FAQ 转成 Document
        for row in query_faq():
            yield Document(
                page_content=row["content"],
                metadata={
                    "doc_id": f"faq:{row['id']}",    # 必填
                    "source": row.get("category", "faq"),
                    "version": "v1",
                }
            )
```

然后在 `profiles.py` 注册：

```python
from my_project.loader import MyDBLoader
r.register("knowledge_connector", "my_db", MyDBLoader)
```

**Tool 示例**——通过 RPC 调用业务接口查订单：

```python
from langchain_core.tools import BaseTool
import httpx  # 或 grpc，随你们的技术栈

class QueryOrderTool(BaseTool):
    """查询用户订单——通过 HTTP 调用业务系统接口，零侵入。"""
    name: str = "query_order"
    description: str = "查询用户最近的订单状态。需要 user_id。"

    # 业务系统的地址（从环境变量读取，不硬编码）
    business_api: str = "http://your-business-api.internal"

    def _run(self, user_id: str = "", **kwargs) -> str:
        # → 调用你们已有的业务接口，不碰业务数据库 ←
        resp = httpx.get(
            f"{self.business_api}/orders",
            params={"user_id": user_id},
            timeout=5,
        )
        resp.raise_for_status()
        return resp.text  # 原始 JSON，由 LLM 自行理解并生成自然语言回答
```

每个扩展点只需实现 1-2 个方法，详见 [扩展点契约速查](#扩展点契约速查)。

---

### 3.6 前端组件配置

框架提供了一个独立的 Web Component，可挂载到任何 HTML/React/Vue 页面：

```html
<!-- 引入组件（单文件，零构建） -->
<script src="path/to/ai-cs-bot.js"></script>

<!-- 挂载：只需一个标签 -->
<ai-cs-bot
    endpoint="/api/chat"
    model-src="/assets/robot.glb"
    idle-animation="Idle"
    talk-animation="Talk"
    theme="light">
</ai-cs-bot>
```

| 属性 | 必填 | 说明 |
|---|---|---|
| `endpoint` | ✅ | 后端 `/api/chat` 地址——这是组件唯一的外部依赖 |
| `model-src` | ✕ | 3D 模型（GLB）。不传 = 纯文字客服 |
| `idle-animation` | ✕ | 待机动画名（GLB 内命名动画） |
| `talk-animation` | ✕ | 说话动画名 |
| `theme` | ✕ | `light` / `dark` |

组件通过 SSE（6 个事件：token / tool_call / handoff / refusal / done / error）与后端通信，不 import 框架任何代码。

**前端演示页**（已自带）：

```
http://127.0.0.1:8124/demo/plain.html       # 启动器模式
http://127.0.0.1:8124/demo/vue3/index.html   # Vue 3 集成示例
```

---

## 4. 启动与验证

### 完整启动

```bash
# 终端 1：后端
cd backend
PYTHONPATH=src python -m uvicorn cs_framework.api.app:build_app \
    --factory --port 8123 \
    --kb_path /path/to/your/kb/

# 终端 2：前端（可选，仅演示用）
cd frontend
python -m http.server 8124
```

### 验证清单

```bash
# 1. 健康检查
curl http://127.0.0.1:8123/api/health
# → {"ok":true, "extensions":{...}, "models":{...}}

# 2. 确认模型就绪
curl http://127.0.0.1:8123/api/config
# → active.llm.ready=true, active.embedder.ready=true

# 3. 发送测试对话
curl -X POST http://127.0.0.1:8123/api/chat \
  -H "Content-Type: application/json" \
  -d '{"message":"营业时间是什么？"}'
# → 6 个 SSE 事件的流式响应，最后 done 帧带 citations

# 4. 查看知识库
curl http://127.0.0.1:8123/api/store/stats
# → {"kind":"...", "count":N, "last_index":{...}}

# 5. 查看指标
curl http://127.0.0.1:8123/metrics
```

### 模型自检（配 key 后必做）

```bash
# 确认 key 有效、模型名正确、端点可达
python -m cs_framework.config check --live
# ✅ [生成] deepseek/deepseek-chat  3.21s
# ✅ [向量] qwen/text-embedding-v4  2.68s  dim=1024
```

---

## 5. 管理端

框架自带完整的管理端 API（FastAPI `/docs` 即为交互界面）。

```
http://127.0.0.1:8123/docs    # Swagger UI，可直接填写参数发请求
```

**常用管理操作：**

```bash
# 查看仪表盘（会话数、转人工率、拒答率）
curl http://127.0.0.1:8123/api/admin/dashboard

# 查看所有会话
curl http://127.0.0.1:8123/api/admin/sessions?page=1&page_size=20

# 查看某个会话的完整审计链
curl http://127.0.0.1:8123/api/admin/audit/{thread_id}

# 重建知识库索引（知识库更新后）
curl -X POST http://127.0.0.1:8123/api/admin/knowledge/index \
  -H "Content-Type: application/json" \
  -d '{"path":"/path/to/updated/kb/", "recreate":true}'

# 热重载配置（改完 prompts.toml 或 models.toml 后）
curl -X POST http://127.0.0.1:8123/api/admin/reload
```

---

## 6. 配置速查表

### 文件配置

| 文件 | 控制什么 | 改后如何生效 |
|---|---|---|
| `backend/.env` | 模型 API key | 重启服务 |
| `backend/config/models.toml` | 供应商切换、向量库、RAG 参数 | `POST /api/admin/reload` |
| `backend/config/prompts.toml` | 系统提示词、拒答话术 | `POST /api/admin/reload` |

### 环境变量覆盖

| 变量 | 作用 | 示例 |
|---|---|---|
| `CS_VECTORSTORE_KIND` | 临时覆盖向量库后端 | `memory` / `qdrant` / `milvus` |
| `CS_RAG_MIN_SCORE` | 拒答分数阈值 | `0.5` |
| `CS_RAG_TOP_K` | 召回条数 | `10` |
| `CS_PROMPT_PROFILE` | 提示词场景切换 | `ecommerce` |
| `CS_MODEL_LLM_PROVIDER` | 临时覆盖生成供应商 | `ollama` |
| `CS_MODEL_LLM_MODEL` | 临时覆盖生成模型名 | `qwen2.5:7b` |
| `CS_MODEL_LLM_BASE_URL` | 临时覆盖生成 base_url | `http://127.0.0.1:11434/v1` |
| `CS_MODEL_LLM_API_KEY` | 临时覆盖生成 key | `sk-xxxx` |
| `CS_MODEL_EMBEDDER_*` | 同上，向量层 | — |
| `CS_VECTORSTORE_ON_UNREACHABLE` | 向量库连不上时降级策略 | `memory` |

**优先级**：环境变量 > `.env` 文件 > `models.toml` > 代码默认值。

### 扩展点契约速查

| 扩展点 | 契约基类 | 需实现 | 已内置可选实现 |
|---|---|---|---|
| knowledge_connector | `BaseLoader` | `lazy_load()` | `local_dir`, `single_file` |
| splitter | `TextSplitter` | `split_text()` | `fixed_size`, `paragraph` |
| embedder | `Embeddings` | `embed_documents()`, `embed_query()` | `hash`, `openai` |
| retriever | `BaseRetriever` | `_get_relevant_documents()` | `hybrid`, `dense_only` |
| vectorstore | `VectorStore` | `ensure()`, `upsert()`, `query()`, `count()`, `describe()` | `memory`, `qdrant`, `milvus` |
| reranker | `BaseDocumentCompressor` | `compress_documents()` | `identity`, `dedup` |
| llm | `BaseChatModel` | `_generate()`, `_llm_type` | `template`, `echo`, `openai` |
| tool | `BaseTool` | `_run()` | `query_order_status`, `request_refund` |
| memory | `MemoryStore` | `append()`, `history()` | `sqlite`, `inproc`, `null` |

### 管理端 API 速查

| 方法 | 路径 | 用途 |
|---|---|---|
| **对话** | | |
| POST | `/api/chat` | 对话（SSE 流式） |
| POST | `/api/handoff/resume` | 转人工恢复 |
| **自描述** | | |
| GET | `/api/health` | 健康检查 |
| GET | `/api/config` | 当前配置（key 打码） |
| GET | `/api/extensions` | 扩展点清单 |
| GET | `/api/store/stats` | 向量库实况 |
| GET | `/metrics` | Prometheus 指标 |
| **管理** | | |
| GET | `/api/admin/dashboard` | 仪表盘 |
| GET/PATCH/DELETE | `/api/admin/sessions[/{id}]` | 会话 CRUD |
| GET | `/api/admin/models` | 模型配置 |
| GET | `/api/admin/rag` | RAG 管线 |
| GET/PUT | `/api/admin/prompts` | 提示词读写 |
| POST | `/api/admin/reload` | 热重载 |
| GET | `/api/admin/audit/{id}` | 审计留痕 |
| POST | `/api/admin/knowledge/index` | 重建索引 |
| GET | `/api/admin/knowledge/stats` | 知识库实况 |
