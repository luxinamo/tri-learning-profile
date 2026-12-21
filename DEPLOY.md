# 独立部署、名录接入与核心模块迁移指南

本文档面向希望将本仓库部署到其他服务器、接入其他用户名录/鉴权体系、将部分模块集成到其他前端，或单独迁移复用本项目的**话术知识库、分型策略、AI 解读引擎与工程 Skill** 的开发者。

> **若你们是其他业务部门并需要一站式标准集成**（自有登录/短信/企微 SSO、后台角色与管理员权限、双向用户数据同步与 Webhook、同域 Iframe 模块嵌入、以及跨语言调用无状态 `/engine/v1/*` 分型与 DeepSeek 引擎接口），请直接参阅 **[第三方系统集成规范（INTEGRATION.md）](INTEGRATION.md)** 及升级自检脚本 `tools/verify_integration.py`。

本仓库 100% 不包含任何生产 API Key、业务数据库或外部私有路径依赖；全部核心规则、话术知识库与复核 Skill 均自包含在仓库内。

---

## 模块总览：哪些资产可以直接迁移复用

| 能力模块 | 核心文件 / 目录 | 是否依赖大模型 | 典型复用方式 |
| --- | --- | --- | --- |
| **问卷定义与数据校验** | `static/form.json`、`rules.py` | 否 | 独立表单渲染、后端严格校验 `rules.validate()` |
| **六步本地分型引擎** | `rules.py`、`patterns.py`、`profile_review.py`、`evidence.py`、`strategy.py`、`roles.py` | 否（纯本地确定性规则） | 直接 `import` 嵌入其他后端，零 API 费用产出分型、证据与家长角色卡 |
| **自包含话术知识库** | `speech_library/tags.json`、`entries.json`、`type_scripts.json`、`tools/build_speech_library.py` | 否 | 55 个正交标签、309 条原话术、548 个唯一规范段落及六分型三段式话术；附门禁校验脚本 |
| **逐生专属话术 AI 解读** | `speech_gen.py`、`speech_guard.py` | 是（支持自定义模型回调） | 按四档量表自动映射标签、静态前缀聚合打包、无损校验并 100% 挂载原文段落 |
| **离线材料提取与作品读图** | `extract.py`、`advice.py` | 报告提取离线；作品读图需视觉模型 | PDF/Word/图片/ZIP 隔离提取韦氏主指数与医院诊断结论；作品结构/细节视觉解析 |
| **完整 Web 前后端** | `app.py`、`static/`（含 `motion.js` 7 组 Three.js 动效） | 可选（无 Key 时离线部分全可用） | 独立部署，或经同域反代 / BFF 把部分接口或动效接入其他前端 |
| **第三方集成与无状态引擎接口** | `auth_bridge.py`、`integration_api.py`、`engine_api.py`、`tools/verify_integration.py`、`INTEGRATION.md` | 按接口可选 | 纯环境变量切换外部 HS256 SSO、RBAC、双向数据同步 + HMAC Webhook、Iframe 嵌入与 `/engine/v1/*` 无状态引擎；默认 Fail-Closed |
| **策略规范与工程 Skill** | `问卷选项与分型.md`、`分型方法与特征.md`、`chat_humanizer.py`、`.agents/skills/learning-profile-replay/`、`.agents/skills/chat-humanizer/` | 否（`chat_humanizer.py` 随线上运行） | 迁移给其他团队或 AI Coding Agent，用于规则迭代、去 AI 味沟通写作、提示词审定与无回归复核 |

---

## 一、在新服务器上独立部署完整服务

### 1.1 运行环境与系统依赖

- **Python**：推荐 **Python 3.12**（`requirements.txt` 已锁定经过验证的依赖版本）。
- **系统工具**（用于 `extract.py` 离线解析扫描件报告与旧版 `.doc` 文件）：
  - `tesseract` + 中文简体语言包 `chi_sim` + 英文语言包 `eng`
  - `antiword`（解析旧版 `.doc`）

