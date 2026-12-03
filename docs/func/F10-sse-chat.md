# F10 流式对话 API 与 SSE 解析

> 状态：前后端主路径已实现。难度：4/5。核对日期：2026-11-28；未在本轮重新运行浏览器回归。

## 功能作用

用户提交消息后逐步看到回答，同时接收拒答、人工接管或异常事件，减少等待期间的空白感。

## 实现方式与技术

FastAPI `POST /api/chat` 接收 message 和可选 thread_id；空消息返回 400，未指定会话时生成 UUID。`EventSourceResponse` 发送六类声明事件：token、tool_call、handoff、refusal、done、error，每帧携带 thread_id。

浏览器使用 fetch POST 与 ReadableStream，不是原生 EventSource；TextDecoder 流式解码，缓冲区保留未完整帧。解析器兼容 CRLF／LF 与多行 data，JSON 解析失败退为文本结构。

## 业务流程

输入 → 创建用户消息 → POST → 后端执行图 → 按分支发事件 → 前端拆帧与更新气泡 → done 补引用 → 解除发送锁。

## 难度与亮点

难点是网络 chunk 不等于业务帧，中文字符也可能跨 chunk；需要缓冲和流式解码。亮点是明确解决 CRLF 帧边界和跨 chunk 解析，并将解析纯函数暴露给回归页。

## 关联功能

驱动 [F17 对话组件](./F17-web-component.md)、[F18 机器人状态](./F18-robot-avatar.md)，承载 [F08 作答](./F08-rag-answer-citations.md)、[F09 拒答](./F09-refusal-policy.md) 和 [F12 人工](./F12-human-handoff.md)。

## 当前边界与完善方向

没有 Run ID、持久事件日志、重放游标、网络重连续传和服务器取消接口。tool_call 已声明并可显示，但主路径未发起工具执行。前端忙碌锁仅限制单组件，后端无同会话并发控制；流尾未完整帧也没有持久恢复。不能宣称任务级可靠执行。2026-11-28 [F25](./F25-async-streaming.md) 已将图、记忆和同步模型分块从事件循环隔离到受控worker池；同步SDK本身仍未原生异步化。

## 接口与数据表

接口：`POST /api/chat`，请求message/thread_id；六类SSE事件见F10正文和api/events.py。无独立传输表；间接使用F13消息表与F12图checkpoint，当前无runs/events关系表或事件日志。

## 源码与验证入口

- [API](../../backend/src/cs_framework/api/app.py)、[事件契约](../../backend/src/cs_framework/api/events.py)、[浏览器解析与 send](../../frontend/dist/ai-cs-bot.js)。
- [API 测试](../../backend/tests/test_api.py)、[解析回归页](../../frontend/demo/test-parser.html)。
