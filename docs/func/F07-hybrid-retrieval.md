# F07 混合召回、RRF 融合与结果压缩

> 状态：混合召回与基础压缩已实现；模型重排未实现。难度：4/5。核对日期：2026-11-28；源码核对。

## 功能作用

同时利用语义相似度与关键词匹配寻找资料，再限制传给模型的候选规模。

## 实现方式与技术

`HybridRetriever` 支持 dense、sparse 和 hybrid。dense 查询向量库；sparse 使用 rank-bm25，中文字符二元组和英文数字词构建词项。hybrid 对两个名次列表做 RRF：每项累加 `1/(k+rank)`，默认 k 为 60，候选默认 top_k 为 20。

分数与检索模式临时放在 Document.metadata，由管线提取成 Retrieved。IdentityCompressor 截取前若干条，DedupCompressor 按来源与文本前缀去重；默认 top_n 为 5。

## 业务流程

问题 → 向量召回／BM25 → 按 ID 融合 → Document 列表 → Retrieved → 压缩过滤 → 交给证据问答或拒答判断。

## 难度与亮点

难点是两路候选标识对齐、分数量纲不同和噪声控制。亮点是基于排名融合，避免直接相加 BM25 与余弦分数；可替换存储和召回模式开展对照实验。当前没有质量提升百分比的证据。

## 关联功能

依赖 [F04 向量化](./F04-embeddings.md)、[F06 存储](./F06-vector-storage.md)，影响 [F08 作答引用](./F08-rag-answer-citations.md) 和 [F09 拒答](./F09-refusal-policy.md)。

## 当前边界与完善方向

BM25 全量分块保存在内存，重启后需重建；不是分布式全文检索。[F26](./F26-rerank-order.md) 已修复压缩器顺序丢失：输出按压缩顺序匹配原证据，保留原分数，拒绝未知或正文改变的项并去重。RRF 分数不是置信概率，阈值应独立标定；阈值判断使用保留结果的最高原召回分，不假定重排首项原分最高。

## 接口与数据表

接口：BaseRetriever.invoke、compress_documents，无独立HTTP入口。关系表：无；读取F06集合，BM25与分块列表在进程内，不宣称有全文数据库表。

## 源码与验证入口

- [混合召回](../../backend/src/cs_framework/impl/retriever.py)、[分词](../../backend/src/cs_framework/impl/text.py)、[压缩器](../../backend/src/cs_framework/impl/rerank.py)、[管线](../../backend/src/cs_framework/pipeline.py)。
- [切换与空结果测试](../../backend/tests/test_pipeline.py)、[扩展点测试](../../backend/tests/contract/test_extension_points.py)。
