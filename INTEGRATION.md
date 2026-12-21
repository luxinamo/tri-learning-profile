# 第三方独立部署与全能力集成规范（INTEGRATION.md）

本文档面向集团/公司内**其他业务部门**的独立部署团队：你们在自有服务器上独立部署本服务与独立加密库，在自有同域前端中嵌入本程序页面或信息，并由你们的后台统一负责用户登录、角色权限与双向数据同步，同时通过无状态引擎接口在其他页面直接复用本项目的分型规则、话术知识库与 DeepSeek AI 工程。

**核心设计原则：**
- **零侵入 & 零冲突升级**：你们无需修改本仓库任何一行源码；所有定制均通过环境变量与标准接口完成。上游更新后，只需 `git pull` + 重启 + 运行一次自检命令即可在 1 分钟内完成升级。
- **默认 Fail-Closed**：所有第三方接口（SSO、集成数据 API、引擎 API、Iframe 嵌入、Webhook）在未配置对应环境变量/密钥时默认关闭（返回 `404` 或保持 `X-Frame-Options: DENY`），不会影响原主站运行。

---

## 整体架构图（同域反代 + 独立部署）

```
                   https://your-portal.company.com（你们的同域入口）
                     │
     ┌───────────────┴───────────────────────────────┐
     │ /crm/*、/parent/*（你们自建的前后端）           │ /learning-profile/*（Nginx 反代到本服务）
     ▼                                               ▼
┌──────────────────────────────┐            ┌──────────────────────────────────────┐
│ 你们的业务后台（账号/RBAC/CRM） │            │ 本服务（Uvicorn 127.0.0.1:8165）      │
│                              │            │                                      │
│ 1. 密码/短信/企微登录         │ ──签发短效──▶│ POST /api/sso/exchange (HS256 JWT)  │
│ 2. 配置员工/管理员权限        │   SSO票据   │  → 建立 HttpOnly 会话 + RBAC         │
│ 3. 推送外部档案/标签          │ ──Bearer──▶│ PUT  /integration/v1/students/...    │
│ 4. 拉取评测记录 / 接收事件    │ ◀─拉取/Hook─│ GET  /integration/v1/records + Hook  │
│ 5. 其他页面调用 AI/分型引擎   │ ──Bearer──▶│ POST /engine/v1/{classify,chat,...}  │
└──────────────────────────────┘            └──────────────────────────────────────┘
                                                      │
                                           iframe ?embed=1&ticket=...&view=...
                                             (同域免跨域 Cookie + postMessage)
```

---

## 一、环境变量清单（纯配置切换，零改代码）

- **基础密钥（`PROFILE_KEY_FILE`、`DEEPSEEK_API_KEY_FILE`）**：仅支持从权限 `0600` 的纯文本文件或 `systemd` `LoadCredential=`（`$CREDENTIALS_DIRECTORY/<凭据名>`）读取，不接受明文内联环境变量，以降低进程环境泄漏风险。
- **第三方集成密钥（`PROFILE_SSO_SECRET*`、`PROFILE_INTEGRATION_TOKEN*`、`PROFILE_ENGINE_TOKEN*`、`PROFILE_WEBHOOK_SECRET*`）**：支持三种注入方式（优先级由高到低）：
  1. `*_FILE` 环境变量指向权限 `0600` 的纯文本文件（推荐）；
  2. `systemd` `LoadCredential=` 注入 `$CREDENTIALS_DIRECTORY/<凭据名>`；
  3. 同名内联环境变量（便于容器/K8s Secret 注入）。

