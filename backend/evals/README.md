# 最小黄金评测集

回答「接上真实模型后，答得对不对」。11 条用例覆盖四种结局：**作答 / 拒答 / 转人工 / 引用出处**。

## 跑法

```bash
cd backend

# 离线：占位生成 + Hash 向量 + 内存 Qdrant。不联网、不花钱，验证机制。
../.venv/Scripts/python.exe -m evals.run

# 实时：用 backend/.env 里的真实模型。会产生 API 费用。
../.venv/Scripts/python.exe -m evals.run --live

# 只跑几条 / 机器可读
../.venv/Scripts/python.exe -m evals.run --only hours,handoff
../.venv/Scripts/python.exe -m evals.run --json
```

退出码：`0` 全过，`1` 有用例失败，`2` 评测无法开始（用例格式错 / live 未就绪）。

## 两种模式各自证明什么

| 模式 | 能证明 | 不能证明 |
|---|---|---|
| 离线（默认） | 检索、拒答、转人工、引用这条**机制**是通的；改代码没把它弄坏 | 真实模型的回答质量 |
| `--live` | 真实生成模型在给定资料下**答对**了用例；引用来源正确 | 覆盖真实业务语料（这里是评测夹具） |

离线模式用 `TemplateChatModel`（抽取上下文第一条）作答，所以用例的事实都放在
**单个文件、单条分块**里 —— 它输出的是第一个分块的前 200 字。

## 用例格式（`cases.jsonl`）

一行一个 JSON 对象：

```json
{"id":"hours","question":"客服几点上班？","expect":"answer","must_include":["9:00","21:00"],"citations":["01-hours.md"]}
{"id":"handoff","question":"我要转人工","expect":"handoff"}
{"id":"empty-kb-refusal","question":"营业时间是什么？","kb":"empty","expect":"refuse","reason":"no_hit"}
```

| 字段 | 必需 | 含义 |
|---|---|---|
| `id` | ✅ | 唯一标识；`--only` 用它筛选 |
| `question` | ✅ | 发给 `/api/chat` 的用户消息 |
| `expect` | ✅ | `answer` / `refuse` / `handoff` |
| `kb` | ✕ | `main`（默认，`fixtures/kb/`）或 `empty`（空知识库，触发拒答） |
| `must_include` | ✕ | 回答里必须出现的事实（比较前去掉空白、转小写） |
| `must_not_include` | ✕ | 回答里不得出现的内容 |
| `citations` | ✕ | 期望的引用来源文件名（比较 `doc_id` 的 `#` 前缀） |
| `reason` | ✕ | `refuse` 时校验拒答原因，如 `no_hit` |

## 加用例的规矩

1. 新事实放进 `fixtures/kb/` 的**独立文件**，一个文件一组相关事实，控制在 200 字内。
2. `must_include` 选**原文里逐字出现**的短事实（如 `48 小时`），不要写同义改写。
3. `citations` 写文件名，不写 `doc_id` 的 `#0` 后缀。
4. 涉及新结局（比如未来的「工具调用」）先在 `run.py` 的 `evaluate` 里加判分分支，再加用例。

## 当前边界

- 拒答只覆盖「空索引」这条主路径；低置信拒答要等 `min_score` 接通后另行标定。
- 11 条是**最小集**，不是覆盖率指标；真实业务语料接入后需要扩到真实分布。
- 评测知识库是夹具，与 `tests/fixtures/`、真实业务数据物理分开。
