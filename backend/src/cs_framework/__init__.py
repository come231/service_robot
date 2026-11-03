"""智能客服框架（单租户 · 可替换可组装）。

分层约定见《需求分析与技术选型 v3》§1.1：
    1 数据接入 / 2 索引 / 3 检索 / 4 生成 / 5 会话 / 6 能力 / 7 编排
"""

__version__ = "0.1.0"

from .retrieval import RetrievalPolicy

__all__ = ["RetrievalPolicy"]
