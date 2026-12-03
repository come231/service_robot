# F25 SSE 同步工作的线程池隔离

> 状态：已实现，相关HTTP与流桥接回归20项通过；完整提交门禁结果另行记录。难度：4/5。日期：2026-11-28。分支：codex/feat/async-streaming。

## 功能作用

同步检索、图执行、会话存储和模型分块等待期间，让事件循环继续调度健康检查和其他聊天请求，避免一条慢模型请求冻结服务调度。

## 实现方式与技术

API使用Starlette run_in_threadpool执行同步图、记忆和启动索引，使用新的stream_in_threadpool桥接同步模型迭代器。桥接在AnyIO共享容量受控的worker池创建迭代器、逐次next并交付块，不提前收集全文。

每个请求拥有自己的迭代器，finally中以取消屏蔽区在线程池调用其close；不关闭共享模型客户端。人工resume的同步图与消息写入同样隔离。模型SDK和存储实现保持原同步接口，无新增依赖。

## 业务流程

接收消息 → worker读取历史并追加输入 → worker执行图 → 按原拒答／人工／生成分支输出 → worker逐块消费模型并及时发token → worker写消息 → done。客户端取消后不继续主动消费；在途同步next需等其返回或超时后才能完成清理。

## 难度与亮点

难点是“异步HTTP路由”不自动使内部同步工作非阻塞，以及取消与迭代器资源处理。亮点是局部调度适配保持原业务和供应商接口，用并发HTTP与增量消费测试验证实际效果，而非只把def改成async def。

## 接口与数据表

不新增HTTP接口、数据表或DDL。POST /api/chat、POST /api/handoff/resume及已有SSE契约保持不变。业务与契约见 [design.md](./F25-async-streaming/design.md)，[schema.sql](./F25-async-streaming/schema.sql)留存无DDL结论。原会话表、checkpoint仍由原功能负责。

## 关联功能

改进 [F10流式对话](./F10-sse-chat.md)，保留 [F11异常语义](./F11-error-degradation.md)、[F12人工恢复](./F12-human-handoff.md) 和 [F13记忆](./F13-session-memory.md) 行为；本功能不实现F23多轮上下文或管理员鉴权。

## 当前边界与完善方向

同步SDK没有变成原生异步；线程不能安全强杀，断线取消的清理时延仍受在途调用超时影响。worker池饱和时其他同步路由也会排队，不能宣称无限并发。不同next可能分配到不同worker，适配器必须支持顺序调用而无线程亲和要求。未增加同会话并发串行化、Run事件恢复或外部副作用幂等。

## 源码与验证入口

- [API调度](../../backend/src/cs_framework/api/app.py)、[同步流桥](../../backend/src/cs_framework/api/streaming.py)。
- [新增并发与清理测试](../../backend/tests/test_async_streaming.py)：模型／图／历史慢调用时health可调度，另一个聊天可完成，增量消费与早停close，AnyIO取消后清理。
- [已有API回归](../../backend/tests/test_api.py)：作答、引用、零token失败、部分token失败、拒答及人工恢复。相关测试合计20 passed，真实模型与浏览器未重跑。
