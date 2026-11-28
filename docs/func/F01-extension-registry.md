# F01 扩展点注册、装配与契约

> 状态：已实现并用于主链路。难度：3/5。核对日期：2026-11-28；依据源码及已有测试，本轮未重跑业务测试。

## 功能作用

统一发现和创建知识连接器、切分器、向量模型、向量库、召回器、压缩器、生成模型、工具和记忆实现，降低更换具体实现对业务流程的影响。

## 实现方式与技术

`EXTENSION_POINTS` 用数据声明九个扩展点的类型、必需方法和所属层。`Registry.register()` 保存工厂，`create()` 构造后进行 `isinstance` 与方法存在性检查。大部分类型沿用 LangChain 公共接口，向量库和记忆采用项目 Protocol。

`profiles.build_registry()` 登记实现，`build_stack()` 选择当前配置；`GET /api/extensions` 展示已登记能力。`discover_entry_points()` 已提供发行包发现入口，默认装配未主动调用，不能视为已经部署插件市场。

## 业务流程

启动 → 注册实现 → 按 PipelineConfig 选择工厂 → 注入存储和模型参数 → 创建并校验契约 → RAG 使用 → 接口对外自描述。

## 难度与亮点

难点是区分可替换槽位和实现细节，避免召回器知道某个数据库 SDK。亮点是“能替换”有契约门禁支撑，而非仅依赖约定。代价是需要管理上游接口兼容性与元数据约定。

## 关联功能

为 [F02 模型装配](./F02-model-configuration.md)、[F06 向量存储](./F06-vector-storage.md)、[F14 工具网关](./F14-tool-gateway.md) 提供创建机制；[F20 测试评测](./F20-testing-evaluation.md) 检查契约与分层。

## 当前边界与完善方向

类型与方法检查不证明实现语义正确；发行包加载属于可信代码执行。当前没有资源卸载、运行期热替换或隔离插件运行环境。未来 Host、Runtime、Avatar 接口应独立设计，不直接塞进 RAG 九槽。

## 接口与数据表

接口：Registry 的 register/create/describe，HTTP `GET /api/extensions`。直接数据表：无，注册信息为进程内字典；它只创建其他功能的存储实现，不拥有那些业务表。

## 源码与验证入口

- [注册表](../../backend/src/cs_framework/registry.py)、[扩展点定义](../../backend/src/cs_framework/interfaces/ports.py)、[装配](../../backend/src/cs_framework/profiles.py)。
- [扩展点契约测试](../../backend/tests/contract/test_extension_points.py)、[分层测试](../../backend/tests/contract/test_layering.py)。
