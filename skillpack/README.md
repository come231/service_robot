# 中文开发流程技能包

整包包含10个可独立安装的技能，英文ID用于稳定调用，中文名称、说明和默认提示用于界面展示。技能不会创建真正的中文斜杠命令别名；使用技能选择器中文名称或下表中的调用提示。

## 中文命令速查

| 中文用途 | 调用提示 |
|---|---|
| 完整开发流程 | 使用 $dev-workflow 按完整规范开发这个功能 |
| 业务梳理与SDD | 使用 $dev-spec 梳理业务并留存规格与验收 |
| 数据库与接口设计 | 使用 $dev-data-api 先完成数据表、SQL与接口设计 |
| 项目开发规范 | 使用 $dev-standards 完善目录、命名、测试和工程规范 |
| TDD测试驱动开发 | 使用 $dev-tdd 按红灯、实现、绿灯逐切片开发 |
| 功能说明维护 | 使用 $dev-feature-docs 同步功能详情、接口数据表和索引 |
| 提交质量门禁 | 使用 $dev-quality-gate 依次验证测试、构建、产物启动 |
| Git管理与提交 | 使用 $dev-git 检查工作区并按授权完成分支与提交 |
| 安全边界审查 | 使用 $dev-security 检查权限、输入和副作用边界 |
| 交付与接续 | 使用 $dev-handoff 整理验证、配置、迁移和交接 |

## 安装

解压ZIP后进入目录，使用Python 3.10或以上：

```powershell
python -X utf8 install.py --list
python -X utf8 install.py --dry-run
python -X utf8 install.py
```

默认位置为CODEX_HOME/skills，未设置时为用户目录.codex/skills。按需安装或安装到测试目录：

```powershell
python -X utf8 install.py --skills dev-spec dev-data-api dev-tdd --target ./installed-skills
```

同名目录存在时整次安装拒绝覆盖；先预览并自行检查版本，不提供强制覆盖或删除旧技能选项。安装完成后新建会话或刷新宿主技能发现；是否需要重启由宿主行为决定，不保证当前会话立即出现。

也可手动把skills下选定目录复制到支持SKILL.md的宿主发现目录。agents/openai.yaml是Codex界面元数据，其他宿主可能不显示中文名称，但仍可阅读技能正文。

## 使用边界

这些是可移植的开发行为规范，不附带任意项目的构建链、生产依赖或Git授权。技能会先读取目标工作区约定；路径与命令从该项目发现，缺少必须检查时先补齐并留存设计，不假装通过。

dev-standards携带原项目规范与工程清单作为参考，其中原项目现状不等于其他项目事实。其余技能可独立使用，总入口按需协作。安装不写项目AGENT.md、不配置Git hook、不提交、不推送、不部署，也不自动运行SQL。

源包位于仓库skillpack；从仓库执行 `python scripts/package_skills.py` 重新生成ZIP，输出在被忽略的.quality/distributions，不向个人全局目录安装。
