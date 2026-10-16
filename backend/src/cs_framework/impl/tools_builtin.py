"""能力层的**示例**实现（占位业务，非真实业务）。

存在理由：`tool` 是一个扩展点，按契约至少要有 2 个实现才能证明可替换。
这里给一读一写两个最小示例，同时覆盖网关的两条关键路径：
只读工具直接执行；敏感工具必须人工确认。
"""

from __future__ import annotations

from ..compat.lc import BaseModel, BaseTool, Field


class _OrderArgs(BaseModel):
    order_id: str = Field(description="订单号")


class _RefundArgs(BaseModel):
    order_id: str = Field(description="订单号")
    reason: str = Field(default="", description="退款原因")


class OrderStatusTool(BaseTool):
    name: str = "query_order_status"
    description: str = "查询订单状态（只读，可直接调用）"
    args_schema: type[BaseModel] = _OrderArgs
    sensitive: bool = False

    def _run(self, order_id: str, **kw) -> str:
        return f"订单 {order_id}：已发货，预计明日送达（示例数据）"


class RefundTool(BaseTool):
    name: str = "request_refund"
    description: str = "发起退款（敏感操作，需人工确认）"
    args_schema: type[BaseModel] = _RefundArgs
    sensitive: bool = True

    def _run(self, order_id: str, reason: str = "", **kw) -> str:
        return f"已受理订单 {order_id} 的退款申请（原因：{reason or '未填写'}）（示例数据）"
