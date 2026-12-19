# 学习问题分型评测

[家长评测](https://tri.havingstar.com/learning-profile/) · [教师查记录](https://tri.havingstar.com/learning-profile/teacher/) · [分型说明](https://tri.havingstar.com/learning-profile/teacher/#guide) · [话术清单](https://tri.havingstar.com/learning-profile/teacher/#speeches) · [查看线上版本](https://tri.havingstar.com/learning-profile/health)

家长提交问卷、报告和作品，完成后仅展示本次匹配角色，不再在家长端显示历史记录列表。在册老师直接用姓名或登记邮箱登录教师后台，查看真实分型、角色、答卷、材料、六步判断、分型沟通话术与逐生专属话术，并可在话术清单页交叉检索全库话术及段落级“有用 / 没用”计票。评测记录独立保存，不回写铁三角学生档案、Dashboard 或家长群。

家长和教师在同一浏览器分别保持登录，刷新或重开页面会自动恢复。家长每次成功访问后保留登录 7 天，满 7 天未使用需重新登录。教师没有定时退出，每次查阅仍核验权限。见[登录与退出清单](PRODUCT.md#登录与退出)。

## 本机在哪里

| 要找什么 | 位置 |
| --- | --- |
| 应用代码、文档、测试 | `/Users/lux/Nutstore Files/ali-publish/apps/tri-learning-profile/` |
| 发布配置、核验材料、历次回执 | `/Users/lux/Nutstore Files/ali-publish/apps/tri-learning-profile-ops/` |
| 各站发布入口 | `/Users/lux/Nutstore Files/ali-publish/网站发布与维护.md` |
| 代码仓库 | [luxinamo/tri-learning-profile](https://github.com/luxinamo/tri-learning-profile) 的 `main` 分支 |

## 按问题找文档

[工程审查逐项处理与验证](工程审查修订.md) 涵盖联系人迁移、登录有效期、材料解析和分型复核。

| 要做什么 | 从这里开始 |
| --- | --- |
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
