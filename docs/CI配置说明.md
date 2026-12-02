# GitHub Actions三阶段检查与Copilot审查

## 当前GitHub入口（2026-12-03）

[GitHub工作流](../.github/workflows/quality.yml)在PR创建、源提交更新、重新打开和ready_for_review，以及main/master/dev/codex/feat/**推送时运行；默认分支也可手动触发。按tests → build → service串行执行，任何失败或跳过都不能放行。检出PR源SHA，当前不是合并结果的集成测试。

[测试服务](../ci/milvus-compose.yml)固定使用Milvus 2.6.25单容器，嵌入etcd并使用本地存储；[etcd配置](../ci/embed-etcd.yml)只读挂载，临时数据卷在结束后清理。默认只发布127.0.0.1:19530；本地复现可设置CI_MILVUS_PORT=19532并指定独立Compose项目名，避免影响已有服务。此模式覆盖Milvus集成行为，不验证外部MinIO/S3。

PR #5运行46933199285已实际触发，但旧配置拉取minio/minio被拒绝，测试尚未执行。本地复现了相同报错；本次移除该镜像依赖，改用Milvus官方支持的embedded/local模式。修复后仍须推送并观察新一轮GitHub运行，不能把旧失败运行写成通过。

失败时启动步骤打印容器状态和尾部日志，并保持原非零退出码；.quality中的JUnit、阶段状态、日志和ZIP通过artifact归档7天。清理仅操作当前临时执行器的Compose测试服务。

Copilot通过GitHub仓库Rulesets独立触发：开启Automatically request Copilot code review和Review new pushes；自定义审查规范见[中文指引](../.github/copilot-instructions.md)。原生review评论保存在PR，不需要自建模型密钥；与三步CI并行触发，不保证最后执行，也没有自建high/critical阻断逻辑。将Tests / Build / Service设为合并必需检查，并按需要开启审查对话解决要求。实际权益、规则和合并限制由管理员配置。

平台首次启用：确保工作流及ci/文件已提交到被检查分支、Actions被允许运行；创建PR并追加commit验证Checks，再配置必需检查。依赖尚未全量锁定；离线启动验收不代表生产模型质量或默认生产装配通过。

官方模式依据：[Milvus单容器安装脚本](https://github.com/milvus-io/milvus/blob/v2.6.25/scripts/standalone_embed.sh)。下面保留原Gitee配置说明，仅供历史兼容，不用于GitHub启用。

## 历史：Gitee Go配置

> 更新：2026-12-02。使用Python／静态资源构建，不执行Maven。代码与本地验证不表示Gitee平台已启用、PR已触发或AI已真实审查。

## 配置文件与三步

[PR配置](../.workflow/quality.yml)监听PR创建与源提交更新，定义tests → build → service → ai_review四阶段；[Push配置](../.workflow/quality-push.yml)独立保留原三步。

1. 检出触发提交，创建本次隔离worktree与venv，安装依赖，运行严格pytest、离线黄金集、文档检查。
2. 编译／语法与配置检查，生成前后端ZIP及哈希。
3. 校验同一ZIP，启动隔离后端与静态服务，检查健康、知识索引、SSE回答引用、空库拒答、人工接管恢复与前端资源，结束清理自有进程。
4. 独立可信AI主机读取PR差异，审查最新源提交，保存review.json／review.md，并向PR写总结评论；high/critical问题在评论后阻断。

任一步非零退出不进入下阶段。前三步离线运行且不调用付费模型；第四步使用管理员显式配置的模型API，可能产生费用。缺配置、模型失败或评论失败不会伪装通过。

## PR提交校验

GITEE_SOURCE_COMMIT是PR源提交，GITEE_COMMIT是目标提交。前三阶段均测试源SHA，目标SHA存入事件与审查记录。当前验证源提交及其整体PR差异，不等于测试合并后代码。

测试主机执行管理员固定安装的pr_checkout.py：只允许源SHA可从本仓库origin/codex/feat/*分支到达的内部PR；不能确认来源的fork代码拒绝执行。AI评论前再查PR源／目标SHA，变更或关闭则旧任务失败，不给新提交发布旧结论。

目标分支单独更新的重跑与“必须通过最新检查才能合并”需要平台保护分支设置；代码不能替代平台配置。

## 首次启用：管理员准备

1. 提交并推送配置到每个要检查的PR源分支，在Gitee导入PR和Push两个YAML。Gitee按源分支的配置触发；只有目标分支有文件不能保证其他源分支继承。首次创建和更新PR分别验证。
2. 为前三阶段创建单台专用测试Linux主机组，为AI另建assistant-ci-review主机组，替换实际hostGroupID；不要绑定生产主机。测试账号不得读取AI密钥，不将这些密钥置于全局流水线变量。
3. 主机准备Git、Python3.12及venv/pip、Node.js、flock；提供隔离测试Milvus于127.0.0.1:19530。已有测试会创建／删除专用集合，不能指向生产服务。
4. 在 `/srv/assistant-ci` 克隆此仓库作为只读源码缓存，配置agent执行用户的仓库读取凭据和目录写权限；不将凭据写入YAML。流水线变量CI_WORKSPACE与实际路径一致。
5. 管理员在测试主机将经审查的 [pr_checkout.py](../ci/pr_checkout.py) 固定安装到/opt/assistant-ci-tools/，在AI主机固定安装 [ai_review.py](../ci/ai_review.py)。文件不可由PR测试账号修改，不从PR工作树导入或运行审查脚本。
6. 仅在AI主机注入CI_AI_REVIEW_BASE_URL、CI_AI_REVIEW_MODEL、CI_AI_REVIEW_API_KEY、CI_GITEE_REVIEW_TOKEN。模型地址为显式HTTPS兼容接口；评论token按平台能力使用最小所需权限。没有实际配置密钥时本次只用fake验证，不调用模型／不发表真实评论。
7. 手动执行并实测创建PR、更新源commit、制造测试失败、制造高风险审查结果和更新期间旧任务失效；核对评论绑定的完整SHA，四阶段全绿后设置为PR合并必需检查。本次没有代你配置控制台。

## 隔离与产物

每次代码位于源码缓存 `.quality/ci-checkouts/<流水线名-构建号>`，各自venv与产物独立。前三阶段必须落在同一测试主机并使用同一目录。AI主机不共享该目录，通过Gitee API独立取得元数据和patch；评论凭据不进入测试主机。

测试阶段用flock串行访问当前共享Milvus测试集合；其他流水线如果也访问同一Milvus，应使用相同锁或提供完全隔离服务。构建／离线启动不访问Milvus。

每次证据在该checkout的 `.quality/ci/<构建ID>/`，包含state.json、JUnit、日志和ZIP。平台产物上传／保留策略需在控制台按实际插件配置；YAML目前没有声称自动上传制品。管理员定期在保留证据后移除已结束worktree，避免磁盘积累，不清理仍在运行的构建。

依赖按当前pyproject声明安装，尚未提供全量lock，不能宣称可复现全新环境。构建ZIP不包含Python依赖或大模型，启动是离线冒烟，不是生产app:app配置验收或浏览器视觉测试。

## AI评论与失败口径

review.json记录源／目标SHA、模型、问题列表、状态与评论ID，review.md是可读总结。有效问题必须定位到变更文件的patch行；未知位置、缺patch／二进制文件、超过99文件或100KB预算、疑似密钥、截断响应与无效JSON都失败关闭，不静默截断后声称完成。

模型报告high/critical时仍写评论供人工处理，但AI阶段失败。模型无发现不代表代码正确或安全。评论写入不自动重试；响应丢失时先在PR核对，避免重复评论。审查产物保留在AI主机/srv/assistant-ai-reviews/，平台归档需另配。

AI阶段是辅助意见，不会自动修改或合并代码。公共／不可信fork需要另建无秘密隔离执行方案，不复用当前专用主机权限。

## 本地复核

在干净的已提交工作区、同一提交上可依次执行（暂存但未提交也不算干净）：

```powershell
$revision = git rev-parse HEAD
.venv/Scripts/python.exe scripts/ci_stage.py tests --run-id local-check --commit $revision
.venv/Scripts/python.exe scripts/ci_stage.py build --run-id local-check --commit $revision
.venv/Scripts/python.exe scripts/ci_stage.py service --run-id local-check --commit $revision
```

修改后重新从tests开始，使用新的run-id；失败时查看对应阶段日志，不删除测试或把skip当通过。CI适配脚本不会自动commit/push，也不改变本地提交门禁。

## 官方依据

- [阶段顺序和失败处理](https://help.gitee.com/gitee-go/pipeline/scheduling)：阶段串行，上游失败不触发下游。
- [Shell主机组插件](https://help.gitee.com/gitee-go/plugin/shell)：shell@agent与hostGroupID配置。
- [系统参数](https://help.gitee.com/gitee-go/pipeline/parameter)：流水线名、构建号与push commit。
- [触发配置](https://help.gitee.com/gitee-go/pipeline/trigger)：push与PR需分别设置。

以上已在本轮查阅；实际账号主机组、agent和流水线权限仍待管理员启用验证。
