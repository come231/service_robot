# F04 文本向量化、分批与维度校验

> 状态：真实适配与离线占位已实现。难度：3/5。核对日期：2026-11-28；未执行在线向量请求。

## 功能作用

将知识分块与用户问题转成同一向量空间，支持语义召回，并在上游返回格式异常时尽早中止索引。

## 实现方式与技术

`OpenAIEmbeddings` 实现 Embeddings 接口，分批请求文档向量；按返回 index 排序，检查条数、非空与维度一致性。未声明维度时可探测并缓存；空文本请求前替换为空格。

`HashEmbeddings` 采用中英分词、blake2b 特征哈希与 L2 归一化，结果确定且不联网，但没有真实语义模型的理解能力。

## 业务流程

知识切分 → `embed_documents()` 批次转换 → 校验与排序 → 存储；用户问题 → `embed_query()` → 同模型向量 → 向量召回。

## 难度与亮点

难点是请求与返回对齐、维度变化检测和错误追踪。亮点是避免“接口成功但向量与文本错位”这类无明显报错的索引污染。分批控制单次请求规模，但目前仍为同步顺序请求。

## 关联功能

接收 [F05 知识分块](./F05-knowledge-ingestion.md)，写入 [F06 存储](./F06-vector-storage.md)，支持 [F07 检索](./F07-hybrid-retrieval.md)；模型选择属于 [F02](./F02-model-configuration.md)。

## 当前边界与完善方向

维度相同不代表模型空间相同；模型变更仍需独立索引。未实现缓存、异步批处理与索引作业断点恢复；当前分词是轻量策略，不能当作专业中文分词。

## 接口与数据表

接口：embed_documents/embed_query/dim，无独立HTTP入口。直接SQL表：无；向量结果由F06写入命名集合，集合不是本功能的关系表。

## 源码与验证入口

- [真实向量适配](../../backend/src/cs_framework/impl/embedding_openai.py)、[哈希实现](../../backend/src/cs_framework/impl/embedding.py)、[分词](../../backend/src/cs_framework/impl/text.py)。
- [向量适配测试](../../backend/tests/test_openai_providers.py)：排序、分批、空文本、探测缓存与维度变化。
