# F15 业务能力包与提示词模板

> 状态：两个模块已实现；默认聊天未贯通自动匹配与配置模板。难度：3/5。核对日期：2026-11-28；源码核对。

## 功能作用

将一组业务工具、提示词片段与触发条件组织成能力包；将提示词从业务代码中抽出，为场景复用提供基础。

## 实现方式与技术

SkillSpec 保存 functions、prompt_fragment、triggers；SkillRegistry.register 验证所引用的工具已存在，match 使用关键词选择能力包。`RagPipeline.build_prompt(skill=...)` 支持调用方显式追加片段。

另一侧 PromptLoader 读取 prompts.toml，合并 default 与 profile，提供系统、用户、能力包模板和拒答话术。`CS_PROMPT_PROFILE` 选择 profile；应用将 loader 保存到 app.state。

## 业务流程

模块调用：先注册工具 → 注册 SkillSpec → match → 调用方将选中包传入 prompt 构建。模板调用：读取 TOML → 选 profile → 默认项回退 → 格式化系统／用户消息。这两条流程目前没有在默认 chat 内串接。

## 难度与亮点

难点是工具集合、触发规则与提示词一致，而不是仅改语气。亮点是注册时阻止悬空工具引用；提示词模板支持默认继承，便于后续场景包演进。

## 关联功能

引用 [F14 工具](./F14-tool-gateway.md)，扩展 [F08 prompt](./F08-rag-answer-citations.md)，配置可由 [F16 管理](./F16-admin-diagnostics.md) 读取。

## 当前边界与完善方向

启动只创建空 SkillRegistry，未见默认业务包注册或聊天 match 调用。prepare 不传 skill，RAG prompt 仍硬编码；加载模板不等于影响作答。未知 profile 会回退默认；无热更新与提示词版本管理。本功能的业务 SkillSpec 与本次新增的编码 Agent `SKILL.md` 是两种不同用途。

## 接口与数据表

接口：SkillRegistry.register/match、PromptLoader格式化方法；`GET /api/skills`，另有待修 `GET /api/admin/prompts`。无关系表；声明在进程内，模板在prompts.toml，当前无提示词版本表或场景包发布表。

## 源码与验证入口

- [能力包注册](../../backend/src/cs_framework/tools.py)、[模板加载](../../backend/src/cs_framework/prompts.py)、[模板配置](../../backend/config/prompts.toml)、[prompt 使用点](../../backend/src/cs_framework/pipeline.py)。
- [能力包测试](../../backend/tests/test_gateway.py) 覆盖引用校验与声明组合；当前测试目录未见 PromptLoader 专项测试。
