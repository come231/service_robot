# 集成者指南

> **当前可执行手册：[框架接入与闭环验收手册](framework-integration.md)。**
> 新手册提供无业务耦合的接口契约、宿主注册方式、认证、人工审核、回传、正确的子应用 lifespan 与真实 HTTP 验收。下文为早期接口设计资料，不作为当前启动与配置生效的依据。

> 如何在你的项目里嵌入智能客服框架、写自定义扩展点、调试常见问题。

## 目录

1. [快速集成：在你的 FastAPI 项目里挂载框架](#1-快速集成)
2. [写一个新的扩展点实现](#2-写一个新的扩展点实现)
3. [配置模型与向量库](#3-配置模型与向量库)
4. [提示词定制](#4-提示词定制)
5. [调试指南](#5-调试指南)
6. [管理端 API 速查](#6-管理端-api-速查)

---

## 1. 快速集成

### 1.1 最小挂载

框架提供 `build_app(factory=True)`，可直接作为你的 FastAPI 子应用挂载：

```python
from fastapi import FastAPI
from cs_framework.api.app import build_app

# 你的主应用
app = FastAPI()

# 挂载客服框架子应用（自动带 /api/chat、/api/admin/*、/metrics）
cs_app = build_app(kb_path="my_knowledge_base/")
app.mount("/cs", cs_app)
```

### 1.2 嵌入已有路由

如果不想 mount 子应用，可以手动注册路由：

```python
from cs_framework.api.app import build_app
from cs_framework.api import admin

app = FastAPI()
cs = build_app(kb_path="my_kb/")

# 只取你需要的路由
app.include_router(admin.router)                 # 管理端
app.add_api_route("/api/chat", cs.routes[...])    # 对话
app.add_api_route("/metrics", cs.routes[...])     # 指标
```

### 1.3 前提条件

- **Python 3.12**（框架锁 `>=3.12,<3.14`）
- 向量库：Qdrant（进程内内存模式可零配置起）或 Milvus（需 Docker）
- 生成模型 key（可选；没 key 时用占位实现，服务照样起）
- 安装：`pip install -e .`（在 `backend/` 下）

---

## 2. 写一个新的扩展点实现

框架有 9 个扩展点。写一个新实现只需两步：

### 2.1 实现契约接口

以切分器为例（contract: `langchain_text_splitters.TextSplitter`）：

```python
# my_project/my_splitter.py
from langchain_text_splitters import TextSplitter
from langchain_core.documents import Document

class SentenceAwareSplitter(TextSplitter):
    """按句子边界切分，保证不跨句切断。"""

    def __init__(self, chunk_size: int = 800, chunk_overlap: int = 100):
        super().__init__(chunk_size=chunk_size, chunk_overlap=chunk_overlap)

    def split_text(self, text: str) -> list[str]:
        # 先按句号/问号/感叹号分句
        import re
        sentences = re.split(r'(?<=[。！？.!?])\s*', text)
        chunks = []
        current = ""
        for sent in sentences:
            if len(current) + len(sent) <= self._chunk_size:
                current += sent
            else:
                if current:
                    chunks.append(current)
                current = sent
        if current:
            chunks.append(current)
        return chunks
```

### 2.2 注册到 profiles.py

```python
# 在 build_registry() 里加一行：
from my_project.my_splitter import SentenceAwareSplitter

r.register("splitter", "sentence_aware", SentenceAwareSplitter,
           note="按句子边界切分，适合中文客服场景")
```

### 2.3 切换

```python
# 在 PipelineConfig 或 models.toml 的 [rag] 对应字段里指定
config = PipelineConfig(splitter="sentence_aware")
```

---

## 3. 配置模型与向量库

### 3.1 配置文件位置

```
backend/config/models.toml    # 供应商预设 + 向量库 + RAG 参数
backend/.env                  # key（已 gitignore）
```

### 3.2 快速切换供应商

```bash
# 列出所有预设
python -m cs_framework.config providers

# 切换（自动写回 models.toml）
python -m cs_framework.config use llm deepseek
python -m cs_framework.config use embedder qwen

# 自检
python -m cs_framework.config check --live
```

### 3.3 环境变量覆盖（不改文件）

```bash
CS_MODEL_LLM_PROVIDER=ollama CS_MODEL_LLM_MODEL=qwen2.5:7b python -m uvicorn ...
CS_RAG_MIN_SCORE=0.5 CS_VECTORSTORE_KIND=memory python -m uvicorn ...
```

完整环境变量列表见 `config.py` 的 `ENV_PREFIX` 与 `_load_rag()` 注释。

---

## 4. 提示词定制

### 4.1 编辑 prompts.toml

```
backend/config/prompts.toml
```

结构：
- `[default]` — 默认场景的系统提示词、用户模板
- `[refusal_messages]` — 拒答话术（`no_hit`、`low_score`）
- `[profile.xxx]` — 可选场景模板

### 4.2 切换场景

```bash
# 环境变量方式
export CS_PROMPT_PROFILE=ecommerce

# CLI 方式（提示需要的环境变量）
python -m cs_framework.config prompt profile ecommerce
```

### 4.3 通过 API 修改（热生效）

```bash
curl -X PUT http://127.0.0.1:8123/api/admin/prompts \
  -H "Content-Type: application/json" \
  -d '{"section": "default", "key": "system", "value": "你是一个电商客服..."}'

# 热重载（让 pipeline 重新读取配置）
curl -X POST http://127.0.0.1:8123/api/admin/reload
```

---

## 5. 调试指南

### 5.1 确认当前运行状态

```bash
# 看配置（key 已打码）
curl http://127.0.0.1:8123/api/config | python -m json.tool

# 看向量库实况
curl http://127.0.0.1:8123/api/store/stats | python -m json.tool

# 看扩展点列表
curl http://127.0.0.1:8123/api/extensions | python -m json.tool

# 看指标
curl http://127.0.0.1:8123/metrics
```

### 5.2 常见问题

| 现象 | 可能原因 | 排查命令 |
|---|---|---|
| 服务返回占位回答 | 模型 key 未配 | `python -m cs_framework.config show` |
| 检索永远为空 | 向量库连不上或索引失败 | `curl .../api/store/stats` 看 `last_index_error` |
| "答不出"但不报错 | 知识库路径不对或为空 | 检查 `kb_path` 参数与目录内容 |
| Milvus 启动失败 | 容器未运行 | `docker ps \| grep milvus` |
| SSE 前端 0 帧 | 分隔符问题 | 确保前端用 `\r\n\r\n` 切帧（见 `frontend/demo/test-parser.html`） |
| 提示词改了没生效 | 需要热重载 | `curl -X POST .../api/admin/reload` |

### 5.3 审计留痕

出问题时，回放会话的完整决策链：

```bash
curl http://127.0.0.1:8123/api/admin/audit/{thread_id} | python -m json.tool
```

每次对话的检索结果、拒答原因、转人工理由、生成结果都会记录在独立的 `audit_trail` 表中，删除 LangGraph checkpoint 不影响这些记录。

---

## 6. 管理端 API 速查

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/health` | 健康检查 + 扩展点概览 |
| GET | `/api/config` | 当前配置（key 打码） |
| GET | `/api/extensions` | 扩展点自描述 |
| GET | `/metrics` | Prometheus 指标 |
| POST | `/api/chat` | 对话（SSE） |
| POST | `/api/handoff/resume` | 转人工恢复 |
| GET | `/api/admin/dashboard` | 仪表盘 |
| GET/PATCH/DELETE | `/api/admin/sessions[/{id}]` | 会话管理 |
| GET | `/api/admin/models` | 模型配置 |
| GET | `/api/admin/rag` | RAG 策略 |
| GET/PUT | `/api/admin/prompts` | 提示词 |
| POST | `/api/admin/reload` | 热重载 |
| GET | `/api/admin/audit/{id}` | 审计留痕 |
| POST | `/api/admin/knowledge/index` | 重建索引 |
| GET | `/api/admin/knowledge/stats` | 知识库实况 |
| GET | `/api/admin/functions` | Function 列表 |
| GET | `/api/admin/skills` | Skill 列表 |
| GET | `/api/admin/security-events` | 安全事件 |
