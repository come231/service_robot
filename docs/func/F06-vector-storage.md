# F06 可替换向量存储与集合隔离

> 状态：Milvus、Qdrant、内存实现已存在。难度：3/5。核对日期：2026-11-28；本轮未验证外部数据库连通性。

## 功能作用

把向量的保存、查询、计数与删除从召回策略中拆开，支持开发测试与真实服务使用相同上层接口。

## 实现方式与技术

项目 VectorStore Protocol 定义 ensure、upsert、query、count、drop 和 describe。Milvus 使用 pymilvus，Qdrant 使用 qdrant-client，内存实现用于临时与离线测试。已有集合维度和写入向量维度执行校验。

真实向量模型的集合命名空间根据供应商、模型、维度构造。`build_stack()` 对 Milvus 不可达默认采取 fail，只有显式配置才退回内存并告警；这与模型缺配置自动占位是不同策略。

## 业务流程

配置选择后端 → 注入维度与集合命名空间 → 校验／创建集合 → 索引写入 → 问题向量查询 → 统一结果形状 → 统计与后端描述。

## 难度与亮点

难点是统一各数据库的返回结构和维度约束。亮点是换召回算法不必改存储，且数据落点可查询，不用静默内存替代真实持久化。

## 关联功能

[F04 向量化](./F04-embeddings.md) 提供维度，[F05 索引](./F05-knowledge-ingestion.md) 写入，[F07 召回](./F07-hybrid-retrieval.md) 查询，[F16 诊断](./F16-admin-diagnostics.md) 展示后端状态。

## 当前边界与完善方向

集合命名空间不是项目／用户授权隔离；未实现按用户检索过滤。Qdrant 接受显式 client 注入，实际连接以实例为准，不能仅凭配置字段宣称正在使用远端。计数失败的实现处理不完全一致，ready 字段也不是持续健康探针。需补权限、稳定 ID 与增量治理。

## 接口与数据表

接口：VectorStore 的 ensure/upsert/query/count/drop/describe；`GET /api/store/stats` 观察状态。关系表：无；Milvus／Qdrant使用向量集合，包含ID、向量、page_content和metadata，具体字段由适配器管理。内存实现不持久化。

## 源码与验证入口

- [存储契约](../../backend/src/cs_framework/interfaces/ports.py)、[Milvus](../../backend/src/cs_framework/impl/store_milvus.py)、[Qdrant](../../backend/src/cs_framework/impl/store_qdrant.py)、[内存](../../backend/src/cs_framework/impl/store_memory.py)。
- [存储测试](../../backend/tests/test_vectorstore.py)：离线往返、维度拒绝、重建，以及依赖服务的集成用例。
