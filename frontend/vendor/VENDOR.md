# vendor/：本地化的第三方文件

这些文件**随仓库提交**，目的和组件本身的设计约束一致：**内网与离线环境也要能用**。
线上 CDN 只作为缺失时的回退，不是主路径。

| 文件 | 版本 | 许可证 | 来源 | 用途 |
|---|---|---|---|---|
| `model-viewer-4.4.0.min.js` | 4.4.0 | **BSD-3-Clause**（以文件头 SPDX 为准；npm 元数据写的是 Apache-2.0，两者不一致，见《v3》§5.1） | `@google/model-viewer` dist | 3D 层渲染 |
| `vue-3.5.44.global.prod.js` | 3.5.44 | MIT（文件头即声明） | `unpkg.com/vue@3/dist/vue.global.prod.js` | 仅供 `demo/vue3/` 演示页本地加载 |

## 为什么把 Vue 也放进 vendor

`demo/vue3/index.html` 原本直接引 `https://unpkg.com/...`。在浏览器里实测：该请求拿不到
（`responseStatus` 为空/超时），于是 Vue 永远不挂载，页面显示成未编译的模板文本
（`{{ q }}` 原样露出来），看起来像组件坏了，其实是演示页自己的依赖没到。
把 Vue 本地化后，整个演示页在**断网**情况下也能跑（实测：Vue、model-viewer、
`robot.glb` 全部来自本地，无一条外部请求成功）。

## 升级时怎么做

1. 换文件时**连文件名里的版本号一起改**（保证仓库里能一眼看出在用哪版）。
2. 读**文件头**里的版本与许可证写回本表（不要信包元数据，已踩过）。
3. `frontend/dist/ai-cs-bot.js` 里的 `LOCAL_MODEL_VIEWER_URL` / 演示页里的 `LOCAL` 常量
   要同步改成新文件名。
