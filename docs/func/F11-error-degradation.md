# F11 上游异常、受控降级与错误脱敏

> 状态：模型流故障分支已实现，未形成统一全链路恢复。难度：4/5。核对日期：2026-11-28；源码核对。

## 功能作用

模型超时、限流或连接失败时给用户明确结果，并避免将上游错误中的常见密钥直接送入界面。

## 实现方式与技术

供应商适配层统一包装 MissingApiKey、ModelConfigError 和 ProviderError。`redact()` 用正则遮盖常见 sk、Bearer 和 API key 模式，`safe_error()` 再压缩换行和长度。

生成零 token 失败返回 refusal + done；已经吐字后失败返回 error + `done(stage=error)`，历史记为生成中断。图执行异常另外捕获，输出 error 后返回。

## 业务流程

请求上游 → 成功输出，或抛异常 → 适配层包装 → API 判断是否已有正文 → 拒答／中断错误 → 保留本轮语义 → 前端提示。

## 难度与亮点

难点是已展示正文后不能再伪装整轮没有回答。亮点是根据已输出内容划分故障语义，避免用户误解；脱敏集中复用，不由各供应商各写一套规则。

## 关联功能

[F03 模型](./F03-chat-model.md)、[F04 向量](./F04-embeddings.md) 包装错误，[F10 SSE](./F10-sse-chat.md) 交付，[F09 拒答](./F09-refusal-policy.md) 承接零输出故障。

## 当前边界与完善方向

图异常与未知 phase 路径只有 error，未保证 done 收尾；HTTP 200 也不表示业务成功。正则脱敏不等于任意敏感数据都安全，原始异常日志与管理索引错误仍需统一检查。未实现熔断、跨供应商故障切换、执行幂等和断线恢复；不应把当前受控降级描述为完整容灾。[F25](./F25-async-streaming.md) 的worker桥保留原零输出／半途失败契约，并在结束或取消边界关闭请求迭代器；不能强制终止在途同步调用。

## 接口与数据表

接口：ProviderError/redact/safe_error；聊天的error、refusal、done事件。无专属错误表；部分结果通过F13记消息，日志为运行输出，不是持久审计表。

## 源码与验证入口

- [错误类型与脱敏](../../backend/src/cs_framework/errors.py)、[公开安全错误](../../backend/src/cs_framework/api/events.py)、[生成异常分支](../../backend/src/cs_framework/api/app.py)。
- [异常与脱敏测试](../../backend/tests/test_openai_providers.py)、[流超时／半途失败测试](../../backend/tests/test_api.py)。