| 环境变量 | 凭据回退文件名 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `PROFILE_DATA` | — | 是 | `/var/lib/tri-learning-profile` | 你们独立的加密数据库目录（`0700`） |
| `PROFILE_KEY_FILE` | `profile-key` | 是 | — | 你们独立生成的 Fernet 主加密密钥（勿与主站共用） |
| `PROFILE_ORIGIN` | — | 是 | `https://tri.havingstar.com` | 你们对外暴露的同域 Origin，如 `https://portal.company.com`（不含尾斜线） |
| `DEEPSEEK_API_KEY_FILE` | `deepseek-api-key` | 按需 | — | 你们独立配置的 DeepSeek / 兼容模型 API Key |
| `DEEPSEEK_BASE_URL` | — | 否 | `https://api.deepseek.com` | 模型接口基地址 |
| `DEEPSEEK_MODEL` | — | 否 | `deepseek-flash` | 模型名称 |
| `PROFILE_AUTH_MODE` | — | 是（第三方） | `tri_builtin` | `external`（完全交由你们登录，关闭内置登录页）；`hybrid`（迁移期双轨）；`tri_builtin`（默认内置） |
| `PROFILE_SSO_SECRET_FILE` / `PROFILE_SSO_SECRET` | `profile-sso-secret` | 启用 SSO 必填 | — | 你们后台与本服务共享的 HS256 签名密钥（建议 ≥32 字节随机 hex） |
| `PROFILE_SSO_ISSUER` | — | 推荐 | — | 校验票据中的 `iss` 字段，防止混用 |
| `PROFILE_SSO_SESSION_TTL` | — | 否 | `43200`（12 小时） | 外部后台员工会话有效期（秒，范围 300～604800） |
| `PROFILE_INTEGRATION_TOKEN_FILE` / `PROFILE_INTEGRATION_TOKEN` | `profile-integration-token` | 双向数据同步必填 | — | `/integration/v1/*` 接口的 S2S Bearer Token |
| `PROFILE_INTEGRATION_ALLOW_PHONE` | — | 否 | `0` | 设为 `1` 且请求带 `includePhone=true` 时才导出明文手机号，默认仅返回脱敏 `phoneMasked` |
| `PROFILE_WEBHOOK_URL` | — | 选配 | — | 你们接收事件推送的 HTTPS 地址 |
| `PROFILE_WEBHOOK_SECRET_FILE` / `PROFILE_WEBHOOK_SECRET` | `profile-webhook-secret` | 推荐 | — | Webhook `X-Profile-Signature: sha256=...` 验签密钥 |
| `PROFILE_ENGINE_TOKEN_FILE` / `PROFILE_ENGINE_TOKEN` | `profile-engine-token` | 复用引擎必填 | — | `/engine/v1/*` 无状态引擎接口的 S2S Bearer Token |
| `PROFILE_EMBED_ORIGINS` | — | 嵌入时必填 | 空（拒绝嵌入） | 允许嵌入的父页面 Origin 列表（空格或逗号分隔），如 `https://portal.company.com` |
| `PROFILE_EMBED_CROSS_SITE` | — | 否 | `0` | **同域反代无需开启（保持 `0` 更安全）**；仅跨站点 iframe 嵌入时设为 `1`（切换 Cookie 为 `SameSite=None; Secure`） |

---

## 二、同域 Nginx 反代参考配置

将本服务挂载在你们现有域名的 `/learning-profile/` 路径下，前后端同域天然共享 Cookie、无跨域限制：

```nginx
location /learning-profile/ {
    proxy_pass http://127.0.0.1:8165/learning-profile/;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Profile-IP $remote_addr;
    proxy_read_timeout 120s;
    client_max_body_size 36m;
}
```

---

## 三、能力 1 & 2：统一登录（SSO）与后台权限（RBAC）

你们的后台继续负责**用户名密码、手机号验证码、企业微信/微信登录、离职停权、角色配置**；前端需要打开本程序任意页面时，由你们后端实时签发一张有效期 ≤120 秒的一次性 HS256 票据（标准 JWT 格式）。

### 3.1 票据载荷规范（HS256 JWT）

**家长票据（`actor: "parent"`）：**
```json
{
  "iss": "dept-b-portal",
  "actor": "parent",
  "sub": "user_90012",
  "name": "小宇",
  "phone": "13800138000",
  "externalFamilyId": "fam_90012",
  "externalChildId": "child_501",
  "iat": 1766300000,
  "exp": 1766300120,
  "jti": "9f2a7f34-unique-once"
}
```
- `phone`、`externalFamilyId`、`externalChildId` 均可选。传入 `externalChildId` 后，家长提交的评测会自动与你们系统的孩子主键绑定，并保留你们此前预推送的外部档案字段。

**后台员工 / 管理员票据（`actor: "staff"`）：**
```json
{
  "iss": "dept-b-portal",
  "actor": "staff",
  "sub": "staff_204",
  "name": "林老师",
  "permissions": ["records:read", "chat:use", "speeches:edit"],
  "externalChildId": "child_501",
  "iat": 1766300000,
  "exp": 1766300120,
  "jti": "8c1b2e19-unique-once"
}
```
- 权限原子：
  - `records:read`：查看评测记录、已缓存的专项解读、分型说明、话术清单与家长视图（后台员工必含）。
  - `chat:use`：使用 AI 分型沟通助手，以及触发/重新生成本生专项解读（不含时前端自动隐藏右下角悬浮入口与「重新生成」按钮，接口返回 `403`）。
  - `speeches:edit`：管理员权限，可在线修改与回退任意话术及分型说明。
