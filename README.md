# 学习问题分型评测

[独立部署与迁移（DEPLOY.md）](DEPLOY.md) · [第三方系统集成规范（INTEGRATION.md）](INTEGRATION.md) · [产品流程](PRODUCT.md) · [分型方法](分型方法与特征.md) · [工程维护](工程维护.md) · [页面规范](DESIGN.md)

家长提交问卷、报告和作品，完成后仅展示本次匹配角色（支持同手机号多孩切换，不在家长端显示单孩历史流水）。教师通过外部用户名录登录后台，查看真实分型、角色、答卷、材料、六步判断、家长在线时长与结果访问统计、分型沟通话术与逐生专属话术，并可在话术清单页交叉检索全库话术及段落级“有用 / 没用”计票。

家长和教师在同一浏览器分别保持登录，刷新或重开页面会自动恢复。家长每次成功访问后保留登录 7 天，满 7 天未使用需重新登录。教师没有定时退出，每次查阅仍核验权限。见[登录与退出清单](PRODUCT.md#登录与退出)。

## 快速入口与仓库结构

- **独立部署 / 换服务器 / 接自有用户名录 / 单独配置 API Key / 复用模块与 Skill**：先读 **[部署与迁移指南（DEPLOY.md）](DEPLOY.md)**。
- **第三方（其他业务部门）全能力集成（统一登录 SSO、RBAC 权限、双向数据同步与 Webhook、Iframe 嵌入与 `postMessage`、无状态 `/engine/v1/*` AI/分型引擎接口及 1 分钟升级 SOP）**：直接读 **[第三方系统集成规范（INTEGRATION.md）](INTEGRATION.md)**。
- **代码仓库**：[luxinamo/tri-learning-profile](https://github.com/luxinamo/tri-learning-profile) 的 `main` 分支（仓库不含任何 API Key、凭据文件或业务数据库）。
- **核心目录**：
  - 分型策略与校验：`rules.py`、`patterns.py`、`profile_review.py`、`evidence.py`、`strategy.py`、`roles.py`、`static/form.json`
  - 自包含话术知识库与解读引擎：`speech_library/`、`speech_gen.py`、`speech_guard.py`、`tools/build_speech_library.py`
  - 离线材料提取与作品视觉解析：`extract.py`、`advice.py`
  - Web 服务、前端与第三方集成桥接：`app.py`、`auth_bridge.py`、`integration_api.py`、`engine_api.py`、`tools/verify_integration.py`、`static/`
  - 内置工程 Skill 与测试：`.agents/skills/learning-profile-replay/`、`tests/`

## 按问题找文档

[工程审查逐项处理与验证](工程审查修订.md) 涵盖联系人迁移、登录有效期、材料解析和分型复核。

| 要做什么 | 从这里开始 |
| --- | --- |
| **第三方系统全能力集成（SSO 登录、后台 RBAC、双向数据同步、Webhook、Iframe 嵌入、无状态 DeepSeek/分型引擎 API、1 分钟升级）** | **[第三方系统集成规范（INTEGRATION.md）](INTEGRATION.md)** |
| **部署到其他服务器、配置自己的 API Key、接入其他用户名录、集成到其他前端、迁移知识库/策略/Skill** | **[独立部署与迁移指南（DEPLOY.md）](DEPLOY.md)** |
| 了解家长和教师能看什么、手机号从哪来 | [产品与使用流程](PRODUCT.md) |
| 查某一道题或勾选项的作用 | [21 项他评与 48 个题内选项](问卷选项与分型.md) |
| 查六个方向如何找证据、两种方向如何排序 | [分型方法与特征](分型方法与特征.md) |
| 修改报告识别、作品读图、规则、教学建议或话术库与投票接口，运行测试和发布 | [工程维护](工程维护.md) |
| 调整问卷、记录列表、材料预览、分型/逐生话术与话术清单的排版 | [页面规范](DESIGN.md) |
| 查自包含话术库（55 标签、309 条、548 规范段落）、六分型三段式话术与审定明细 | [tags.json](speech_library/tags.json) · [entries.json](speech_library/entries.json) · [type_scripts.json](speech_library/type_scripts.json) · [审定明细](tools/speech_audit.json) |
| 查 P001 至 P170 的来源、附件清理和历史对照 | [历史批次与复验](历史批次与复验.md) |

## 先分清三件事

- **谁决定分型**　新提交由本地程序按六个方向逐一查证，再选主次。报告在本地提取并由家长核对。DeepSeek 逐页观察作品、在确定分型后另行生成简短教学建议，并在教师首次打开某条四档记录时按家长量表实时筛选高确信专属话术（只索引挂载内置原文段落，不改写正文、不参与分型）。改分型条件先看 [profile_review.py](profile_review.py) 和 [evidence.py](evidence.py)；改话术生成与索引先看 [speech_gen.py](speech_gen.py) 和 [speech_library/](speech_library/type_scripts.json)。
- **话术库自包含与隔离边界**　全部标签、原话术条目、六分型三段式话术及校验脚本均自包含在本仓库 `speech_library/` 与 `tools/build_speech_library.py` 中，无外部文件引用，且位于 `static/` 目录之外；公开路径一律返回 404，家长端与教师“家长视图”均不下发任何话术或计票字段。
- **如何确认上线**　健康页的 `release` 是正在运行的代码提交号前 16 位。只改文档也会推进 `main`，因此核对线上版本要看发布回执中的代码提交号。
- **历史记录何时改变**　教师打开旧记录时读出当次结果。更新应用不会重评旧答卷、重新读取所有原件或给模拟记录生成手机号；教师首次打开四档记录时仅在 `scripts` 表补写入加密的本生专属话术缓存（历史 0–10 量表不生成），不改写原答卷、附件或分型结果。