```sh
# Ubuntu / Debian
sudo apt-get update
sudo apt-get install -y python3.12 python3.12-venv tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng antiword

# macOS（本地调试）
brew install python@3.12 tesseract tesseract-lang antiword
```

安装 Python 依赖：

```sh
git clone https://github.com/luxinamo/tri-learning-profile.git
cd tri-learning-profile
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### 1.2 环境变量与凭据文件

应用通过 `advice.credential(env_name, fallback_filename)` 读取敏感凭据：**优先读取环境变量指向的文件路径**，未设置环境变量时再回退读取 `${CREDENTIALS_DIRECTORY:-/run/credentials/tri-learning-profile.service}/<fallback_filename>`。所有密钥文件建议权限为 `0600`，且禁止放入仓库或公开目录。

| 环境变量 | 必填 | 默认值 / 回退凭据名 | 说明 |
| --- | --- | --- | --- |
| `PROFILE_DATA` | 是 | `/var/lib/tri-learning-profile` | 数据目录，保存加密数据库 `vault.sqlite`（目录权限 `0700`） |
| `PROFILE_KEY_FILE` | 是 | `profile-key` | Fernet 对称加密密钥文件，用于加密数据库中的答卷、手机号、报告、缓存与会话 |
| `PROFILE_ORIGIN` | 是 | `https://tri.havingstar.com` | 站点的标准外部 Origin，如 `https://profile.example.com`（**不含尾斜线**）；本地调试可用 `http://127.0.0.1:8165`，程序按是否以 `https:` 开头自动决定 Cookie 的 `Secure` 属性 |
| `PROFILE_VERSION` | 否 | `local` | `/learning-profile/health` 返回的版本标识（取前 16 位） |
| `DEEPSEEK_API_KEY_FILE` | 按需 | `deepseek-api-key` | 大模型 API Key 纯文本文件路径（见 1.3 节） |
| `DEEPSEEK_BASE_URL` | 否 | `https://api.deepseek.com` | OpenAI Chat Completions 兼容接口基地址（不含 `/v1/chat/completions`） |
| `DEEPSEEK_MODEL` | 否 | `deepseek-flash` | 模型名，需支持 `response_format: {"type": "json_object"}`；作品读图需支持多模态 `image_url` |
| `PROFILE_TEACHER_LOGIN_URL` | 教师端必填 | — | 外部教师登录与设备登记接口（见第二章） |
| `PROFILE_TEACHER_LOGIN_TOKEN_FILE` | 教师端必填 | `teacher-login` | 调用登录接口时的 Bearer 凭据文件 |
| `PROFILE_TEACHER_VERIFY_URL` | 教师端必填 | — | 外部教师实时权限复核接口（见第二章） |
| `PROFILE_TEACHER_VERIFY_TOKEN_FILE` | 教师端必填 | `teacher-verify-token` | 调用复核接口时的 Bearer 凭据文件 |
| `PROFILE_ADMIN_PASSWORD_HASH_FILE` | 可选 | `admin-password-hash` | 覆盖本地话术管理员 `admindandan` 的 `pbkdf2_sha256` 密码哈希文件（亦可用 `PROFILE_ADMIN_PASSWORD_HASH` 环境变量覆盖） |
| `PROFILE_ADMIN_LOGINS` | 可选 | — | 额外授予在线话术编辑权限的教师登录名（逗号分隔；默认已含 `lux` 与 `admindandan`） |

**生成数据库主加密密钥（务必安全备份，丢失后历史加密库无法恢复）：**

```sh
sudo install -d -m 0700 /etc/learning-profile /var/lib/learning-profile
.venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())" \
  | sudo tee /etc/learning-profile/profile-key >/dev/null
sudo chmod 0600 /etc/learning-profile/profile-key
```

### 1.3 单独配置 DeepSeek 或其他兼容大模型 API Key

1. 将开发者自己的 API Key 写入独立受保护文件（纯文本单行，不含 `Bearer ` 前缀）：

