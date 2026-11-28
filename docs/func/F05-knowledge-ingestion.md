# F05 本地知识接入、切分与索引构建

> 状态：本地文本链路已实现。难度：3/5。核对日期：2026-11-28；源码核对。

## 功能作用

把本地资料变成可检索分块，并统一补齐来源信息，为后续引用和知识定位提供依据。

## 实现方式与技术

目录连接器递归读取 Markdown／文本；单文件连接器读取指定 UTF-8 文件。FixedSizeSplitter 采用定长与重叠，ParagraphSplitter 按空行分段并切分长段。

`RagPipeline.index()` 加载资料，补 `source`、`chunk_index` 和 `doc_id=source#序号`，调用文档契约校验后交给召回器建索引。`recreate=True` 先 drop 向量集合，避免分块减少后遗留旧点。`/api/admin/index` 接受服务器本地路径，不是文件上传接口。

## 业务流程

指定本地路径 → 文本加载 → 分块 → 元数据校验 → 向量化 → 向量写入与 BM25 构建 → 返回文档数、分块数和来源。

## 难度与亮点

难点是分块与来源标识贯穿后续检索。亮点是元数据不靠各实现随意填写，统一在管线强制补齐；重建开关显式处理旧点残留。

## 关联功能

调用 [F04 向量化](./F04-embeddings.md)、[F06 存储](./F06-vector-storage.md) 和 [F07 检索索引](./F07-hybrid-retrieval.md)，元数据供 [F08 引用](./F08-rag-answer-citations.md) 使用。

## 当前边界与完善方向

没有 PDF／网页解析、上传管理、后台任务、增量删除或无中断索引发布。序号 ID 依赖当前批次；重建先删除再写，不是原子切换。管理路径缺少授权根目录限制，发布前应补服务端鉴权与路径范围。

## 接口与数据表

接口：`RagPipeline.index()`、`POST /api/admin/index`；另有待修 `POST /api/admin/knowledge/index`。无本功能关系表；写入F06向量集合并构建F07进程内BM25。路径是服务器路径，不是上传文件接口。

## 源码与验证入口

- [连接器](../../backend/src/cs_framework/impl/knowledge.py)、[切分](../../backend/src/cs_framework/impl/splitter.py)、[索引管线](../../backend/src/cs_framework/pipeline.py)、[文档契约](../../backend/src/cs_framework/contracts.py)。
- [管线测试](../../backend/tests/test_pipeline.py)、[元数据测试](../../backend/tests/contract/test_doc_contract.py)、[重建测试](../../backend/tests/test_vectorstore.py)。