- 也可传简写 `"role": "staff"`（等价 `records:read` + `chat:use`）或 `"role": "admin"`（全部三项权限）。
- **安全约束**：`jti` 一次消费即作废（服务端原子防重放）；单张票据 `exp - iat <= 600` 秒；外部 SSO 员工严格按 `permissions` 鉴权，不与内置管理员姓名表混用；`POST /learning-profile/api/sso/exchange` 需携带浏览器同源校验头 `Origin: <PROFILE_ORIGIN>` 与 `X-Profile: 1`，请求体为 `{"ticket": "<JWT>", "expectedActor": "parent"|"staff"}`（身份与入口不匹配时返回 `403` 且不签发 Cookie），成功时返回响应头 `X-Profile-Context` 并写入 `HttpOnly` 会话 Cookie。

### 3.2 签发票据代码示例（零第三方库依赖）

**Python：**
```python
import base64, hashlib, hmac, json, secrets, time

def sign_profile_ticket(payload: dict, secret: str) -> str:
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")
    h = b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    p = b64(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(secret.encode("utf-8"), f"{h}.{p}".encode("ascii"), hashlib.sha256).digest()
    return f"{h}.{p}.{b64(sig)}"
```

**Node.js：**
```js
const crypto = require('crypto');
function signProfileTicket(payload, secret) {
  const b64 = buf => Buffer.from(buf).toString('base64url');
  const h = b64(JSON.stringify({ alg: 'HS256', typ: 'JWT' }));
  const p = b64(JSON.stringify(payload));
  const sig = crypto.createHmac('sha256', secret).update(`${h}.${p}`).digest('base64url');
  return `${h}.${p}.${sig}`;
}
```

### 3.3 员工离职 / 家长停用 / 权限变更即时生效

当你们后台取消某位员工权限或停用某位家长/员工账号时，调用：
```http
POST /learning-profile/integration/v1/sessions/revoke
Authorization: Bearer <PROFILE_INTEGRATION_TOKEN>
Content-Type: application/json

{"subject": "staff_204"}
```
支持批量 `{"subjects": ["staff_204", "user_90012"]}`（同时支持注销员工与家长 SSO 会话）。调用后对应会话立刻失效，下次请求立即返回 `401`。

---

## 四、能力 3 & 4：双向用户数据同步（入站推送 + 出站拉取 + Webhook）

所有 `/learning-profile/integration/v1/*` 接口使用 `Authorization: Bearer <PROFILE_INTEGRATION_TOKEN>` 鉴权。

### 4.1 向本程序推送外部用户数据（入站）

```http
PUT /learning-profile/integration/v1/students/{externalChildId}/context
Authorization: Bearer <PROFILE_INTEGRATION_TOKEN>
Content-Type: application/json

{
  "externalFamilyId": "fam_90012",
  "name": "小宇",
  "phone": "13800138000",
  "tags": ["春季班", "重点关注"],
  "displayFields": {
    "所属校区": "海淀中心",
    "班主任": "林老师",
    "近期课后表现": "计算快但应用题容易漏条件"
  },
  "aiFields": {
    "近两周学习反馈": "写作业超过 15 分钟就坐不住，但搭积木很专注"
  }
}
```
- **严格隐私分区**：
  - `displayFields` + `tags`：仅展示在后台教师端的「外部档案补充」卡片中，**绝不发送给 DeepSeek**。
  - `aiFields`：仅在后台老师使用 AI 分型助手针对该生提问时，经内置 PII 脱敏（去除手机号/昵称/出生日期）后作为补充背景注入模型。
- 同步提供 `GET`（查询绑定状态与内容）与 `DELETE`（默认仅清空外部补充字段而保留 `externalChildId` 与学生的绑定关系，不影响 `/latest` 与 `/records` 查询；如需彻底解绑可附带 `?unlink=true`）。

### 4.2 向其他系统拉取本程序数据（出站）