```sh
printf '%s\n' '<YOUR_DEEPSEEK_API_KEY>' | sudo tee /etc/learning-profile/deepseek-api-key >/dev/null
sudo chmod 0600 /etc/learning-profile/deepseek-api-key
```

2. 通过环境变量指定文件路径；若使用中转网关或其他 OpenAI 兼容服务商，同时配置 `DEEPSEEK_BASE_URL` 和 `DEEPSEEK_MODEL`：

```sh
export DEEPSEEK_API_KEY_FILE=/etc/learning-profile/deepseek-api-key
export DEEPSEEK_BASE_URL=https://api.deepseek.com
export DEEPSEEK_MODEL=deepseek-flash
```

3. **无 API Key 时的降级边界**：
   - 家长 5 步问卷提交、本地报告 OCR/韦氏提取、六步本地分型、家长多孩切换、教师列表/搜索/统计、分型说明（Part 1 话术）与话术清单/投票均 **100% 正常运行**。
   - 仅作品上传跳过 AI 视觉分析（原件仍完整保存给教师查看），教师首次打开「专项解读」（Part 2 逐生话术）时会安全降级返回 `503` 且不写入空缓存。

### 1.4 启动进程、systemd 与 Nginx 反代参考

应用使用 SQLite WAL 模式并内置进程内并发信号量（`pool` / `preview_pool` / `script_pool`），**推荐以单 worker 启动 Uvicorn**：

```sh
PROFILE_DATA=/var/lib/learning-profile \
PROFILE_KEY_FILE=/etc/learning-profile/profile-key \
PROFILE_ORIGIN=https://profile.example.com \
DEEPSEEK_API_KEY_FILE=/etc/learning-profile/deepseek-api-key \
PROFILE_TEACHER_LOGIN_URL=http://127.0.0.1:9000/v1/teacher-login \
PROFILE_TEACHER_LOGIN_TOKEN_FILE=/etc/learning-profile/teacher-login \
PROFILE_TEACHER_VERIFY_URL=http://127.0.0.1:9000/v1/teacher-verify \
PROFILE_TEACHER_VERIFY_TOKEN_FILE=/etc/learning-profile/teacher-verify-token \
.venv/bin/uvicorn app:app --host 127.0.0.1 --port 8165 --no-access-log
```

> 若使用 `systemd`，可直接通过 `LoadCredential=profile-key:/etc/learning-profile/profile-key` 等指令注入 `$CREDENTIALS_DIRECTORY`，无需在环境文件中暴露密钥路径。

**通用 Nginx 反向代理参考配置**（将 `profile.example.com` 替换为实际域名）：

```nginx
location = /learning-profile {
    return 307 https://$host/learning-profile/$is_args$args;
}
location = /learning-profile/teacher {
    return 307 https://$host/learning-profile/teacher/$is_args$args;
}
location ^~ /learning-profile/ {
    # 严格同源校验（仅允许本站 Origin；若多域名共用同一后端，请先核白名单主机后再归一化为 PROFILE_ORIGIN）
    set $lp_expected "https://$host";
    set $lp_check $http_origin;
    if ($http_origin = "") { set $lp_check $lp_expected; }
    if ($lp_check != $lp_expected) { return 403; }

    client_max_body_size 34m;        # 兼容单份 32 MiB 附件上传
    client_body_timeout 60s;
    proxy_connect_timeout 3s;
    proxy_send_timeout 150s;
    proxy_read_timeout 150s;         # 兼容并发大模型解读生成
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header Origin $http_origin;
    proxy_set_header Cookie $http_cookie;
    proxy_set_header X-Profile-IP $remote_addr;  # 若前有 CDN/SLB，请替换为可信真实客户端 IP 变量
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header Connection "";
    proxy_set_header Authorization "";
    proxy_cache off;
    proxy_buffering off;
    proxy_request_buffering off;
    proxy_pass http://127.0.0.1:8165;
}
```

### 1.5 部署后快速自检

