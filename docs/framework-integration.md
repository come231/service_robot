# 框架接入与闭环验收手册

本文是当前接入入口。目标是部署一套有独立会话、能力调度、人工审核、消息回传和审计的客服框架。第三方的数据库、权限规则和业务状态留在第三方；框架通过知识连接器、提示词、Skill 和能力接口与其协作。

## 1. 框架的责任边界

```text
访客页面 → 访客短期令牌 → /api/chat → Skill 路由
                                      ├─ 知识连接器 → 切分/检索 → 提示词 → 流式回答/拒答
                                      ├─ 只读 Function → 外部适配器 → 原样返回执行结果
                                      ├─ 敏感 Function → 待审核 → 人工决定 → 执行/拒绝
                                      └─ 转人工 → 人工回复 → 访客消息回传 → 恢复对话
```

框架负责身份验证、会话归属、工具白名单、参数校验、服务端身份注入、敏感操作审核、同会话互斥、持久化和审计。适配器负责把统一协议翻译为第三方 API，并再次校验资源归属和业务权限。框架不直接连接第三方业务数据库，也不内置订单、退款等规则。

一个 Skill 是 `functions + prompt_fragment + triggers`。纯知识 Skill 的 functions 为空；能力 Skill 通过 functions 限定可调用的能力。示例能力不自动启用，必须由宿主显式注册或加载清单。

## 2. 安装与启动

以下 PowerShell 命令从仓库根目录开始。请创建本机环境，不要复用从其他电脑复制来的 `.venv`。

```powershell
python --version                           # Python 3.12 或 3.13
python -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -e './backend[test]'
cd backend
$env:CS_KB_PATH = (Resolve-Path './evals/fixtures/kb').Path
$env:CS_VECTORSTORE_KIND = 'memory'          # 开发夹具；重启会重建
.venv/Scripts/python.exe -m uvicorn app:app --host 127.0.0.1 --port 8123
```

上面使用 models.toml 选择模型；没有 key 时会明确告警并退回占位实现。占位生成和 hash 向量用于机制验证，不能证明业务回答质量。`CS_KB_PATH` 是环境变量，**不是 Uvicorn 命令行参数**。

真实模型部署时，在 `backend/.env` 配置供应商 key，编辑 `config/models.toml`，运行：

```powershell
.venv/Scripts/python.exe -m cs_framework.config check --live
```

`--live` 会调用所选供应商并产生相应费用。正式环境应使用持久化向量服务。配置 Milvus/Qdrant 的地址和凭据需遵循所用服务的部署说明；本项目不附带一条通用数据库容器启动命令。

## 3. 先验证框架自身闭环

本节不需要真实业务平台和模型 key。协议夹具是独立进程，使用自己的 SQLite，且不 import 客服框架。它只用于验证“读取记录/审核后修改记录”的接口效果。

终端 A，工作目录 `backend/`：

```powershell
$env:CS_ADAPTER_TOKEN = 'local-protocol-fixture'
.venv/Scripts/python.exe -m examples.reference_adapter
```

终端 B，工作目录 `backend/`：

```powershell
$env:CS_AUTH_MODE = 'development'
$env:CS_ADAPTER_TOKEN = 'local-protocol-fixture'
.venv/Scripts/python.exe -m uvicorn examples.framework_app:create_app --factory --host 127.0.0.1 --port 8123
```

终端 C，工作目录 `backend/`：

```powershell
.venv/Scripts/python.exe -m examples.acceptance
```

验收脚本通过真实 HTTP 检查：知识回答与引用、Skill 调用独立适配器、修改先挂起、人工审批、重复审批只执行一次、修改后重新读取核实、人工回复送回原会话、独立审计。全部通过时打印 `All framework protocol acceptance checks passed.`。

夹具记录为 `demo-001`，所属访客为 `visitor-demo`。修改会写入 `adapter_fixture.sqlite3`，重复运行验收不会要求数据库回到初始值。它只代表协议联通和流程正确，不代表真实业务或真实模型已通过验收。

## 4. 接入知识库与提示词

