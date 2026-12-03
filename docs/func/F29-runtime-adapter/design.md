# F29 RuntimeAdapter与MockRuntime设计

> 2026-12-03，编码前规格。依赖F28，分支codex/feat/runtime-adapter。

## 用例与边界

统一执行后端的最小异步接口，让上层选择一个Runtime并理解它实际支持的能力。先实现无需模型/网络/业务工具的只读Mock，用于未来运维与外部Agent接口开发和离线验收。它不调度任务，不接入HTTP，不替代旧聊天或实现真实外部Agent。

RuntimeInvocation包含服务端选定的run_id、RunScope与RunRequest快照。runtime_key必须与被选adapter.key一致，防止上层装配意外选择另一个后端；这不是客户端鉴权，身份/对象授权仍由后续应用层承担。

## Python契约

RuntimeAdapter Protocol：key字符串、capabilities不可变集合；stream(invocation)返回异步事件迭代器；async cancel(invocation)与async resume(invocation, input)在不支持时抛UnsupportedRuntimeCapability。最低能力命名为text_streaming、cancellation、resumption；没有声明的approval等需求拒绝绑定，不因接口存在就假定支持。

bind_runtime(adapter, invocation, required=())验证后端key、必需能力，再返回同一个adapter；不自动回退/替换Runtime。key与F28 runtime_key使用相同标识规则。capability只是装配元数据，不授予工具权限。

应用层使用stream_runtime统一校验事件轨迹：run_id一致、seq从1连续递增、成功前必须有message.completed、完成文本后不能再有delta或第二个completed、必须恰有一个终态且终态后不能输出事件。违规抛RuntimeProtocolError；消费者提前关闭或校验失败时关闭支持aclose的上游迭代器，不关闭共享adapter。该守卫不是网络断线恢复或执行租约；外部异常和清理时限仍由真实adapter/应用层定义。

RuntimeEvent：run_id、从1连续递增的局部seq、event_type、JSON对象payload。事件为message.delta(text非空)、message.completed(text字符串)、run.succeeded(空对象)、run.failed(code非空字符串)。只允许上述结构，payload沿用F28标准JSON和32KiB限制。局部seq不是F28全局持久事件seq；应用层负责写仓储时重新分配全局序号。

## Mock业务流程

构造时固定chunks为非空字符串元组，最多128块，每块最多4096字符，全文最多16000字符；不回显Invocation输入。fail_after可为0..块数，用于确定性故障轨迹。

开始迭代时检查绑定 → 逐块yield message.delta（每块之间让出事件循环）→ 成功时yield message.completed与唯一run.succeeded；故障轨迹在指定块数后只输出run.failed终态，不输出完成消息或成功终态。每个订阅独立，不共享迭代器或可变事件payload。提前关闭流不再生成后续事件。

Mock仅声明text_streaming；cancel/resume明确拒绝，不伪装为停止了外部任务。每次stream调用是一次新的模拟执行，不是断线恢复或历史重放；应用层应执行一次并通过F28订阅持久事件。

## 数据设计

无新表、无DDL，见schema.sql。F28仍负责Run和持久事件；本轮集成测试把Mock文本写为业务事件，将终态映射为F28 transition，不修改原仓储协议。Protocol及事件类型不依赖供应商SDK。

## 验收

通过公共接口验证逐块迭代、顺序、成功/失败唯一终态、提前关闭、并发调用隔离、输入快照、能力拒绝和key不匹配；验证事件可持久化并从F28重读。构建产物启动门禁运行一条Mock流，证明打包后也可使用。完成测试→构建→启动后提交推送并等待CI，PR由用户手动创建。