1. **按游标增量分页拉取全部评测记录**：
   ```http
   GET /learning-profile/integration/v1/records?since=1766000000&limit=50&scope=summary&order=asc
   Authorization: Bearer <PROFILE_INTEGRATION_TOKEN>
   ```
   - `scope=summary`（默认）：返回 `recordId`、`at`、`name`、`externalChildId`、`externalFamilyId`、`grade`、`schoolType`、`dob`、`types`、`primaryType`、`twicePair`、`diagnoses`、`parentCards`、`engagement`（在线时长与结果访问次数）、`hasCachedScript`、`phoneMasked`。
   - `scope=full`：额外包含完整 `answers`、`result`（直白文案版）、`verifiedReports`、`works`、`typeScripts`、`studentScript`（如已缓存）及 `externalContext`。
   - 支持按 `externalChildId`、`externalFamilyId`、`phone` 过滤，以及 `cursor=<nextCursor>` 游标翻页。
   - 默认不导出明文手机号；仅当服务端配置 `PROFILE_INTEGRATION_ALLOW_PHONE=1` 且请求带 `includePhone=true` 时才返回 `phone`。

2. **按外部孩子主键查询最新评测与历史**：
   ```http
   GET /learning-profile/integration/v1/students/{externalChildId}/latest?scope=full
   Authorization: Bearer <PROFILE_INTEGRATION_TOKEN>
   ```

### 4.3 实时事件推送（Webhook）

配置 `PROFILE_WEBHOOK_URL` 与 `PROFILE_WEBHOOK_SECRET` 后，本服务会在后台异步推送以下事件（内置 3 次重试，绝不阻塞家长或教师操作）：
- `assessment.submitted`：家长提交新评测（含 `recordId`、`externalChildId`、`types`、`primaryType`、`twicePair`、`parentCards`）。
- `script.generated`：教师端首次生成并缓存本生专属话术。
- `record.deleted`：评测记录被删除。

**外层 JSON 信封结构：**
```json
{
  "event": "assessment.submitted",
  "timestamp": 1766300000,
  "data": {
    "recordId": "...",
    "externalChildId": "child_501",
    "externalFamilyId": "fam_90012",
    "types": ["ADHD"],
    "primaryType": "ADHD"
  }
}
```

**请求头与验签规则：**
- `X-Profile-Event`：事件名
- `X-Profile-Timestamp`：Unix 秒级时间戳（建议接收端校验与当前时间差不超过 300 秒以防重放）
- `X-Profile-Signature`：`sha256=` + `HMAC_SHA256(secret, f"{timestamp}." + raw_body)`

---

## 五、能力 5：在其他页面中嵌入本程序模块（Iframe + postMessage）

前端已内置完整嵌入模式。页面启动后会**立刻擦除地址栏中的 `ticket` 参数**，再换取同域 HttpOnly 会话，并隐藏多余顶部导航栏。

### 5.1 嵌入 URL 参数约定

- **家长端基础路径**：`/learning-profile/?embed=1&ticket=<家长票据>&view=<视图>`
  - `view=home`：结果页 / 多孩切换页（默认）
  - `view=survey`：直接打开 5 步评测问卷
- **后台端基础路径**：`/learning-profile/teacher/?embed=1&ticket=<员工票据>&view=<视图>`
  - `view=home`：评测记录列表（默认）
  - `view=record&externalChildId=child_501&tab=result|script|answers|files`：直接嵌入单生评测详情（也支持 `recordId=<id>`）
  - `view=familyView&externalChildId=child_501`：直接嵌入该生的家长视图预览
  - `view=guide`：分型说明页
  - `view=speeches`：话术清单页
  - `view=chat&externalChildId=child_501`：直接嵌入单生（或省略 `externalChildId` 为通用）AI 分型沟通助手

### 5.2 宿主页面监听与反向控制（`postMessage`）

```js
const iframe = document.getElementById('profile-frame');

// 建议：教师后台/AI 聊天/话术编辑弹窗推荐使用固定视口高度（如 height: 85vh 或 100%）让 iframe 内部滚动；
// 家长结果页或只读详情页可按需启用下方 resize 自适应高度。
window.addEventListener('message', (e) => {
  if (e.origin !== location.origin) return;
  const msg = e.data;
  if (!msg || msg.source !== 'tri-learning-profile') return;
  if (msg.type === 'resize' && msg.height) {
    iframe.style.height = `${Math.max(480, msg.height)}px`;
  } else if (msg.type === 'submitted') {
    console.log('家长已提交新评测:', msg.recordId);
  } else if (msg.type === 'auth_expired') {
    // 静默向你们后端申请一张新 ticket 刷新 iframe
  } else if (msg.type === 'close') {
    // 关闭嵌入抽屉/弹窗
  }
});

// 2. 宿主无需重载 iframe，直接切换当前查看的孩子或标签页
iframe.contentWindow.postMessage({
  source: 'tri-learning-profile-host',
  type: 'navigate',
  view: 'record',
  externalChildId: 'child_502',
  tab: 'script',
}, location.origin);
```