```sh
# 1. 校验自包含话术库完整性（55 标签、309 条、548 规范段落、0 泄漏）
.venv/bin/python tools/build_speech_library.py --check

# 2. 运行全量离线自动化测试（需安装 pytest；不连外网、不调真实大模型）
.venv/bin/pip install pytest
.venv/bin/python -m pytest -q --disable-warnings

# 3. 核对前端脚本语法
node --check static/app.js && node --check static/motion.js

# 4. 核对线上健康检查与匿名拒绝
curl -fsS https://profile.example.com/learning-profile/health
# 应返回 HTTP 401：
curl -s -o /dev/null -w "%{http_code}\n" -X POST \
  -H "Origin: https://profile.example.com" -H "X-Profile: 1" \
  -H "Content-Type: application/json" -d '{}' \
  https://profile.example.com/learning-profile/api/history
```

---

## 二、接入其他用户名录与统一身份认证

家长端采用「手机号 + 孩子昵称」自带的轻量家庭认证，无外部依赖；**教师后台**通过外部用户名录服务核验身份与实时权限。开发者有两种接入方式：

### 2.1 方式一（推荐，零改动应用代码）：实现兼容的目录适配接口

只需在自己的用户中心 / 网关中暴露两个内部 HTTP `POST` 接口，配置到 `PROFILE_TEACHER_LOGIN_URL`（主动登录时调用，可记录/登记浏览器）与 `PROFILE_TEACHER_VERIFY_URL`（每次后台请求时实时复核权限，不登记新设备）。

- **请求格式**（由 `app.py` 的 `verify_teacher()` 发出）：
  - Method：`POST`
  - Header：`Authorization: Bearer <对应 TOKEN_FILE 内容>`，`Content-Type: application/json`
  - Body：`{"login": "<教师输入的姓名/工号/邮箱>", "browser": "<43位URL安全随机Cookie值 pie_web_browser>"}`
    - 说明：浏览器首次打开 `/learning-profile/teacher/` 时会下发 `pie_web_browser` Cookie；若老页面提交时尚无 Cookie，应用返回 `428` 并下发 Cookie，前端自动重试一次。

- **成功响应（`HTTP 200`）必须满足的 JSON 结构**：

```json
{
  "schema_version": 1,
  "teacher": {
    "stuhub_teacher_id": 10042,
    "name": "张老师",
    "active": true,
    "blocked": false,
    "is_employed": true,
    "epoch": 1
  },
  "principal": {
    "source": "stuhub",
    "subject": "stuhub:10042",
    "name": "张老师",
    "eligible": true,
    "browser_verified": true,
    "epoch": 1
  }
}
```

校验要点（见 `app.py` 的 `teacher_subject()` 与 `verify_teacher()`）：
- `stuhub_teacher_id` 须为**正整数**，且 `principal.subject == f"stuhub:{stuhub_teacher_id}"`、`principal.source == "stuhub"`。若贵方用户 ID 为 UUID/字符串，可在适配层维护一张稳定整型映射表，或改走 2.2 节方式二。
- `epoch` 为非负整数权限版本号；当管理员停权、改角色或强制下线时递增 `epoch`，应用在下次复核时自动拒绝旧会话并要求重新登录。
- `name` 用于教师后台右上角展示；用户改名后只要固定 ID 不变，既有话术投票与操作审计均无缝延续。

- **标准错误码映射**：

| HTTP 状态 | 响应 JSON `{"error": "..."}` | 前端效果 |
| --- | --- | --- |
| `403` | `browser_unregistered` | 提示当前浏览器未通过验证 |
| `403` | `browser_limit` | 提示浏览器数量已达上限 |
| `403` | `teacher_login_inactive` | 提示账号暂未开通评测权限 |
| `403` | `teacher_forbidden` | 提示核对姓名或邮箱 |
| `409` | `teacher_login_ambiguous` | 提示有同名老师，请改用邮箱登录 |
| `409` | `teacher_email_ambiguous` | 提示邮箱对应多个账号 |
| `429` | 任意 | 提示登录尝试次数较多 |
| `503` / 超时 | 任意 | 提示教师登录服务暂时不可用，保留现场可重试 |

