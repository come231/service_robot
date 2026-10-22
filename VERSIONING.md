# 版本策略

## 版本号（Semantic Versioning）

本框架遵循 **语义化版本 2.0.0**（[semver.org](https://semver.org/lang/zh-CN/)）。

格式：`主版本.次版本.修订号`（`MAJOR.MINOR.PATCH`）

| 变更类型 | 版本号 | 对集成者的影响 |
|---|---|---|
| 不兼容的 API 修改 | MAJOR +1 | **需要改代码**才能升级 |
| 向后兼容的新功能 | MINOR +1 | 不改代码即可升级，可选择使用新功能 |
| 向后兼容的 bug 修复 | PATCH +1 | 无感知升级 |

## 当前版本：0.x

当前版本为 `0.x`（`0.1.0` → `0.2.0` → …）。在 `0.x` 阶段：

- **MINOR 版本号视为 breaking**：`0.1.0` → `0.2.0` 可能包含不兼容变更。
- **PATCH 版本号只含 bug 修复**：`0.1.0` → `0.1.1` 保证向后兼容。
- `1.0.0` 发布后恢复正常 semver 规则。

这遵循 semver 规范 §4：*"Major version zero (0.y.z) is for initial development. Anything MAY change at any time."*

## 1.0.0 的门槛

以下条件全部满足后发布 `1.0.0`：

1. 至少一个外部项目在生产环境集成并运行 ≥1 个月
2. 9 个扩展点的接口稳定（无 pending breaking change）
3. 评测集 ≥20 条且覆盖率 ≥ 扩展点 × 2
4. 集成者文档完稿

## 哪些算 breaking change

以下变更**一定**是 breaking（需要 MAJOR bump）：

1. **扩展点接口签名变化**：`interfaces/ports.py` 或 `interfaces/types.py` 中任何类型的字段/方法签名变更
2. **移除已注册的实现**：从 `profiles.py` 的 `build_registry()` 中删除一个已发布的实现名
3. **PipelineConfig 字段语义变化**：改变已有字段的含义或默认值的行为
4. **SSE 事件协议变化**：6 个事件（`token`/`tool_call`/`handoff`/`refusal`/`done`/`error`）的字段名或语义变化
5. **API 端点签名变化**：路径、方法、请求/响应体的不兼容变更
6. **Python 版本要求收紧**：从 `>=3.12` 改成 `>=3.13`

以下变更**不是** breaking：

- 新增扩展点
- 新增实现
- 新增 API 端点
- 新增 SSE 事件字段（向后兼容的追加）
- 调整默认参数值（不改变语义的前提下）

## 弃用（Deprecation）流程

当需要移除某个 API / 实现时：

1. **DeprecationWarning**：在 MINOR 版本发布时，被弃用的 API 仍可正常工作，但调用时发出 `DeprecationWarning`（Python 默认不显示，集成者需要 `-W default` 或 `pytest -W default` 才能看到；框架同时在自己的日志里打印一条 WARNING）。
2. **过渡期**：至少留一个完整的 MINOR 版本周期（例如在 `0.4.0` 弃用，`0.5.0` 才移除）。
3. **变更记录**：在发布说明（CHANGELOG.md）中明确列出弃用项与替代方案。

## 发布检查清单

每次发布前确认：

- [ ] 全量测试通过（`pytest -q`，不允许跳过增加）
- [ ] 评测集全绿（离线 + 实时）
- [ ] 架构门禁通过（`tests/contract/test_layering.py`）
- [ ] `pyproject.toml` 版本号已更新
- [ ] CHANGELOG.md 已记录本次变更
- [ ] 若有 breaking change：集成者文档已更新迁移指南

## 依赖版本策略

- **langchain-core**：精确锁版本（`==1.6.10`），不跟随自动升级。升级走显式动作 + 全量回归。
- **openai**：精确锁版本（`==3.31.0`），理由同上。
- 其他依赖：最小版本约束（`>=`），接受 patch 升级。
- 所有依赖升级后在 CI 跑全量测试，通过后才合并。

## 长期支持（LTS）

当前 `0.x` 阶段不提供 LTS。`1.0.0` 之后，LAST 偶数 MINOR（1.2.x、1.4.x、…）将提供 ≥6 个月的 bug 修复支持。