### 本地知识库

将 UTF-8 `.md`、`.txt`、`.markdown` 放到 `CS_KB_PATH` 指定目录。启动时建立完整快照；管理 API 更新也以所选路径的完整快照替换索引，删除的分块不会继续召回。想保留整个库，应提交知识根目录，不能只提交一个修改过的文件。

索引路径仅允许位于启动时配置的知识根目录内。`POST /api/admin/knowledge/index` 请求：

```json
{"path":"C:/knowledge/customer-support","recreate":true}
```

`recreate` 保留兼容，内置召回器始终使用完整快照。索引时查询会受控失败，存在正在进行的检索时索引请求返回 409，稍后重试。向量写入失败后停止使用不完整索引，成功重建后恢复。此实现不是向量库的无停机版本切换。

### 自定义知识连接器

在宿主入口组装，**无需修改框架 profiles.py**：

```python
from cs_framework.compat.lc import BaseLoader, Document
from cs_framework.profiles import build_stack
from cs_framework.api.app import build_app

class PlatformKnowledge(BaseLoader):
    def lazy_load(self):
        # 此处使用宿主自己的客户端/API，返回完整知识快照。
        yield Document(page_content="人工在线时间：每天 9:00—21:00。",
                       metadata={"source": "platform/faq-hours", "version": "2026-11"})

stack = build_stack()
stack.registry.register("knowledge_connector", "platform", PlatformKnowledge)
stack.config.knowledge_connector = "platform"
app = build_app(pipeline_instance=stack.pipeline(), kb_path="./knowledge")
```

`source` 必须稳定且唯一，框架添加 `chunk_index`、`doc_id`。连接器的 load/lazy_load 是同步接口，调用在工作线程中执行。自定义连接器可以忽略 path，由宿主配置其自己的凭据和数据源。

### 提示词

`config/prompts.toml` 控制 system、user、system_with_skill 和拒答文案。支持 `{context}`、`{question}`，技能模板支持 `{skill_name}`、`{skill_prompt}`。历史消息进入提示词供理解追问；系统提示词以 system role 发送。知识引用是召回来源，不是逐句事实验证。

### 自定义召回与检索策略

框架把两类扩展分开：需要改变底层检索算法时，注册 LangChain `BaseRetriever` / `BaseDocumentCompressor` 实现；只需按业务场景改写查询、过滤候选、调整阈值或裁剪结果时，注入 `RetrievalPolicy`。策略只由服务端装配，访客 API 无权覆盖。

```python
from cs_framework import RetrievalPolicy

stack.retrieval_policy = RetrievalPolicy(
    # 可结合 history 做指代消解或同义词扩展；生产中也可调用独立改写模型
    query_rewriter=lambda query, history: query.replace("它", "当前商品"),
    # 适合渠道、产品线、文档状态过滤；真正的租户权限还应在数据层同步落实
    hit_filter=lambda hit: hit.document.metadata.get("status", "published") == "published",
    min_score=0.15,       # 必须按所选召回器离线标定，不建议照抄
    max_results=5,
    postprocessor=lambda query, hits: hits,  # 可做多样性、时效性或业务优先级排序
)
pipeline = stack.pipeline()
```

要替换完整召回算法，使用 `registry.register("retriever", "my_retriever", MyRetriever)`，并将 `PipelineConfig.retriever` 设为 `my_retriever`；也可通过 Python 包 entry point `cs_framework.extensions` 发布，名称格式为 `retriever:my_retriever`。自定义实现必须满足框架公开契约，建议运行 `tests/contract` 作为接入门禁。

`PUT /api/admin/prompts` 可原子写入并立即作用于后续请求。写入时 TOML 注释和格式会规范化，其他配置值保留。非法模板拒绝写入。修改文件后，`POST /api/admin/reload` 只重载提示词。**模型、向量库、RAG 参数、Skill 清单和环境变量修改需重启**；接口返回 `models_applied:false`，不会展示一套实际上未使用的新模型配置。