### 2.2 方式二（直连 SSO / OIDC / JWT / 企业微信 / 钉钉）

如果希望彻底替换为自有身份体系（例如直接解析上游网关注入的 JWT / OAuth Session，不再需要浏览器设备绑定），全仓库仅需修改 `app.py` 中 **3 个集中函数**，其余业务路由、数据库、分型引擎与话术模块均无需改动：

1. **`verify_teacher(req, login, *, register=False)`**（`app.py` 第 416 行起）：改为调用自有用户目录或验签函数，返回 `(stable_teacher_id: str, info_dict)`。
2. **`teacher_subject(login, teacher)`**（`app.py` 第 378 行起）：放开对整型 `stuhub_teacher_id` 的校验，直接返回稳定的字符串用户标识；同时可删除其中面向原环境的 `pie_local` 特判分支。
3. **`who(req, role="parent", *, restoring=False)`**（`app.py` 第 505 行起）：按需将每次请求的实时权限复核改为查自有缓存/JWT 验签。

> **保持 ID 稳定**：`speech_votes.teacher_id` 与 `events.who` 均基于 `stable_teacher_id` 摘要存储，只要同一教师的主键稳定，改名、换邮箱均不影响历史投票与审计。

---

## 三、迁移核心模块或接入其他前端

### 3.1 直接作为 Python 库复用（无需运行本仓库 Web 服务）

所有业务核心均与 FastAPI 解耦，可直接复制相关 `.py` 文件与 `speech_library/`、`static/form.json` 嵌入其他 Python 3.12 服务：

```python
from rules import FORM, CURRENT, validate, classify
from roles import cards, guide
from speech_gen import (
    type_script_view,
    catalog_view,
    match_tags,
    evaluate_student_script,
    hydrate_script,
)

# 1. 校验家长四档答卷（four-v2）并执行纯本地六步分型（零外部模型调用）
validate(answers)
result = classify(answers, reports=verified_reports, works=parsed_works)
# result["types"]          -> 保留的真实分型列表（按优先级排序，如 ["谱系", "读写障碍"]）
# result["steps"]["checks"] -> 六步逐项核查依据（matched / kept / reason）
# result["facts"]          -> 较明显的行为表现清单

# 2. 生成面向家长展示的脱敏角色卡片（不含真实分型与判定依据）
parent_cards = cards(result["types"])

# 3. 获取教师端 Part 1 分型三段式沟通话术 & 全库交叉索引
part1_scripts = type_script_view(result["types"])
full_catalog = catalog_view()

# 4. 规则映射到正交标签 & 调用大模型生成 Part 2 逐生专属话术
record = {"answers": answers, "result": result, "verifiedReports": verified_reports, "works": parsed_works}
matched = match_tags(record)  # 返回脱敏后的命中标签与候选条目，可用于自定义编排

# 方式 A：使用内置 DeepSeek 客户端（读取 DEEPSEEK_API_KEY_FILE / DEEPSEEK_BASE_URL / DEEPSEEK_MODEL）
script = evaluate_student_script(record)

# 方式 B：传入自定义模型适配器，无缝迁移到任意大模型（需返回 dict）
# def my_llm(system_prompt: str, user_payload: dict) -> dict: ...
# script = evaluate_student_script(record, call_model=my_llm, max_workers=4)

# 挂载最新规范原文（100% 原文直挂，不改写话术正文）
hydrated = hydrate_script(script)
```

- **自定义增删话术库**：直接编辑 `speech_library/tags.json`、`entries.json`、`type_scripts.json`，修改后运行 `python3.12 tools/build_speech_library.py --check` 校验版本一致性、规范段落唯一性及零禁词/红线泄漏；`speech_gen.SCRIPT_VERSION` 会自动纳入话术库与规则版本哈希，无需手工清缓存。
- **独立复用离线材料提取与作品视觉解析**：
  - 报告/作品解析：`extract.py`（建议沿用 `app.py` 的子进程隔离调用方式，限制内存与超时，不向子进程暴露任何凭据）。
  - 作品视觉分析：`advice.artwork(base64_jpeg)` + `advice.parse_artwork(raw_resp)`，仅传输无身份信息的单页画面。

