# F02 模型配置、供应商选择与启动装配

> 状态：已实现并用于主链路。难度：3/5。核对日期：2026-11-28；源码核对，未执行联网检查。

## 功能作用

分别选择生成和向量供应商，让业务不必与一个品牌绑定；在凭据或本地服务缺失时明确说明正在使用占位实现。

## 实现方式与技术

`config.py` 使用 TOML、环境变量和 `.env` 解析配置。进程环境优先于 dotenv，环境覆盖优先于配置预设。模型两个角色独立解析。CLI 提供 `show`、`providers`、`use` 和 `check`；`use` 修改文件中的 active 选择，当前进程不会因此热切换。

`build_stack()` 根据就绪状态选择真实或占位实现并记录 warnings；向量库不可达的处理单独配置。配置描述对 key 打码，避免调试接口直接泄漏完整密钥。

## 业务流程

维护 models.toml／环境 → 加载生成与向量设置 → 就绪判定／适用时探测本地服务 → 选择工厂 → 创建 Stack → `/api/config` 报告当前实现与告警。

## 难度与亮点

难点是优先级、角色独立性和降级结果可解释。亮点是“配置了什么”和“实际用了什么”能分别展示。预设是接入起点，不能替代目标供应商真实验证。

## 关联功能

装配 [F03 生成模型](./F03-chat-model.md)、[F04 向量模型](./F04-embeddings.md) 和 [F06 向量存储](./F06-vector-storage.md)；运行状态由 [F16 管理诊断](./F16-admin-diagnostics.md) 展示。

## 当前边界与完善方向

缺配置退回占位不代表业务可上线；运行期模型报错由 F11 处理。未实现在线热切换、逐用户凭据和多租户配置。后续增加配置版本快照与启动失败策略，避免生产误用占位。

## 接口与数据表

接口：配置CLI的 show/providers/use/check、`GET /api/config`；`GET /api/admin/models` 属于待修管理路由。数据表：无，配置来源为TOML、环境与dotenv；不将配置文件等同业务表。

## 源码与验证入口

- [配置解析与 CLI](../../backend/src/cs_framework/config.py)、[配置文件](../../backend/config/models.toml)、[装配](../../backend/src/cs_framework/profiles.py)。
- [配置测试](../../backend/tests/test_model_config.py)、[模型装配测试](../../backend/tests/test_openai_providers.py)。