`[rag].top_k` 和 `rerank_k` 已用于实际召回/保留条数；min_score 必须根据实际召回器和语料标定。默认仅空召回拒答，不应把默认设置视为充分的业务置信度判断。

## 5. 接入 Skill 与外部能力

### 方式 A：声明式 HTTP 接口

设置 `CS_CAPABILITIES` 为 TOML 文件路径。完整例子见 `backend/examples/capabilities.toml`，最小形式：

```toml
[[functions]]
name = "inspect_resource"
description = "通过 resource_id 查询资源，编号必须由用户提供"
endpoint = "https://adapter.example.com/cs/inspect"
token_env = "PLATFORM_ADAPTER_TOKEN"
params = { resource_id = "string" }
required = ["resource_id"]
sensitive = false

[[skills]]
name = "resource_help"
description = "资源协助"
functions = ["inspect_resource"]
triggers = ["查询资源"]
prompt_fragment = "先获取资源编号，禁止猜测。根据能力结果回复。"
```

支持 string/integer/number/boolean 类型；未知参数和错误类型拒绝。缺省 required 为全部参数。修改外部状态的函数必须声明 `sensitive=true`。函数地址由宿主固定配置，访客和模型无法指定 URL。生产模式要求 HTTPS，不跟随重定向；超时默认为 10 秒，可配置到 60 秒。

框架发出 `POST endpoint`：

```json
{
  "arguments": {"resource_id":"resource-001"},
  "identity": {"user_id":"trusted-user", "thread_id":"framework-thread"}
}
```

请求带 `Authorization: Bearer <token_env 指向的密钥>`。敏感操作通过人工审批后，identity 增加 `operation_id`，同时带 `Idempotency-Key: <operation_id>`。适配器必须校验服务密钥、用户对资源的权限，并将该键与业务写入结果一起持久化；同键不同参数必须拒绝。

返回统一 JSON，最大 1 MiB：

```json
{"ok":true,"data":{"resource_id":"resource-001","status":"ready"}}
```

业务拒绝返回 `{"ok":false,"error":{"code":"not_allowed"}}`。非 200、网络超时、格式错误、ok=false 都算执行未完成。敏感调用中框架一律按“不确定”保留，交由人工核实，不自动再次执行。不要返回凭据或不允许访客查看的数据；data 会直接回传访客。

### 方式 B：Python 接口（自定义传输或已有客户端）

```python
from cs_framework.api.app import build_app
from cs_framework.tools import FunctionRegistry, FunctionSpec, SkillRegistry
from cs_framework.interfaces.types import SkillSpec

def inspect_resource(resource_id: str, *, __identity__: dict):
    # 在这里调用自己的客户端；__identity__ 来自服务端验证，不能信任模型传来的身份。
    return {"resource_id": resource_id, "viewer": __identity__["user_id"]}

functions = FunctionRegistry()
functions.register(FunctionSpec(name="inspect_resource", description="查询资源",
    params={"resource_id": str}, required=("resource_id",), handler=inspect_resource))
skills = SkillRegistry(functions)
skills.register(SkillSpec(name="resource_help", description="资源协助",
    functions=("inspect_resource",), triggers=("查询资源",), prompt_fragment="不得猜测编号。"))
app = build_app(functions=functions, skills=skills)
```

handler 是同步接口，必须自行设置外部调用超时，返回可 JSON 序列化的数据。敏感 handler 从 `__identity__["operation_id"]` 获取幂等键。第三方 API 的参数映射、业务校验、字段脱敏都留在适配器内。

### 两种能力调用入口

自然语言命中 triggers 或请求指定 skill 后，具备原生 tool calling 能力的模型选取该 Skill 的函数及参数，一轮最多一个函数。缺少参数时进入 needs_input，用户补充后继续；占位模型不具备自然语言工具选择能力。

不依赖模型选工具的确定性入口适用于宿主按钮、表单和离线验收：

```json
{"message":"查询此资源","skill":"resource_help","function":"inspect_resource","arguments":{"resource_id":"resource-001"}}
```

二者都走同一白名单、参数校验、服务端身份注入和人工审核。请求体不接受 user_id、confirmed 等字段。显式函数调用必须指定 skill，且函数必须在该 Skill 内。

