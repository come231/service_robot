"""受控的检索策略钩子。

Retriever/Reranker 负责“怎么查”和“怎么排”；RetrievalPolicy 负责业务场景的
查询改写、元数据权限过滤和结果裁剪。策略由服务端装配，不能由访客请求覆盖。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

from .interfaces.types import Retrieved

QueryRewriter = Callable[[str, list | None], str]
HitFilter = Callable[[Retrieved], bool]
PostProcessor = Callable[[str, list[Retrieved]], Iterable[Retrieved]]


@dataclass(frozen=True)
class RetrievalPolicy:
    """轻量、可组合的业务检索策略。

    所有回调都在服务端创建。`hit_filter` 很适合做租户、渠道、产品线或文档状态
    过滤；若过滤承担权限控制，应同时在数据源/向量库层落实，不能只依赖此处。
    """

    query_rewriter: QueryRewriter | None = None
    hit_filter: HitFilter | None = None
    postprocessor: PostProcessor | None = None
    min_score: float | None = None
    max_results: int | None = None

    def rewrite(self, query: str, history: list | None = None) -> str:
        value = self.query_rewriter(query, history) if self.query_rewriter else query
        value = str(value).strip()
        if not value:
            raise ValueError("retrieval query rewriter returned an empty query")
        return value

    def apply(self, original_query: str, hits: list[Retrieved]) -> list[Retrieved]:
        selected = hits
        if self.hit_filter:
            selected = [hit for hit in selected if self.hit_filter(hit)]
        if self.min_score is not None:
            selected = [hit for hit in selected if hit.score >= self.min_score]
        if self.postprocessor:
            selected = list(self.postprocessor(original_query, list(selected)))
            if not all(isinstance(hit, Retrieved) for hit in selected):
                raise TypeError("retrieval postprocessor must return Retrieved objects")
        if self.max_results is not None:
            if self.max_results < 1:
                raise ValueError("max_results must be >= 1")
            selected = selected[:self.max_results]
        return [Retrieved(document=hit.document, score=hit.score,
                          retriever=hit.retriever, rank=rank)
                for rank, hit in enumerate(selected)]
