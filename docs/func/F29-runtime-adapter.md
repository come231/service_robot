# F29 执行后端契约与MockRuntime

> 状态：Python契约、流校验器与只读Mock已实现；未接入HTTP或真实Agent。难度：4/5。更新：2026-12-03。

## 功能与流程

上层通过统一接口选择执行后端，并按实际能力决定能否绑定场景。Mock提供离线、确定性的成功/失败轨迹，供后续网页、运维和Agent接入测试。

可信应用层创建RuntimeInvocation → bind_runtime校验后端key和所需能力 → stream_runtime逐条校验事件 → 上层将文本保存到F28，将终态映射到状态转换。绑定失败不自动替换后端。

## 实现方式与技术

Python Protocol描述RuntimeAdapter，类型仅依赖标准库和F28，无模型SDK。能力使用frozenset，已定义text_streaming、cancellation、resumption；Mock只声明文本流，cancel/resume明确抛UnsupportedRuntimeCapability。未定义的approval需求拒绝绑定。能力声明不授予业务权限。

流守卫检查run_id、从1递增的局部seq、文本完成顺序和唯一终态。串运行、序号错误、无终态、重复完成和终态后输出均失败；payload重新验证并复制，提前关闭或失败时关闭支持aclose的上游迭代器。真实上游异常和清理超时仍由adapter/应用层处理。

Mock逐块异步输出并让出事件循环；fail_after可模拟零输出或部分输出失败，失败后不再发完成消息/成功终态。每次stream都是新模拟执行，不是历史恢复；断线恢复应由未来应用层读取F28事件。

## 接口与数据表

| 接口 | 职责 |
|---|---|
| RuntimeInvocation | 固定run_id、可信作用域、请求快照 |
| RuntimeEvent | message.delta/completed、run.succeeded/failed和局部序号 |
| RuntimeAdapter.stream/cancel/resume | 后端公共异步接口 |
| bind_runtime | 校验后端和必需能力，不自动回退 |
| stream_runtime | 校验轨迹并清理可关闭的上游迭代器 |
| MockRuntime(chunks, fail_after) | 配置式只读模拟，不访问模型、网络、工具 |

没有新增HTTP接口、数据表或DDL。参数与错误见[设计](./F29-runtime-adapter/design.md)，[SQL说明](./F29-runtime-adapter/schema.sql)明确无DDL。[F28](./F28-run-event-store.md)负责持久化；adapter局部seq不能直接作为仓储全局seq。

## 示例

在已配置backend/src导入路径的Python环境中：

```python
import asyncio
from contextlib import aclosing
from cs_framework.domain.runs import RunRequest, RunScope
from cs_framework.runtimes.contracts import RuntimeInvocation, stream_runtime
from cs_framework.runtimes.mock import MockRuntime

async def demo():
    task = RuntimeInvocation("run-1", RunScope("shop", "assistant", "user", "conversation"),
                             RunRequest("查询订单", "mock"))
    async with aclosing(stream_runtime(MockRuntime(("模拟", "回答")), task)) as events:
        async for event in events:
            print(event.event_type, event.payload)

asyncio.run(demo())
```

示例只输出配置文本，不查询订单。消费者提前停止时需使用aclosing或显式aclose；完整轨迹校验要求消费到迭代结束。

## 亮点与边界

难点是统一方法不代表统一语义。能力拒绝、固定绑定和事件守卫可及早暴露能力缺失与异常轨迹。Protocol结构符合性不证明真实后端正确，未来adapter需要契约和真实连接验证。

当前不提供真实Agent、BuiltinRuntime、调度、租约、审批、写工具、HTTP/SSE恢复或身份授权。scope必须来自可信服务端，不能使用客户端自报字段代替认证。Mock可并发使用，第三方adapter并发安全由其实现保证。

## 源码与验证

[契约及守卫](../../backend/src/cs_framework/runtimes/contracts.py)、[Mock](../../backend/src/cs_framework/runtimes/mock.py)、[专项测试](../../backend/tests/test_runtime_adapter.py)、[产物启动](../../scripts/smoke_service.py)。专项43项通过，覆盖能力、绑定、增量、终态、隔离、清理、非法轨迹和F28持久化。全量及线上CI以当次报告为准。