## 6. 身份与前端嵌入

生产模式需要三个互不混用的密钥，平台和管理员密钥必须不同，均至少 32 字符。把以下变量配置在客服进程环境：

```powershell
$env:CS_AUTH_MODE = 'production'
$env:CS_SIGNING_SECRET = '<随机生成的长期签名密钥，至少32字符>'
$env:CS_ADMIN_KEY = '<管理员服务密钥，至少32字符>'
$env:CS_PLATFORM_KEY = '<宿主后端服务密钥，至少32字符>'
$env:CS_ALLOWED_ORIGINS = 'https://your-frontend.example.com'
```

宿主后端先按自己的登录态确定 user_id，再用平台密钥调用 `POST /api/auth/token`：`{"user_id":"server-verified-user","ttl":900}`。TTL 范围 60—3600 秒。将返回的短期 access_token 给当前访客；不要让浏览器决定要给哪个 user_id 发令牌。

浏览器只持有访客令牌。平台密钥、管理员密钥、模型 key 和适配器密钥均不得进入页面。管理员密钥不能调用访客接口，访客令牌不能调用管理接口。会话与 user_id 绑定，跨用户读写返回 404。development 模式仅用于本机环回地址，未带令牌的请求共享开发访客身份。

```html
<script type="module" src="/assets/ai-cs-bot.js"></script>
<ai-cs-bot id="support" endpoint="https://cs.example.com/api/chat"></ai-cs-bot>
<script type="module">
const bot = document.querySelector('#support');
bot.tokenProvider = async () => {
  const response = await fetch('/your-backend/customer-support-token');
  if (!response.ok) throw new Error('无法获取客服访问令牌');
  return (await response.json()).access_token;
};
// 表单/按钮也可显式发起 Skill：
// await bot.send('查询此资源', {skill:'resource_help', function:'inspect_resource',
//                            arguments:{resource_id:'resource-001'}});
// 切换登录用户时先 bot.resetSession()，再替换 tokenProvider。
</script>
```

组件在转人工或等待审核时自动轮询当前会话的回传消息。提供 `threadId`、`resetSession()`、`pollMessages()`；事件 `cs-event`、`cs-message`、`cs-poll-error` 可供宿主监听。会话 ID 默认不写 localStorage。令牌过期后，宿主刷新令牌，再调用 `pollMessages()` 或继续发送。引用和回复按文本渲染。

## 7. 人工审核、转人工和异常恢复

管理员设置 `CS_ADMIN_KEY` 后使用 CLI，也可以直接调用 API：

```powershell
python -m cs_framework.operator queue
python -m cs_framework.operator approve <operation_id>
python -m cs_framework.operator reject <operation_id>
python -m cs_framework.operator reply <thread_id> --text '人工处理结果'
python -m cs_framework.operator resolve-success <operation_id> --text '已向外部系统核实成功'
python -m cs_framework.operator resolve-failure <operation_id> --text '已核实未执行'
```

通过 `CS_OPERATOR_URL` 或 `--url` 指向客服服务。CLI 是独立的操作入口，不需要访客页面提供管理功能。

| 状态 | 后续动作 |
|---|---|
| active | 可以继续提问、查询或提交操作 |
| confirmation / operation pending | 管理员 approve 或 reject，访客不能自行确认 |
| operation succeeded / rejected | 结果进入访客回传队列，恢复 active |
| operation executing | 正在执行；若进程崩溃，不自动重试，人工向外部系统核实 |
| operation unknown | 调用异常，结果待核实；使用 resolve 接口记录核实结果 |
| handoff | 人工通过 resume 回复，回传原访客后恢复 active |

重复审批同一 operation_id 不会再次调用外部函数。`resolve` 只记录核实结果，不会执行函数。确认、执行状态和回传消息均持久化；进程意外退出时，同会话租约最多保留 10 分钟，待租约过期后操作。handler 必须在租约范围内完成。