### 3.2 其他前端通过 HTTP API 接入部分模块

#### 核心接口速查

| 分组 | 接口 | 身份 | 用途 |
| --- | --- | --- | --- |
| 静态定义 | `GET /learning-profile/assets/form.json` | 公开 | 获取完整问卷题目、四档文案、年级与选项表 |
| 会话恢复 | `GET /learning-profile/api/session?role=parent\|teacher` | 公开 | 恢复已登录态并返回 `X-Profile-Context` 校验头 |
| 家长端 | `POST /learning-profile/api/enter` | 家长 | 手机号 + 孩子昵称登录（同号多孩验证） |
| 家长端 | `POST /learning-profile/api/file` / `discard` / `submit` | 家长 | 上传/删除附件与提交评测（支持可选 `nickname`、`activeSeconds`） |
| 家长端 | `POST /learning-profile/api/history` / `read` / `activity` / `remove` | 家长 | 读取家庭多孩角色卡、本人答卷与静默上报在线时长/结果访问 |
| 教师端 | `POST /learning-profile/api/teacher` | 教师 | 教师登录 |
| 教师端 | `POST /learning-profile/api/history` | 教师 | `{"teacher":true,"recent":true,"grouped":true}` 或 `{"teacher":true,"query":"<手机号或昵称>","grouped":true}` |
| 教师端 | `POST /learning-profile/api/read` | 教师 | 读取完整分型依据、历次记录 `recordHistory`、家长使用统计 `engagement`、附件原件/缩略图或 `familyPreview` |
| 教师端 | `POST /learning-profile/api/script` | 教师 | 按需生成/读取缓存的逐生专属话术（Part 2） |
| 教师端 | `POST /learning-profile/api/guide` / `speeches` / `speech-vote` | 教师 | 六分型说明（含 Part 1 话术）、全库话术清单交叉索引、段落级有用/没用计票 |

#### 接入其他前端时的关键安全与架构约束

1. **内置防 CSRF 与安全头（见 `app.py` `guard()` 中间件）**：
   - 所有 `POST /learning-profile/api/*` 必须携带请求头 `Origin: <PROFILE_ORIGIN>` 与 `X-Profile: 1`；JSON 接口须带 `Content-Type: application/json` 与 `Content-Length`。
   - 登录后所有后续请求须回传响应头给出的 `X-Profile-Context`（防同浏览器多标签页串号）；家长端须带 `X-Profile-View: roles-v1`。
   - 默认响应头包含 `X-Frame-Options: DENY` 与 `Content-Security-Policy: ... frame-ancestors 'none'`，Cookie 为 `HttpOnly; SameSite=Strict`。
2. **三种推荐的前端集成形态**：
   - **同域反向代理挂载（最推荐）**：将本服务挂在现有主站域名的 `/learning-profile/` 路径下，直接满足同源与 `SameSite=Strict`，零改代码。
   - **BFF 服务端集成**：由其他前端自己的后端直接 `import` 本仓库 Python 模块（3.1 节），或通过内网请求本服务，前端完全按自有鉴权与 API 协议通信。
   - **跨域 SPA / `iframe` 嵌入**：若必须跨域直连或嵌入 `iframe`，需自行在 `app.py` 的 `guard()` 中间件显式配置可信 `Origin` 白名单、CORS 预检响应、Cookie `SameSite=None` 及精确的 `frame-ancestors <parent-origin>`（**禁止配置 `*` 通配符**）。
3. **信息隔离边界（迁移改造时务必保持）**：
   - **家长端与家长视图**严禁暴露 2E 具体双项维度明细（`twicePair`）、六步判断依据、话术库正文、投票统计及在线时长统计，仅展示六类学习特征分型说明（注意力障碍、规则依赖、2E、迁移性障碍、语言性学习障碍、早慧）与本人答卷。
   - **话术库文件 `speech_library/*.json`** 不得放进公开静态目录。
