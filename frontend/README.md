# 前端：机器人形态智能客服组件

当前认证、Skill 调用和人工消息回传接入方式见 [框架接入手册](../docs/framework-integration.md#6-身份与前端嵌入)。组件新增 `tokenProvider` / `accessToken`、`send(text, options)`、`threadId`、`resetSession()`、`pollMessages()`，在等待人工和审核时自动接收增量回传消息。访客页面只能持有短期访客令牌。

## 交付形态

原生 Web Component，**单文件、零构建、零框架依赖**。
宿主不装框架任何依赖，只引一个 JS 文件 + 一个标签。

```html
<script type="module" src="dist/ai-cs-bot.js"></script>
<ai-cs-bot endpoint="http://127.0.0.1:8123/api/chat"
           model-src="../dist/robot.glb"
           idle-animation="Idle"
           talk-animation="Talk"
           think-animation="Thinking"
           sorry-animation="Apologize"></ai-cs-bot>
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
| `idle-animation` / `talk-animation` / `think-animation` / `sorry-animation` | ✕ | GLB 内的**命名动画**名，默认 `Idle` / `Talk` / `Thinking` / `Apologize` |
| `load-timeout` | ✕ | 判定「加载没有任何进展」的毫秒数，默认 30000。**只在完全没进展时才降级**，不会把「还在下」误判成「坏了」 |
| `talk-hold-ms` | ✕ | 「说话」状态至少停留多久（默认 700）。见下文「为什么要留尾」 |
| `model-viewer-url` | ✕ | 覆盖 model-viewer 的 CDN 地址（**内网/离线环境必须用它指向本地副本**） |
| `launcher` | ✕ | **启动器模式**：进入页面只显示 3D 形象，点击形象才展开对话。不设则保持旧版「左形象右对话」卡片 |
| `open` | ✕ | 对话是否展开（launcher 模式下生效）。可由宿主设置，也由组件内部维护 |
| `title` / `welcome` / `placeholder` / `theme` | ✕ | 外观 |

## 启动器模式（`launcher`）

默认形态是「左形象、右对话」的卡片。加上 `launcher` 后变成：

```
进入页面          点击 3D 形象              对话展开
┌──────────┐      ┌──────────┐          ┌──────────┐ ┌────────────┐
│          │      │          │          │          │ │ 智能客服 × │
│  机器人   │  →   │  机器人   │    →     │  机器人   │ │ 对话区      │
│          │      │          │          │          │ │ 输入框      │
└──────────┘      └──────────┘          └──────────┘ └────────────┘
```

- **机器人可自由拖动**：按住 3D 形象在页面内移动（自动限制在视口内，不会拖丢）；
  位移不足 5px 仍按点击处理，拖完的 400ms 内会抑制 click，避免「拖一下就弹对话」。
- **对话卡默认关闭**，点击 3D 形象才展开；`×` 或 `Esc` 收起；形象有键盘焦点时
  `Enter` / 空格也可开合。
- **对话卡可单独拖动**：按住标题栏移动，用来调整它相对机器人的位置。调整后该
  「相对偏移」会被记住 —— 再拖动机器人时，对话卡保持同样的相对位置一起走。
- 没手动拖过对话卡时，默认放机器人右侧（底边对齐）；右侧放不下自动换左侧，
  两侧都放不下再放下方/上方；最终都夹取在视口内。
- launcher 模式下模型关闭了 `camera-controls`，且 3D 画布不接收指针事件，
  拖拽移动机器人而不是旋转模型。
- 3D 加载失败/没有模型时，占位区域仍可点击/拖动，对话功能不受影响。
- 不设 `launcher` 时行为与旧版完全一致，宿主可按需选择。

```html
<ai-cs-bot launcher endpoint="http://127.0.0.1:8123/api/chat"
           model-src="../dist/robot.glb"></ai-cs-bot>
```

## 只读接口（宿主/测试用）

| 成员 | 含义 |
|---|---|
| `robot.ready` | 3D 层是否已定型（模型可交互 / 已降级 / 本来没给模型） |
| `robot-ready` 事件 | 与 `ready` 同时机派发，`detail` 带 `{loaded, animations, loadMs, mode}` |
| `robot.loaded` / `robot.loadMs` | `model-viewer` 的加载状态 / 加载耗时（毫秒） |
| `robot.animations` | 模型内可用的命名动画名 |
| `robot.getAttribute('data-animations')` | 同上（DOM 可直接读，便于自动化断言） |
| `robot.getAttribute('data-missing-animation')` | 最近一次因为「模型里没有该命名动画」而退回 CSS 的名字 |
| `bot.chatOpen` | 对话是否展开（`launcher` 模式下） |
| `bot.openChat()` / `bot.closeChat()` / `bot.toggleChat()` | 主动控制对话开合（宿主按钮、Vue 方法调用等） |

> ⚠ `robot.ready` 与 `model-viewer.loaded` **不是同一时刻**：`loaded` 刚变 true 时，
> 组件还没收掉进度层、也还没写 `data-animations`。要等「表现稳定」就等 `ready`。
> （这条是测试里真踩到的竞态，已固化成用例。）

## 与后端解耦的方式

组件**不 import 框架任何代码**，只认一套 SSE 事件协议：

| 事件 | 语义 | 组件行为 |
|---|---|---|
| `token` | 增量文本 | 追加渲染 + 切 3D 到「说话」 |
| `tool_call` | 正在调用 function | 展示进度 + 3D 切「思考」 |
| `handoff` | 转人工 | 提示已转接 + 切回「待机」 |
| `refusal` | **拒答** | 黄色虚线气泡，**不伪装成正常回答** + 切「出错」 |
| `done` | 结束 | 渲染引用出处（若带 `citations`） |
| `error` | 错误 | 红色气泡，不暴露内部细节 + 切「出错」 |

每帧都带 `thread_id`，所以前端从任意一帧就能拿到续话所需的会话 ID。

## 四个状态怎么落地（当前模型的关键点）

```
state → 模型里有该命名动画？ 有 → setAttribute('animation-name', 名字) + play()
                            没有 → 打 data-cue="<state>"，由 CSS 表现
```

CSS 反馈（`data-cue` 驱动，样式在 `dist/ai-cs-bot.js` 的 `ROBOT_STYLE` 里）：

| 状态 | 效果 |
|---|---|
| `talk` | 轻微上下浮动 + 1.2% 缩放，1.1s 循环 |
| `thinking` | 缓慢呼吸（饱和度/亮度） |
| `sorry` | 左右轻抖两次后停 |
| `idle` | 无额外动作 |

**为什么必须有这一层**：`frontend/dist/robot.glb` 目前**一个命名动画都没有**
（1.5M 三角面、无骨骼，见下节）。没有这层的话，模型能显示但四个状态全都「静悄悄」，
使用者会以为组件坏了。现在：模型加载成功但缺动画时，控制台明确说缺哪个名字，
DOM 上留 `data-missing-animation` 可查，界面上有 CSS 反馈可看。
模型导出时补上 `Idle` / `Talk` 等命名动画后，**不改一行代码**就会自动切成真动画。

另外两个刻意的行为：

- **只在状态变化时动 3D**。每收到一个 token 都重设 `animation-name` 会让动画反复重头播
  （表现为「说话动画卡在第一帧」），所以状态机做了去重。
- **「说话」留尾 `talk-hold-ms`**。占位/小模型下整轮回答可能 5ms 就流完，`finally` 立刻切
  `idle` 会把「说话」压成看不见。现在保证最后一个 token 之后至少停留 700ms。

## 3D 的四个降级（都打 warn，都不影响对话）

1. **不传 `model-src`**：3D 层完全不加载，只有对话。
2. **model-viewer 脚本加载失败**：退成 CSS 圆形占位。
3. **模型加载失败 / `load-timeout` 内毫无进展**：退成圆形占位；`talk` 会在圆上脉冲。
4. **模型加载成功但没有命名动画**：正常显示模型，状态改用 CSS 反馈（见上）。

加载期间显示进度条与百分比。**83MB 的模型不能留一块空白** —— 否则看起来就是「坏了」。

## 本地验证

```bash
# 后端（另开一个终端）
cd backend && PYTHONPATH=src ../.venv/Scripts/python.exe -m uvicorn app:app --port 8123

# 前端
cd frontend && ../.venv/Scripts/python.exe -m http.server 8124

#   http://127.0.0.1:8124/demo/plain.html        原生 HTML 挂载（3D + 真后端）
#   http://127.0.0.1:8124/demo/vue3/index.html   Vue 3 挂载（Vue 与 3D 都走本地 vendor）
#   http://127.0.0.1:8124/demo/test-parser.html  SSE 解析器回归（7 项，浏览器内执行）
#   http://127.0.0.1:8124/demo/test-robot.html   状态机与降级回归（12 项，浏览器内执行）
#   http://127.0.0.1:8124/demo/test-launcher.html 启动器开合回归（15 项，浏览器内执行）
```

## 相对路径的一条硬规矩

`model-src` 与 `<script src>` 都是**相对页面**解析的，不是相对 `dist/`：

| 页面 | 正确写法 |
|---|---|
| `demo/plain.html` | `../dist/robot.glb`、`../dist/ai-cs-bot.js` |
| `demo/vue3/index.html`（深一层） | `../../dist/robot.glb`、`../../dist/ai-cs-bot.js` |

这条踩过两次：第一次是 `plain.html` 写成 `robot.glb`（被请求成 `/demo/robot.glb`）；
第二次是 `vue3/index.html` 写 `../dist/...`（被请求成 `/demo/dist/...`，脚本 404，
整页静默空白）。所以 vue3 页里加了一条自检：组件脚本没加载就在页面上写红字，不再装作没事。

`frontend/vendor/` 里的第三方文件（model-viewer、Vue）见 `vendor/VENDOR.md`。

`test-launcher.html` 的 15 项断言覆盖：初始只有形象、启动提示、3D 层加载且禁用相机控制
与指针事件、按钮语义、点击展开、对话卡单独拖动、拖动机器人时对话卡保持相对位置跟随、
`×` 收起、公开方法、Esc、Enter、真实 `model-viewer` 上的拖动移动、拖动后 click 抑制、
直接 `send()` 自动展开、普通模式不受影响。

`test-robot.html` 的 12 项断言覆盖：加载成功但无命名动画、四状态 CSS 反馈真的生效
（比对 `getComputedStyle(...).animationName`，不是只看属性）、重复 `setState` 不重设动画、
缺动画时记录名字、不给 `src`、地址坏掉、进度层在 load 后隐藏、`robot-ready` 契约。
结果写在 `window.__RESULT__`（可用浏览器工具直接读，不需要人工看图）。

## 当前模型状态（`dist/robot.glb`，本机实测）

| 项 | 值 |
|---|---|
| 文件 | 83,017,148 字节（≈79MB 二进制 + 35MB 未压缩 PNG 贴图） |
| 导出 | Khronos glTF Blender I/O v4.0.43 |
| 命名动画 | **0 个**（待补 `Idle` / `Talk` / 可选 `Thinking` / `Apologize`） |
| 骨骼 | **无**（skins = 0） |
| 几何 | 1 个 mesh / 1 个 node，约 1,499,546 三角面 |
| 尺寸 | `getDimensions()` = 0.85 × 1.12 × 0.78（Y 轴为高 1.12 米，朝向正确） |
| 加载耗时 | 约 1.5–2.4 秒（localhost；79MB 传输 241ms，其余是解析与首帧） |

模型侧待办：补骨骼 + 命名动画；减面到 3–8 万、贴图降到 1–2K 并转 WebP/KTX2、
再走 Draco/meshopt —— 否则移动端不现实。模型本体**未入库**（83MB，见根 `.gitignore`）。

## 尚未做

- npm 包化留到迭代阶段。
- 无「口型同步」：那需要专门的口型动画或 viseme 驱动，属模型侧的事，不是组件的事。

## 机器人命名动画（2026-10 更新）

`dist/robot.glb` 已替换为**带 15 个命名动画 + 骨骼蒙皮**的版本（约 20MB / 13 万三角，模型源文件见 `../Robot/机器人模型_动画.glb` 全精度版与 `../Robot/robot_anim.blend` 工程文件）。组件**零代码改动**：`<ai-cs-robot>` 的状态机会自动按名播放，CSS 假动画退化为兜底方案。

### 状态机自动接线（无需改动）

| 组件状态 | 播放的动画 | 内容 |
|---|---|---|
| `idle` | `Idle` | 呼吸浮动 + 周期眨眼 + 手臂缓摆 + 重心左右转移（循环） |
| `talk` | `Talk` | 嘴部开合 + 点头 + 双臂交替大幅手势 + 身体节奏（循环） |
| `thinking` | `Thinking` | 歪头 + 目光游移 + 右手托下巴 + 左手背后 + 缓慢重心踱步（循环） |
| `sorry` | `Apologize` | 深鞠躬 + 八字眉 + 双臂后展 + 屈膝（单次） |

### 其他可手动触发的动画

`Blink`（眨眼）、`Angry`（生气）、`Coquettish`（撒娇）、`Cute`（卖萌）、`Jump`（跳跃）、`Roll`（前滚翻）、`Spin`（转圈）、`PhoneCall`（打电话）、`Wave`（挥手+手指摆动）、`Nod`（点头）、`Shake`（摇头）、`Sit`（坐下：坐-安坐-起立循环）、`Clap`（鼓掌）、`ThumbsUp`（点赞）。

```js
const mv = document.querySelector('model-viewer');
mv.setAttribute('animation-name', 'Wave');   // 切换动画
mv.play();
// 例：客服转人工时 mv.setAttribute('animation-name','PhoneCall')
// 例：用户好评时  mv.setAttribute('animation-name','Cute')
```

单次类动画（Jump/Roll/Spin/Wave/Apologize/Blink）首尾均为静止姿态，被 model-viewer 循环播放也不穿帮；循环类（Idle/Talk/Thinking/PhoneCall/Angry/Coquettish/Cute/Nod/Shake）本身为无缝循环。

验收/演示页：`demo/anim-test.html`。打开方式二选一：**双击 `frontend/启动动画预览.bat`**（自动起本地服务器并打开浏览器，看完关闭最小化的服务器窗口即可）；或手动在 `frontend/` 目录执行 `python -m http.server 8124` 后访问 `http://127.0.0.1:8124/demo/anim-test.html`。页面可逐个试播全部 15 个命名动画。

### 模型侧实现备注

- 表情系统（v2 样式，2026-10-24 按参考图更新）：面部屏幕上的发光五官为叠加小面片——**竖椭圆大眼（各带左上白色高光点，随眨眼一起动）** + **粗圆头微笑弧嘴（默认即微笑）** + 橙色眉（生气/难过时滑出）。绑定专用骨骼 `eye.L/R`、`mouth`、`brow.L/R`：眨眼=眼睛压扁并微降、说话=弧线粗细脉动、生气=弧线翻转成撇嘴+怒眉、难过=小撇嘴+八字眉，全部为骨骼 TRS 动画，任何 glTF 运行时原生支持。
- 骨架（2026-10-24 精细化改造后）：34 关节——新增大腿/小腿（可屈膝坐下）、手掌+三指+拇指（可拍手/点赞/手指摆动）；腿部与手部为带关节环的分段几何，靴子与手掌独立部件（root/hips/chest/neck/head/ear.L/R/肩-臂-手×2/foot×2 + 5 面部骨），自动权重蒙皮。
- 减面版与全精度版动画完全一致；后续可在 `Robot/robot_anim.blend` 中继续调整动画后重新导出。
