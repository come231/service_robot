# F17 可嵌入对话组件与宿主解耦

> 状态：原生与 Vue 示例已存在；通用宿主 SDK 尚为设计。难度：3/5。核对日期：2026-11-28；源码核对，未重跑浏览器。

## 功能作用

用一个自定义元素将输入、消息、状态和机器人嵌入网页，宿主无需采用同一前端框架。

## 实现方式与技术

原生 Custom Elements 注册 `<ai-cs-bot>` 和 `<ai-cs-robot>`，Shadow DOM 封装内部结构与样式。dist JS 无需项目构建工具；3D 依赖单独按需加载。

属性传入 endpoint、model-src、主题、标题与动画；公开 send(text) 方法返回本轮事件。组件保存 thread_id、发送忙碌状态和气泡列表；后端仅通过 HTTP/SSE 契约耦合。

## 业务流程

宿主引入 module → 挂载标签 → connectedCallback 初始化 → 用户输入或宿主 send → fetch 流式处理 → 更新消息与形象 → 完成本轮。

## 难度与亮点

难点是宿主无框架依赖、属性同步和组件生命周期。亮点是对话与形象可分开使用，原生页面与 Vue 示例共用同一实现，便于后续向运维项目扩展。

## 关联功能

消费 [F10 SSE](./F10-sse-chat.md)，组合 [F18 形象](./F18-robot-avatar.md) 和 [F19 启动器](./F19-launcher-drag.md)，显示 [F08 引用](./F08-rag-answer-citations.md)。

## 当前边界与完善方向

现有发送请求只携带 message/thread_id，没有宿主认证票据、项目上下文、导航桥和 Run 管理。Shadow DOM 是封装机制，不是安全沙箱。React、iframe 与桌面未在当前实现中验证；不能直接宣称接入所有平台。下一步按多项目规范抽 Host Adapter 与 Channel SDK。

## 接口与数据表

接口：`<ai-cs-bot>`、send(text)、属性与开合方法；向配置的endpoint发POST。无前端数据库表，会话ID和消息视图在组件内存；服务器消息持久化归F13，尚无通用Host SDK接口实现。

## 源码与验证入口

- [组件实现](../../frontend/dist/ai-cs-bot.js)、[原生演示](../../frontend/demo/plain.html)、[Vue 演示](../../frontend/demo/vue3/index.html)、[组件使用说明](../../frontend/README.md)。
- [解析](../../frontend/demo/test-parser.html)、[形象](../../frontend/demo/test-robot.html)、[启动器](../../frontend/demo/test-launcher.html) 回归页。
