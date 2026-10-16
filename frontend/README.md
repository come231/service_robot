# 前端：机器人形态智能客服组件

## 交付形态

原生 Web Component，**单文件、零构建、零框架依赖**。
宿主不装框架任何依赖，只引一个 JS 文件 + 一个标签。

```html
<script type="module" src="dist/ai-cs-bot.js"></script>
<ai-cs-bot endpoint="http://127.0.0.1:8123/api/chat"
           model-src="../dist/robot.glb"
           idle-animation="Idle"
           talk-animation="Talk"></ai-cs-bot>
```

## 两个元素

| 元素 | 职责 |
|---|---|
| `<ai-cs-robot>` | **只负责 3D 形象**。可单独嵌到任意位置，用 `setState('idle'\|'talk'\|'thinking'\|'sorry')` 驱动 |
| `<ai-cs-bot>` | 对话面板 + 内嵌 `<ai-cs-robot>`。公开方法 `send(text)`，返回本轮收到的事件数组 |

## 属性

| 属性 | 必需 | 说明 |
|---|---|---|
| `endpoint` | ✅ | 后端会话地址；**这是与后端的唯一耦合点** |
| `model-src` | ✕ | GLB/glTF 地址。**不传则完全不加载 3D 资源**，只有对话层 |
| `idle-animation` / `talk-animation` | ✕ | GLB 内的**命名动画**名，默认 `Idle` / `Talk` |
| `model-viewer-url` | ✕ | 覆盖 model-viewer 的 CDN 地址（**内网/离线环境必须用它指向本地副本**） |
| `title` / `welcome` / `placeholder` / `theme` | ✕ | 外观 |

## 与后端解耦的方式

组件**不 import 框架任何代码**，只认一套 SSE 事件协议：

| 事件 | 语义 | 组件行为 |
|---|---|---|
| `token` | 增量文本 | 追加渲染 + 切 3D 到「说话」 |
| `tool_call` | 正在调用 function | 展示进度 + 3D 切「思考」 |
| `handoff` | 转人工 | 提示已转接 |
| `refusal` | **拒答** | 黄色虚线气泡，**不伪装成正常回答** |
| `done` | 结束 | 渲染引用出处（若带 `citations`） |
| `error` | 错误 | 红色气泡，不暴露内部细节 |

每帧都带 `thread_id`，所以前端从任意一帧就能拿到续话所需的会话 ID。

## 3D 的两个降级

1. **不传 `model-src`**：3D 层完全不加载，只有对话。
2. **model-viewer 或模型加载失败**：打一条 warn，退成 CSS 圆形占位 + 「说话」脉冲动画，**对话不受影响**。

## 本地验证

```bash
# 后端（另开一个终端）
cd backend && PYTHONPATH=src ../.venv/Scripts/python.exe -m uvicorn app:app --port 8123

# 前端
cd frontend && ../.venv/Scripts/python.exe -m http.server 8124
# 浏览器打开 http://127.0.0.1:8124/demo/plain.html
```

## 尚未做（等你给模型）

- `frontend/dist/robot.glb` 还不存在 —— 模型到位后放进 `dist/`，或把 `model-src` 指向实际路径。
- 模型需要含命名动画 `Idle` / `Talk`（见《需求分析与技术选型 v3》§4.5）。
- npm 包化留到迭代阶段。