4. **独立复用 Three.js 分型动效**：
   - 将 `static/three.module.js`、`static/motion.js` 及 `static/*.webp` 静态兜底图拷贝到目标前端，在容器中调用 `const stop = window.startProfileMotion(el, sceneName)`（`sceneName` 可选 `""`/`pulse`/`lattice`/`prism`/`bridge`/`glyph`/`horizon`），组件卸载时调用 `stop()` 释放 WebGL 上下文即可；支持 `prefers-reduced-motion` 自动降级静态图。

---

## 四、迁移复用工程 Skill、分型策略与复核体系

除运行代码外，本仓库本身包含一整套可供团队和 AI Coding Agent 直接复用的**策略真源、校验门禁与复核 Skill**：

### 4.1 策略与知识库规范真源

修改任何题项权重、优先级、话术口径或接入新模型前，建议先阅读仓库内三份真源规范：
- [问卷选项与分型.md](问卷选项与分型.md)：21 项四档题与 48 个题内子选项的完整语义、计分与映射规则。
- [分型方法与特征.md](分型方法与特征.md)：六个方向的取证条件、共存规则与硬优先级顺序（例如 2E 与边缘智力互斥、谱系与能力方向优先于读写障碍等）。
- [tools/speech_audit.json](tools/speech_audit.json) 与 [tools/build_speech_library.py](tools/build_speech_library.py)：话术库清洗口径与自动化红线门禁（零单案信息、零课程名、零医疗用药越界）。

### 4.2 迁移内置 Agent Skill（`learning-profile-replay`）

仓库自带标准化 Agent Skill：
- 主指令：[`.agents/skills/learning-profile-replay/SKILL.md`](.agents/skills/learning-profile-replay/SKILL.md)
- 历史对照参考：[`.agents/skills/learning-profile-replay/references/历史盲测.md`](.agents/skills/learning-profile-replay/references/历史盲测.md)
- 沟通去 AI 味 Skill：[`.agents/skills/chat-humanizer/SKILL.md`](.agents/skills/chat-humanizer/SKILL.md)（运行时同步由 [chat_humanizer.py](chat_humanizer.py) 注入）

**该 Skill 的核心作用**：
- 在调整分型规则（`rules.py` / `profile_review.py` / `evidence.py`）、升级大模型版本（如切换新 DeepSeek 或其他模型）或迭代话术提示词（`speech_guard.py` / `advice.py`）时，提供标准化回归审定流程。
- 明确约束：模型仅做画面观察与高确信原文段落筛选，**不得改写分型、不得扩写/篡改原文段落、不得把未填题项或家庭目标倒推为困难**；任何单批格式异常或跳过超阈值均须 fail-closed 且不写脏缓存。

**在其他开发环境中启用方式**：
- 支持标准工作区 `.agents/skills/` 协议的 Agent（如 Antigravity、Codex 等）：直接检出本仓库即可自动识别该 Skill，无需任何额外配置。
- 其他使用自定义 Skill 目录的 Agent 工具（如 `.claude/skills/` 或用户全局目录）：直接复制整个 `.agents/skills/learning-profile-replay/` 目录即可使用。
- 离线验收时直接运行 `pytest` 全部测试（涵盖 `test_flow.py`、`test_four.py`、`test_options.py`、`test_prompt_contract.py`、`test_report_path.py`、`test_speech_guard.py`、`test_speech_library.py`、`test_strategy.py`），全部基于合成样本离线执行，不依赖任何历史私有数据。

---

## 相关文档

- [工程入口（README.md）](README.md)
- [产品与使用流程（PRODUCT.md）](PRODUCT.md)
- [工程维护与内部实现（工程维护.md）](工程维护.md)
- [页面设计与视觉规范（DESIGN.md）](DESIGN.md)