访客可请求 `GET /api/threads/{thread_id}/messages?after=<cursor>`。返回 status、messages 和 cursor；用上次 cursor 获取增量，人工回复/审核结果可在重新连接后补取。分页每次最多 100 条，有积压时继续拉取。

## 8. 持久化、部署与接口列表

| 配置 | 用途 |
|---|---|
| CS_MEMORY_DB | 会话历史及审计 SQLite，默认 cs_memory.sqlite3 |
| CS_CHECKPOINT_DB | LangGraph 状态 SQLite，默认 cs_state.sqlite3 |
| CS_WORKFLOW_DB | 会话归属、租约、审核记录和回传消息，默认 cs_workflows.sqlite3 |
| CS_KB_PATH | 本地知识根目录 |
| CS_CAPABILITIES | Skill/HTTP Function 清单路径 |
| CS_ALLOWED_ORIGINS | 逗号分隔的浏览器 Origin 白名单 |

SQLite 部署请使用单实例、单 worker，把三个数据库及 WAL 文件所在目录放在持久卷中，并统一备份。当前 BM25 快照与索引读写协调在本进程中；这版没有提供分布式索引、跨实例协调或 PostgreSQL workflow 后端。高并发集群需另做存储和并发扩展，不能直接增加 workers 当成已验证方案。

框架通过有界工作线程执行同步模型、向量库和适配器调用，避免阻塞 ASGI 事件循环；不宣称所有供应商已有原生 async 客户端。

| 身份 | 方法与路径 | 用途 |
|---|---|---|
| 公开 | GET /api/health | 启动索引状态、认证模式 |
| 平台后端 | POST /api/auth/token | 签发当前已登录访客的短期令牌 |
| 访客 | POST /api/chat | 知识问答或 Skill，SSE |
| 访客 | GET /api/threads/{id}/messages | 当前访客自己的人工/审核回传消息 |
| 管理员 | GET /api/admin/handoffs | 人工队列 |
| 管理员 | POST /api/handoff/resume | 回复并恢复人工会话 |
| 管理员 | GET /api/admin/operations | 审核/执行状态 |
| 管理员 | POST /api/admin/operations/{id}/decision | approve:true/false |
| 管理员 | POST /api/admin/operations/{id}/resolve | succeeded、note，记录核实结果 |
| 管理员 | GET /api/admin/sessions、/api/admin/audit/{id} | 会话与审计 |
| 管理员 | GET/PUT /api/admin/prompts | 提示词管理 |
| 管理员 | POST /api/admin/reload | 仅提示词重载 |
| 管理员 | POST /api/admin/knowledge/index | 知识完整快照重建 |
| 管理员 | GET /api/config、/api/store/stats、/metrics | 运行诊断 |

生产模式下，除 health、token 和访客接口之外的所有端点均要求管理员 Bearer 密钥。`/docs` 也受此规则保护；可由反向代理注入经认证的管理员请求头后使用。SSE 代理应关闭响应缓冲，并允许长连接。

若以 FastAPI 子应用挂载，宿主必须显式启动子应用 lifespan，确保知识索引初始化：

```python
from contextlib import asynccontextmanager
from fastapi import FastAPI
from cs_framework.api.app import build_app

cs = build_app()
@asynccontextmanager
async def lifespan(app):
    async with cs.router.lifespan_context(cs):
        yield

app = FastAPI(lifespan=lifespan)
app.mount('/support', cs)
```

## 9. 验收范围

```powershell
# backend/，使用本机新建的环境
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m evals.run
```

新增用例在 `tests/test_framework_workflows.py`，覆盖认证角色、会话隔离、Skill 越界、参数校验、身份剥除、读能力、审核与拒绝、重复审批、异常核实、消息增量、人工恢复、实际 HTTP 适配器、历史上下文、RAG 配置、索引删除同步、提示词原子更新和挂载路径认证。

真实平台接入时，保持框架不变，只替换知识连接器/Skill/提示词/适配器；再针对平台自己的资源权限、业务状态变化和幂等行为补验收。真实模型还必须用实际知识与无关问题标定拒答、正确率和引用质量。
