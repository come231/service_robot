# F18 3D 机器人加载、状态反馈与降级

> 状态：自定义模型 URL 与动画映射已实现；自定义 2D 图标包及资源管理未实现。难度：4/5。核对日期：2026-11-28；未重新检查本机大模型资源。

## 功能作用

给对话增加可识别的机器人入口与工作状态；模型缺失、加载失败或没有动画时，对话仍可使用。

## 实现方式与技术

`<ai-cs-robot>` 使用 model-viewer 渲染模型。外层 `<ai-cs-bot model-src="...">` 将地址映射给内层机器人；独立使用机器人时应写 `<ai-cs-robot src="...">`。独立机器人的动画属性为 idle、talk、think、sorry，外层则用 idle-animation 等属性映射。依赖加载器优先本地 vendor，失败再尝试 CDN，显式 URL 覆盖时只使用该地址。不传模型不加载 3D 资源。

状态 idle、talk、thinking、sorry 映射命名动画，缺片段时以 CSS 反馈；无进展超时与模型错误进入占位降级。robot-ready、loaded、loadMs、animations 等便于观察加载结果。talk-hold-ms 让快速回答也有可见反馈。

## 业务流程

模型属性 → 按需加载渲染器 → 显示加载进度 → 模型成功／降级定型 → 发 ready → 消费 token／工具／异常状态 → 动画或 CSS 展现。

## 难度与亮点

难点是加载完成与界面稳定并非同一时刻，以及状态不能被超短响应抹掉。亮点是明确 ready 事件、动画缺失反馈和对话独立于 3D 的失败隔离；提供减弱动态的 CSS 处理。

## 关联功能

[F17 组件](./F17-web-component.md) 组合形象，[F10 事件](./F10-sse-chat.md) 驱动状态，[F19 启动器](./F19-launcher-drag.md) 将其变为入口。未来扩展见[多项目形象规范](../通用机器人助手-多项目接入与形象扩展规范.md)。

## 当前边界与完善方向

当前无自定义图片 2D renderer、形象 manifest、上传审核和资源版本。无骨骼或动画的模型不会自动产生动作；speaking 视觉反馈也不等于 TTS。README 的 83MB 模型是历史记录且未入库，本轮不复述为实测性能。需补预算、资源切换竞争、卸载释放、独立 2D 与 GPU 失效验证。

## 接口与数据表

接口：`<ai-cs-robot src>`、setState、robot-ready及只读加载状态；外层bot提供model-src映射。无数据库表；静态模型／vendor资源不是形象版本表，当前没有AvatarDefinition的持久管理接口。

## 源码与验证入口

- [机器人及 loader](../../frontend/dist/ai-cs-bot.js)、[依赖说明](../../frontend/vendor/VENDOR.md)、[前端说明](../../frontend/README.md)。
- [机器人回归页](../../frontend/demo/test-robot.html)、[无动画夹具](../../frontend/demo/fixtures/no-anim.glb)。