---

## 六、能力 6：无状态 DeepSeek 与分型引擎 API（`/engine/v1/*`）

如果你们有自建页面（例如独立 H5、小程序、CRM 侧边栏、客服工作台）想**直接复用本项目的分型规则、话术知识库、报告/作品提取、专项解读、去 AI 味改写或 AI 沟通助手**，且完全不依赖本服务数据库，可直接从你们后端调用 `/learning-profile/engine/v1/*`（全部使用 `Authorization: Bearer <PROFILE_ENGINE_TOKEN>` 鉴权，零状态、不写库）：

| 接口 | 方法 | 作用 |
| --- | --- | --- |
| `/learning-profile/engine/v1/meta` | `GET` | 拉取完整问卷 schema（`form`）、六分型定义与家长优先级、55 标签、三段式话术、Humanizer 规则；加 `?includeSpeeches=true` 同时拉取完整 327 条话术库（自动同步本实例管理员在线修订） |
| `/learning-profile/engine/v1/classify` | `POST` | 传入 `{answers, verifiedReports?, works?}`，执行六步本地确定性分型，返回 `result`、`parentCards`、`teacherRoles`、`typeScripts`、`twicePair` |
| `/learning-profile/engine/v1/extract/report` | `POST` | 传入 `{filename, dataBase64, scale?}`，在隔离沙箱子进程离线 OCR + 提取韦氏主指数与医院诊断结论 |
| `/learning-profile/engine/v1/extract/artwork` | `POST` | 传入 `{filename, dataBase64, consent?}`，沙箱提取作品页并调用视觉模型输出结构复杂度、细节丰富度与特征 |
| `/learning-profile/engine/v1/student-script` | `POST` | 传入 `{record, overrides?, useOverrides?}`（需 `four-v2` 且 `accept: true`，否则返回 `supported: false`），按内置四档标签映射与并发信号量调用 DeepSeek 产出高确信度逐生专属话术，自动叠加实例管理员修订 |
| `/learning-profile/engine/v1/chat` | `POST` | 传入 `{message, images?, history?, studentRecord?, scrubNames?, externalAiContext?}`，自动对手机号、姓名/昵称与出生日期脱敏，调用内置话术库 + `chat_humanizer`（≤300 字纯自然段、零列表、去 AI 味、支持诊断/聊天截图）返回 `{reply, paragraphs}` |
| `/learning-profile/engine/v1/humanize` | `POST` | 传入 `{text, maxChars?}`，独立复用去 AI 味与分段清洗规则 |
| `/learning-profile/engine/v1/faq-summarize` | `POST` | 传入 `{mode: "general"|"student", questions: [...]}`，按内置规则聚类出 Top 3 常见问题 |

---

## 七、上游更新后的 1 分钟快速升级 SOP

上游仓库（`https://github.com/luxinamo/tri-learning-profile` 的 `main` 分支）会不定期迭代分型策略、话术库、AI 提示词和前端体验。因为你们的全部密钥与配置均保存在仓库外部（如 `/etc/learning-profile/` 与 `systemd` 环境文件），升级只需 3 步：

```sh
cd /srv/tri-learning-profile

# 1. 拉取上游最新代码并更新依赖（仅当 requirements.txt 变化时才安装）
git fetch origin main && git reset --hard origin/main
.venv/bin/pip install -r requirements.txt

# 2. 离线契约自检（校验话术库 + SSO + 双向数据 + 引擎 API，零副作用）
.venv/bin/python tools/build_speech_library.py --check
.venv/bin/python tools/verify_integration.py --self-test

# 3. 平滑重启服务并做线上接口巡检（自动兼容旧数据库表结构，无需手工迁库）
sudo systemctl restart tri-learning-profile
.venv/bin/python tools/verify_integration.py \
  --base-url https://your-portal.company.com \
  --origin https://your-portal.company.com
```

> 数据库表结构遵循向后兼容增量演进原则（仅增表/增列、不改写既有密文记录），升级不会破坏你们已有数据或集成接口契约。
