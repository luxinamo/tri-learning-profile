# 铁三角学习图谱

家长入口 `/learning-profile/`，教师入口 `/learning-profile/teacher/`。这是独立的教学问卷，数据留在本应用，不改学生正式档案、诊断、Dashboard 或家长群。

## 一次评测

家长使用原手机号、孩子昵称登录。同浏览器通过 HttpOnly 凭据复看，换机前由原设备生成 10 分钟有效的一次性链接。仅知道手机号和昵称的新浏览器不能读取其他设备的原件和记录。设备丢失或清除记录后联系老师。退出并移除设备会清除该浏览器的家庭绑定。提交会保存当次答卷、选项、材料、规则版本及结果，重试按请求号去重。家长可删除自己的记录及附件。

教师使用姓名或邮箱并沿用公共教师服务已登记的浏览器。独立核验器须检查在职、启用、正式教师角色、浏览器归属和授权代数。每次检索、打开记录、读取案例、下载均复核身份并记审计。仅支持完整手机号检索。家长记录与教师会话分开。真实去标识案例从私有文件加载，六组各两例，天赋为对照候选，不导入家长记录。

## 分析逻辑

- `static/form.json` 保存 25 个评分题、题内多选和分类题。`rules.py` 使用同一孩子的组合表现和项间差，未知不填零，成绩按百分制或得分与满分换算。家长填写的是近三个月的表现和最近一学期的成绩。
- `extract.py` 在无密钥环境的短时子进程处理图片、PDF、DOC/DOCX、ZIP。识别结果须由家长核对才用于判断。仅取韦氏主指数、明确排除 ADHD、明确谱系结论和书写障碍。肯定 ADHD、注意力障碍、疑似或待查、总智商不用于分组。不同报告冲突时不拼接。
- 已确认的同版指数相差至少 20 分提示 2E。四版四项或五版五项完整、全部低于 100 且算术平均低于 90 时提示边缘智力。手填有名称的最高最低主指数仅可比较差值。已有指数不拿他评覆盖。无指数时区分逻辑强语义弱、理解好卷面低、理解和执行有差距，以及跨功能普遍困难。成绩与推理兴趣均可提供强项线索。
- 注意维持先作候选，至少一个情境达到 3 分且无明确排除。出现其他方向时撤下 ADHD。结合话题转换、协商、坚持原样及重复投入辨认谱系观察方向。作品另行授权后，只分析首张有效图的结构与细节，家长补充独立程度和实际用时。两项均达 8 分且独立投入至少 30 分钟时，项目优先安排谱系相关教学观察，撤下 ADHD 方向。作品本身不提供诊断或真实用时。
- 谱系优先，其次考虑能力差异。读写证据明确时可单列，已有方向时占第二位。两科均在 90 分档、困难少且对话与协商有支持证据可进入天赋方向。至多两项，信息不足保留观察。以上阈值是本项目教学规则，尚未在新版问卷上验证准确率。
- `advice.py` 载有 DeepSeek 分析要求。问卷建议和作品图片分别授权，建议只发结构化去身份信息。模型选择比较项目、问答与教学建议，方向越界、输出校验失败或超时则保留规则结果与问答。报告原件不进入模型。模型仅从候选题号中选择，不生成或改写问答正文。

## 家长问答

[全部问题](https://tri.havingstar.com/learning-profile/#qna) · [交叉问题](https://tri.havingstar.com/learning-profile/#qna-cross)

[家长问答](QNA.md) 和 `static/qna.json` 由同一份选段清单生成。问题和教学方向由编辑按情境归类，每段回答连续摘自铁三角机器人 `analysis/话术库/话术库.html` 的整理稿。Q 系列只取绿标。交叉问题至少包含一段原库有次标签的材料，两个教学方向由编辑根据实际内容配对。目录中的分类不代表原访谈对象的诊断。发布文件不包含学生身份、访谈记录或完整话术库。

在维护机上修改 `tools/build_qna.py` 的选段后运行以下命令。只核验时运行第二条即可。历史结果按问答下标取内容，保留原有顺序和方向，新题只在末尾追加。选段所在的 HTML 仅在本机读取，不加入发布包。

```sh
python3 tools/build_qna.py "../../../铁三角机器人/analysis/话术库/话术库.html"
python3 tools/build_qna.py "../../../铁三角机器人/analysis/话术库/话术库.html" --check
```

## 上线和维护

使用 Python 3.12 独立环境安装 `requirements.txt`。系统提供 tesseract 的 chi_sim、eng 以及 antiword。启动命令为 `uvicorn app:app --host 127.0.0.1 --port 8165 --workers 1 --no-proxy-headers --no-access-log`，完整保留路径前缀。反向代理覆盖 X-Profile-IP，限制请求体 34 MiB，超时 150 秒。健康检查用 GET `/learning-profile/health`。

|配置|内容|
|---|---|
|PROFILE_ORIGIN|https://tri.havingstar.com|
|PROFILE_VERSION|发布的 Git SHA|
|PROFILE_DATA|/var/lib/tri-learning-profile，服务专用 0700|
|PROFILE_EXAMPLES|独立的只读去标识案例 JSON，禁止启用静态目录映射|
|PROFILE_TEACHER_VERIFY_URL|本机回环核验器 http://127.0.0.1:8166/verify|
|DEEPSEEK_BASE_URL / DEEPSEEK_MODEL|https://api.deepseek.com 和 deepseek-flash|

系统凭据目录分别注入 profile-key（Fernet）、teacher-verify-token、deepseek-api-key。也可通过 PROFILE_KEY_FILE、PROFILE_TEACHER_VERIFY_TOKEN_FILE、DEEPSEEK_API_KEY_FILE 指向凭据文件。首次生成后稳定保管，禁止提交。升级或回退前通过 SQLite 在线备份接口保存一致副本，独立保管密钥，禁止用空库覆盖。未提交附件 24 小时后定期清理，审计保留 180 天。

测试环境单独安装 pytest 后运行 `python -m pytest -q`。测试只用合成数据和隔离数据库。切换版本后验收两个入口、静态资源和健康版本，未授权请求不得读到家庭资料或教学案例。
