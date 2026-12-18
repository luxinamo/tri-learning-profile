import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
import hmac
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
import unicodedata
from contextlib import asynccontextmanager, contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
from uuid import UUID

import httpx
from cryptography.fernet import Fernet
from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response

from advice import QA, artwork, credential, recommend
from roles import ROLES, cards, guide, names
from rules import FORM, ROOT, classify, need, validate
from strategy import diagnosis_labels

BASE = "/learning-profile/"
API = BASE + "api/"
HOME = Path(os.getenv("PROFILE_DATA", "/var/lib/tri-learning-profile"))
HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
os.umask(0o077)
KEY = credential("PROFILE_KEY_FILE", "profile-key").encode()
BOX = Fernet(KEY)
ORIGIN = os.getenv("PROFILE_ORIGIN", "https://tri.havingstar.com")
secure = ORIGIN.startswith("https:")


@asynccontextmanager
async def lifespan(app):
    async def maintenance():
        while True:
            await asyncio.sleep(900)
            await asyncio.to_thread(clean)

    task = asyncio.create_task(maintenance())
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(lifespan=lifespan, openapi_url=None, docs_url=None, redoc_url=None)
pool = threading.BoundedSemaphore(2)
MB = 1024**2


def stamp():
    return int(time.time())


def uid():
    return secrets.token_urlsafe(32)


def digest(s):
    return hmac.new(KEY, s.encode(), "sha256").hexdigest()


def seal(x):
    return BOX.encrypt(json.dumps(x, ensure_ascii=False, allow_nan=False).encode())


def unseal(x):
    return json.loads(BOX.decrypt(x))


def check(b, code, msg):
    if not b:
        raise HTTPException(code, msg)


@contextmanager
def db():
    con = sqlite3.connect(HOME / "vault.sqlite", timeout=10)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


with db() as c:
    c.executescript("""
    PRAGMA journal_mode=WAL;
    PRAGMA secure_delete=ON;
    CREATE TABLE IF NOT EXISTS owners(id TEXT PRIMARY KEY, phone TEXT, family TEXT, name BLOB);
    CREATE TABLE IF NOT EXISTS contacts(lookup TEXT PRIMARY KEY, number TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS search_phone ON owners(phone);
    CREATE INDEX IF NOT EXISTS find_family ON owners(family,phone);
    CREATE TABLE IF NOT EXISTS devices(token TEXT, owner TEXT, expires INTEGER, PRIMARY KEY(token,owner));
    CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, role TEXT, subject TEXT, info BLOB, expires INTEGER);
    DELETE FROM sessions WHERE role='demo';
    CREATE TABLE IF NOT EXISTS transfers(token TEXT PRIMARY KEY, owner TEXT, expires INTEGER);
    CREATE TABLE IF NOT EXISTS docs(id TEXT PRIMARY KEY, owner TEXT, entry TEXT, at INTEGER, size INTEGER, info BLOB, data BLOB);
    CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY, owner TEXT, at INTEGER, payload BLOB);
    CREATE INDEX IF NOT EXISTS history ON records(owner);
    CREATE INDEX IF NOT EXISTS recent_time ON records(at);
    CREATE TABLE IF NOT EXISTS limits(bucket TEXT PRIMARY KEY, n INTEGER, expires INTEGER);
    CREATE TABLE IF NOT EXISTS events(at INTEGER, who TEXT, op TEXT, target TEXT);
    """)


def audit(who, op, target):
    with db() as c:
        c.execute(
            "INSERT INTO events VALUES(?,?,?,?)",
            (stamp(), digest(who), op, digest(target)),
        )


def clean():
    with db() as c:
        for table in ("sessions", "transfers", "devices", "limits"):
            c.execute("DELETE FROM " + table + " WHERE expires<?", (stamp(),))
        c.execute("DELETE FROM docs WHERE entry IS NULL AND at<?", (stamp() - 86400,))
        c.execute("DELETE FROM events WHERE at<?", (stamp() - 180 * 86400,))
        c.execute(
            "DELETE FROM owners WHERE id NOT IN (SELECT owner FROM devices UNION SELECT owner FROM records "
            "UNION SELECT owner FROM docs UNION SELECT subject FROM sessions WHERE role='parent')"
        )
        c.execute("DELETE FROM contacts WHERE NOT EXISTS (SELECT 1 FROM owners WHERE phone=contacts.lookup)")


clean()


def rate(req, kind, max_n, span=3600, *, subject=None):
    bucket = digest(
        kind
        + ":"
        + (subject or req.headers.get("x-profile-ip") or req.client.host)
        + ":"
        + str(stamp() // span)
    )
    with db() as c:
        c.execute(
            "INSERT INTO limits VALUES(?,1,?) ON CONFLICT(bucket) DO UPDATE SET n=n+1",
            (bucket, stamp() + span),
        )
        n = c.execute("SELECT n FROM limits WHERE bucket=?", (bucket,)).fetchone()[0]
    check(n <= max_n, 429, "操作次数较多，请稍后再试。")


@app.exception_handler(RequestValidationError)
async def validation(req, exc):
    return JSONResponse({"detail": "请检查输入内容或文件格式。"}, 422)


@app.exception_handler(ValueError)
async def invalid(req, exc):
    s = str(exc)
    return JSONResponse(
        {"detail": s if re.match("^[一-鿿]", s) else "请检查输入内容。"}, 422
    )


@app.middleware("http")
async def guard(req, next_handler):
    path = req.url.path
    if req.method not in ("GET", "HEAD") and (
        req.headers.get("origin") != ORIGIN or req.headers.get("x-profile") != "1"
    ):
        return Response(status_code=403)
    if (
        req.method == "POST"
        and req.headers.get("content-length", "").isdigit()
        and int(req.headers["content-length"])
        > (34 * MB if path == API + "file" else 64000)
    ):
        return Response(status_code=413)
    if path == API + "file":
        try:
            who(req)
        except HTTPException:
            return JSONResponse({"detail": "请重新登录后上传。"}, 401)
    if (
        path.startswith(API)
        and path != API + "file"
        and req.method == "POST"
        and not req.headers.get("content-type", "").startswith("application/json")
    ):
        return Response(status_code=415)
    if (
        path.startswith(API)
        and req.method == "POST"
        and not req.headers.get("content-length", "").isdigit()
    ):
        return Response(status_code=411)
    resp = await next_handler(req)
    if hasattr(req.state, "renew_login") and resp.status_code < 400:
        key, token = req.state.renew_login
        put(resp, key, token)
    if "lp_demo" in req.cookies:
        resp.delete_cookie("lp_demo", path=BASE)
    resp.headers.update(
        {
            "Cache-Control": "private,no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "X-Robots-Tag": "noindex, nofollow",
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; media-src blob:; connect-src 'self'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'",
        }
    )
    return resp


def put(resp, k, v, ttl=None):
    # Persist across restarts. Browsers can cap retention or clear site data.
    resp.set_cookie(
        k, v, max_age=ttl, expires="Fri, 31 Dec 9999 23:59:59 GMT" if ttl is None else None,
        path=BASE,
        httponly=True, secure=secure, samesite="strict",
    )


def session(req, resp, role, sub, info):
    key = "lp_" + role
    tok = uid()
    with db() as c:
        c.execute(
            "DELETE FROM sessions WHERE token=?", (digest(req.cookies.get(key, "")),)
        )
        c.execute(
            "INSERT INTO sessions VALUES(?,?,?,?,?)",
            (digest(tok), role, sub, seal(info), None),
        )
    put(resp, key, tok)
    resp.headers["X-Profile-Context"] = digest("context:" + tok)


BROWSER_COOKIE = "pie_web_browser"
BROWSER_VALUE = re.compile(r"[A-Za-z0-9_-]{43}")
BROWSER_HELP = "当前浏览器未通过验证。请重新登录，仍无法登录时请联系管理员。"
COOKIE_HELP = "浏览器没有保存登录信息。请允许本站使用 Cookie，刷新页面后重试。"
LOCAL_BROWSER_HELP = "请用原来登录过的浏览器。更换设备请联系管理员。"
TEACHER_HELP = "请核对姓名或邮箱。若填写无误，请联系管理员核对教师权限。"
BROWSER_LIMIT = "浏览器数量已达上限。请用原来登录过的浏览器，或联系管理员重置。"
VERIFY_DOWN = "教师登录服务暂时不可用，请稍后重试。"


def issue_browser(response):
    # This only establishes cookie support. It does not reserve a teacher slot.
    response.set_cookie(
        BROWSER_COOKIE, uid(), max_age=34560000, path="/",
        secure=secure, httponly=True, samesite="strict",
    )


def teacher_subject(login, teacher):
    # Local approval is issued by the private verifier only after it has checked
    # the pinned account pair and this browser. A name on its own grants nothing.
    t = teacher
    check(t.get("active") is True and t.get("blocked") is False, 403, TEACHER_HELP)
    if t.get("identity_source") == "pie_local":
        key = t.get("pie_teacher_id")
        check(
            login == t.get("name") == "lux"
            and t.get("local_approved") is True
            and "stuhub_teacher_id" not in t
            and "is_employed" not in t
            and type(t.get("epoch")) is int
            and t["epoch"] >= 0
            and type(key) is str
            and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", key)
            and UUID(key).int != 0,
            403,
            TEACHER_HELP,
        )
        return "local:pie:" + key

    ident = t.get("stuhub_teacher_id")
    check(
        "identity_source" not in t
        and "pie_teacher_id" not in t
        and "local_approved" not in t
        and type(ident) is int
        and ident > 0
        and t.get("is_employed") is True
        and type(t.get("epoch")) is int
        and t["epoch"] >= 0,
        403,
        TEACHER_HELP,
    )
    return str(ident)


def verify_teacher(req, login, *, register=False):
    browser = req.cookies.get(BROWSER_COOKIE, "")
    browser_help = LOCAL_BROWSER_HELP if login == "lux" else BROWSER_HELP
    check(BROWSER_VALUE.fullmatch(browser), 403, browser_help)
    try:
        if register:
            url = os.environ["PROFILE_TEACHER_LOGIN_URL"]
            token = credential("PROFILE_TEACHER_LOGIN_TOKEN_FILE", "teacher-login")
        else:
            url = os.environ["PROFILE_TEACHER_VERIFY_URL"]
            token = credential("PROFILE_TEACHER_VERIFY_TOKEN_FILE", "teacher-verify-token")
        check(token, 503, VERIFY_DOWN)
        resp = httpx.post(
            url,
            headers={"Authorization": "Bearer " + token},
            json={"login": login, "browser": browser},
            timeout=7,
            trust_env=False,
        )
        if resp.status_code in (403, 409):
            code = resp.json().get("error")
            if resp.status_code == 403:
                if code == "browser_unregistered":
                    raise HTTPException(403, browser_help)
                if code == "browser_limit":
                    raise HTTPException(403, BROWSER_LIMIT)
                if code == "teacher_login_inactive":
                    raise HTTPException(403, "此账号暂未开通评测权限，请联系管理员。")
                if code == "teacher_forbidden":
                    raise HTTPException(403, TEACHER_HELP)
            elif code == "teacher_email_ambiguous":
                raise HTTPException(409, "这个邮箱对应多个账号，请联系管理员核对邮箱。")
            elif code == "teacher_login_ambiguous":
                raise HTTPException(409, "有同名老师，请改用登记邮箱登录。")
        if resp.status_code == 429:
            raise HTTPException(429, "登录尝试次数较多，请稍后重试。")
        if resp.status_code != 200:
            raise HTTPException(503, VERIFY_DOWN)
        data = resp.json()
        t, p = data["teacher"], data["principal"]
        ident = teacher_subject(login, t)
        local = ident.startswith("local:pie:")
        # Keep the established vault subject for existing sessions and audit history.
        check(
            type(data["schema_version"]) is int and data["schema_version"] == 1
            and p["source"] == ("pie_local" if local else "stuhub")
            and p["subject"] == (ident if local else "stuhub:" + ident)
            and p["eligible"] is True and p["browser_verified"] is True
            and type(p["epoch"]) is int and p["epoch"] == t["epoch"]
            and isinstance(p["name"], str) and p["name"].strip()
            and p["name"] == t["name"],
            503,
            VERIFY_DOWN,
        )
        return ident, dict(
            login=login, name=t["name"], epoch=str(t["epoch"]), browser=digest(browser)
        )
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, VERIFY_DOWN)


def check_context(req, token):
    ctx = req.headers.get("x-profile-context")
    if ctx is not None:
        check(ctx == digest("context:" + token), 401, "此浏览器的登录已改变，请重新登录。")


def who(req, role="parent", *, restoring=False):
    key = "lp_" + role
    token = req.cookies.get(key, "")
    k = digest(token)
    with db() as c:
        row = c.execute(
            "SELECT * FROM sessions WHERE token=? AND role=? AND (expires IS NULL OR expires>?)",
            (k, role, stamp()),
        ).fetchone()
    check(row, 401, "登录已过期，请重新登录。")
    check_context(req, token)
    info = unseal(row["info"])
    if role == "teacher":
        ident, actual = verify_teacher(req, info["login"])
        check(
            ident == row["subject"]
            and info["browser"] == actual["browser"]
            and info["epoch"] == actual["epoch"],
            403,
            "权限已变化，请重新登录。",
        )
    legacy = row["expires"] is not None
    if legacy or restoring:
        with db() as c:
            # Upgrade only a still-valid, verified session. Never recreate a
            # session removed by logout or account switching during verification.
            if legacy:
                c.execute(
                    "UPDATE sessions SET expires=NULL WHERE token=? AND role=? AND expires>?",
                    (k, role, stamp()),
                )
            active = c.execute(
                "SELECT 1 FROM sessions WHERE token=? AND role=? AND expires IS NULL",
                (k, role),
            ).fetchone()
        check(active, 401, "请重新登录。")
        req.state.renew_login = (key, token)
    return row["subject"], info


def phone_number(x):
    n = re.sub(r"[\s-]", "", str(x or ""))
    need(re.fullmatch("1[3-9][0-9]{9}", n), "请填写 11 位手机号。")
    return n


def phone(x):
    return digest("tel:" + phone_number(x))


@app.get(BASE + "health")
def health():
    return {"ok": True, "release": os.getenv("PROFILE_VERSION", "local")[:16]}


@app.get(BASE)
def front():
    return FileResponse(ROOT / "static/index.html")


@app.get(BASE + "teacher/")
def teacher_front(req: Request):
    response = front()
    # A cross-site navigation can omit an existing Strict cookie. In that case
    # wait for the same-origin login request before considering a new one.
    if (
        os.getenv("PROFILE_TEACHER_LOGIN_URL")
        and not req.cookies.get(BROWSER_COOKIE)
        and req.headers.get("sec-fetch-site") != "cross-site"
    ):
        issue_browser(response)
    return response


@app.get(BASE + "assets/{filename}")
def assets(filename: str):
    check(
        filename
        in tuple(f"{v[1]}.webp" for v in ROLES.values())
        + (
            "app.js",
            "motion.js",
            "three.module.js",
            "orbit.webp",
            "theme.css",
            "form.json",
            "map.svg",
        ),
        404,
        "文件不存在。",
    )
    return FileResponse(ROOT / "static" / filename)


@app.post(API + "enter")
def login(req: Request, d: dict):
    rate(req, "login", 40, 600)
    need(isinstance(d.get("nickname"), str), "请填写孩子昵称。")
    nickname = unicodedata.normalize("NFKC", str(d.get("nickname", ""))).strip()
    need(1 <= len(nickname) <= 28, "请填写孩子昵称，最多 28 个字。")
    number = phone_number(d.get("phone"))
    no = phone(number)
    rate(req, "family-login", 12, 600, subject=no)
    family = digest(no + "|" + nickname.casefold())
    device = req.cookies.get("lp_device") or uid()
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        owners = c.execute(
            "SELECT id FROM owners WHERE family=? AND phone=? LIMIT 2", (family, no)
        ).fetchall()
        check(len(owners) <= 1, 409, "有同名记录，请联系老师核对。")
        sub = owners[0][0] if owners else uid()
        if not owners:
            c.execute(
                "INSERT INTO owners VALUES(?,?,?,?)", (sub, no, family, seal(nickname))
            )
            c.execute(
                "INSERT INTO devices VALUES(?,?,?)",
                (digest(device), sub, stamp() + 31536000),
            )
        else:
            # Only renew a valid, pre-existing binding to legacy originals.
            c.execute(
                "UPDATE devices SET expires=? WHERE token=? AND owner=? AND expires>?",
                (stamp() + 31536000, digest(device), sub, stamp()),
            )
        # Keep the original search and family keys. A successful login also
        # supplies the number for older records with the same lookup key.
        c.execute(
            "INSERT INTO contacts(lookup,number) VALUES(?,?) ON CONFLICT(lookup) DO NOTHING",
            (no, number),
        )
    info = {"name": nickname}
    res = login_response("parent", info)
    put(res, "lp_device", device, 31536000)
    session(req, res, "parent", sub, info)
    return res


@app.post(API + "teacher")
def teacher(req: Request, d: dict):
    rate(req, "teacher", 30, 600)
    need(isinstance(d.get("login"), str), "请输入教师姓名或邮箱。")
    name = d["login"].strip()
    need(1 <= len(name) <= 254, "请输入教师姓名或邮箱。")
    need(name.isprintable() and not name.isdecimal(), "请输入教师姓名或邮箱。")
    if os.getenv("PROFILE_TEACHER_LOGIN_URL"):
        if not BROWSER_VALUE.fullmatch(req.cookies.get(BROWSER_COOKIE, "")):
            # No registration until a same-origin request returns the cookie.
            response = JSONResponse({"detail": COOKIE_HELP}, 428)
            issue_browser(response)
            return response
        ident, info = verify_teacher(req, name, register=True)
    else:
        # Older deployments support verification of an existing browser only.
        ident, info = verify_teacher(req, name)
    resp = login_response("teacher", info)
    session(req, resp, "teacher", ident, info)
    audit(ident, "login", ident)
    return resp


def login_response(role, info):
    data = {"name": info["name"]}
    if role == "teacher":
        data["roleNames"] = {k: v[0] for k, v in ROLES.items()}
    return JSONResponse(data)


@app.get(API + "session")
def resume(req: Request, role: str):
    check(
        req.headers.get("x-profile") == "1"
        and req.headers.get("origin", ORIGIN) == ORIGIN
        and req.headers.get("sec-fetch-site", "same-origin") == "same-origin",
        403, "请从本站打开。",
    )
    need(role in ("parent", "teacher"), "请检查登录入口。")
    token = req.cookies.get("lp_" + role)
    if not token:
        return {}
    _, info = who(req, role, restoring=True)
    resp = login_response(role, info)
    resp.headers["X-Profile-Context"] = digest("context:" + token)
    if role == "parent":
        # A missing device gets a fresh ID, never access to prior originals.
        put(resp, "lp_device", req.cookies.get("lp_device") or uid(), 31536000)
    return resp


@app.post(API + "qna")
def teacher_qna(req: Request):
    teacher_id, _ = who(req, "teacher")
    audit(teacher_id, "qna", "library")
    return QA


@app.post(API + "guide")
def teacher_guide(req: Request):
    ident, _ = who(req, "teacher")
    audit(ident, "guide", "roles")
    return guide()


def teacher_view(d):
    # An old open tab must not fall back to a real family session on this device.
    check(not d.get("demo"), 410, "该页面已停用，请刷新页面。")
    return d.get("teacher") is True


@app.post(API + "exit")
def exit_account(req: Request, d: dict):
    key = "lp_teacher" if teacher_view(d) else "lp_parent"
    check_context(req, req.cookies.get(key, ""))
    resp = JSONResponse({})
    with db() as c:
        c.execute(
            "DELETE FROM sessions WHERE token=?", (digest(req.cookies.get(key, "")),)
        )
    resp.delete_cookie(key, path=BASE)
    return resp


def origin_key(req):
    device = req.cookies.get("lp_device")
    check(device, 401, "请重新登录。")
    return digest("origin:" + device)


def on_origin(req, c, sub, payload):
    # New records bind individually. Prior records used a family/device pair.
    if "_origin" in payload:
        return hmac.compare_digest(payload.pop("_origin"), origin_key(req))
    token = digest(req.cookies.get("lp_device", ""))
    return bool(
        c.execute(
            "SELECT 1 FROM devices WHERE token=? AND owner=? AND expires>?",
            (token, sub, stamp()),
        ).fetchone()
    )


def process(data, ext, kind, consent, *, current=False):
    if not pool.acquire(timeout=3):
        raise HTTPException(503, "正在处理其他材料，请稍后重试。")
    try:
        env = {
            "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
            "LANG": "C.UTF-8",
            "OMP_THREAD_LIMIT": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        mode = "report-v2" if current and kind == "report" else kind
        p = subprocess.run(
            [sys.executable, str(ROOT / "extract.py"), ext, mode],
            input=data,
            capture_output=True,
            env=env,
            timeout=75,
            cwd=ROOT,
        )
        if p.returncode and kind == "art" and ext in ("doc", "docx"):
            raise ValueError(
                "没有读到可用的作品图片，请将文档另存为 PDF 或直接上传图片。"
            )
        need(
            p.returncode == 0,
            "无法读取这份文件。请检查格式、页数、压缩包内容或密码后重试。",
        )
        files = json.loads(p.stdout)
        if kind == "art":
            need(1 <= len(files) <= 32, "请核对作品的图片或页数。")
            if not consent:
                return [{} for _ in files]

            # Each page has its own scores. Never combine maxima from different pages.
            def observe(page):
                return {**artwork(page["picture"]), "location": page["location"]}

            with ThreadPoolExecutor(max_workers=4) as executor:
                return list(executor.map(observe, files))
        return files
    except subprocess.TimeoutExpired:
        raise HTTPException(422, "处理时间过长，请只上传关键页。")
    finally:
        pool.release()


@app.post(API + "file")
def upload(
    req: Request,
    file: UploadFile,
    kind: str = Form(),
    consent: bool = Form(False),
    guardian: bool = Form(False),
    scale: str = Form(""),
):
    sub, _ = who(req)
    rate(req, "file", 36)
    need(guardian and kind in ("report", "art"), "请确认材料授权和用途。")
    data = file.file.read(32 * MB + 1)
    name = re.sub(r"[^\w. （）()-]", "_", file.filename or "")[-125:]
    ext = name.rsplit(".", 1)[-1].lower()
    need(0 < len(data) <= 32 * MB, "单个文件须在 32 MB 以内。")
    with db() as c:
        check(
            c.execute(
                "SELECT count(*) FROM docs WHERE owner=? AND entry IS NULL", (sub,)
            ).fetchone()[0]
            < 12,
            429,
            "请先移除不用的附件。",
        )
    need(scale in ("", "four-v2"), "请刷新问卷。")
    automatic = scale == "four-v2"
    parts = process(data, ext, kind, automatic or consent, current=automatic)
    inventory = {}
    if kind == "report":
        for part in parts:
            inventory.update(part.pop("_document", {}))
    fid = uid()
    meta = dict(
        id=fid,
        name=name,
        kind=kind,
        size=len(data),
        parts=parts,
        **(
            {"scale": scale}
            if automatic
            else {"imageConsent": bool(kind == "art" and consent)}
        ),
    )
    with db() as c:
        c.execute(
            "INSERT INTO docs VALUES(?,?,?,?,?,?,?)",
            (
                fid,
                sub,
                None,
                stamp(),
                len(data),
                seal(dict(meta, **inventory, _origin=origin_key(req))),
                BOX.encrypt(data),
            ),
        )
    # The family confirms transcription, never the artwork analysis.
    if kind == "art":
        return {key: meta[key] for key in ("id", "name", "kind", "size")}
    return meta


def family_record(payload):
    """Only entered values and links to the family's own original documents."""
    return {
        "answers": payload["answers"],
        "roles": cards(payload["result"]["types"]),
        "files": [
            {key: f[key] for key in ("id", "name", "size", "kind")}
            for f in payload["files"]
            if not f.get("teacherOnly")
        ],
    }


@app.post(API + "discard")
def discard(req: Request, d: dict):
    sub, _ = who(req)
    need(type(d.get("id")) is str, "请检查文件编号。")
    with db() as c:
        draft = c.execute(
            "SELECT info FROM docs WHERE id=? AND owner=? AND entry IS NULL",
            (d["id"], sub),
        ).fetchone()
        if draft:
            check(on_origin(req, c, sub, unseal(draft[0])), 404, "未找到附件。")
        c.execute(
            "DELETE FROM docs WHERE id=? AND owner=? AND entry IS NULL",
            (d.get("id"), sub),
        )
    return {}


def check_identity(answers):
    fields = FORM["identity"]
    need(
        not answers.get("sex") or answers["sex"] in fields["sex"],
        "请从列表中选择性别。",
    )
    need(
        "hours" not in answers
        and (
            "minutes" not in answers
            or answers["minutes"] in [h * 60 for h in fields["afterHours"]]
        ),
        "请从列表中选择工作日课后学习时长。",
    )
    grades = fields["grade"].values()
    need(
        not answers.get("grade") or any(answers["grade"] in g for g in grades),
        "请从列表中选择年级或幼儿园班级。",
    )
    if answers.get("dob"):
        today = datetime.fromtimestamp(stamp(), timezone(timedelta(hours=8))).date()
        dob = date.fromisoformat(answers["dob"])
        age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
        need(
            dob.isoformat() == answers["dob"]
            and fields["minAge"] <= age <= fields["maxAge"],
            f"请核对出生日期，年龄范围为 {fields['minAge']} 至 {fields['maxAge']} 周岁。",
        )


@app.post(API + "submit")
def submit(req: Request, d: dict):
    sub, _ = who(req)
    rate(req, "submit", 12)
    ans = d.get("answers", {})
    validate(ans)
    ids = d.get("files", [])
    need(
        type(ids) is list
        and len(ids) <= 8
        and all(type(i) is str for i in ids)
        and len(set(ids)) == len(ids),
        "最多上传 8 个文件。",
    )
    code = d.get("requestId", "")
    need(
        type(code) is str and re.fullmatch("[a-zA-Z0-9-]{16,60}", code),
        "提交编号无效。",
    )
    key = digest(sub + code)
    reports = []
    works = []
    files = []
    checked = d.get("verified", [])
    need(
        type(checked) is list and all(type(x) is str for x in checked),
        "请重新核对材料。",
    )
    with db() as c:
        if c.execute(
            "SELECT 1 FROM records WHERE id=? AND owner=?", (key, sub)
        ).fetchone():
            return {"id": key}
        if ans.get("scale") == "four-v2":
            check_identity(ans)
        for fid in ids:
            f = c.execute(
                "SELECT info FROM docs WHERE owner=? AND id=? AND entry IS NULL",
                (sub, fid),
            ).fetchone()
            need(f, "附件已失效，请重新上传。")
            meta = unseal(f[0])
            check(on_origin(req, c, sub, meta), 404, "未找到附件。")
            files.append(meta)
            if meta["kind"] == "report":
                for i, p in enumerate(meta["parts"]):
                    if fid + ":" + str(i) in checked and (
                        p["flags"] or p["indices"] or p.get("observations")
                    ):
                        reports.append(p)
            elif ans.get("scale") == "four-v2":
                need(meta.get("scale") == "four-v2", "请重新上传这份作品。")
                works.extend(w for w in meta["parts"] if w.get("valid"))
            elif ans.get("imageConsent") and meta.get("imageConsent"):
                works.extend(w for w in meta["parts"] if w.get("valid"))
    need(sum(f["size"] for f in files) <= 64 * MB, "每次评测的附件总计不可超过 64 MB。")
    need(sum(f["kind"] == "art" for f in files) <= 1, "请只选一件作品。")
    # Extract evidence before this point. Only local rules select and rank types.
    result = classify(ans, reports, works)
    if sum(len(f["parts"]) for f in files if f["kind"] == "report") > len(reports):
        result["flags"].append(
            "有报告未识别或未确认，已保留给老师查看，未用于自动分析。"
        )
    recommend(ans, result, reports, works)
    payload = {
        "_origin": origin_key(req),
        "answers": ans,
        "files": files,
        "result": result,
        "verifiedReports": reports,
        "works": works,
    }
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        if c.execute("SELECT 1 FROM records WHERE id=?", (key,)).fetchone():
            return {"id": key}
        for fid in ids:
            need(
                c.execute(
                    "UPDATE docs SET entry=? WHERE id=? AND owner=? AND entry IS NULL",
                    (key, fid, sub),
                ).rowcount
                == 1,
                "附件已过期，请重新上传。",
            )
        c.execute(
            "INSERT INTO records VALUES(?,?,?,?)", (key, sub, stamp(), seal(payload))
        )
    return {"id": key}


def require_role_view(req: Request, *, saved: bool = False):
    # Pre-role pages expect private result fields. Let in-flight submissions
    # finish, then tell the old client to refresh instead of restoring them.
    check(
        req.headers.get("x-profile-view") == "roles-v1",
        409,
        "答卷已保存。请刷新页面后重新登录查看，无需重复提交。"
        if saved
        else "评测页面已更新，请刷新页面后重新登录。已提交的答卷无需重复填写。",
    )


def shanghai_day():
    offset = 8 * 3600
    start = (stamp() + offset) // 86400 * 86400 - offset
    return start, start + 86400


def listing_scope(d):
    scopes = [key for key in ("today", "recent") if d.get(key) is True]
    if "code" in d:
        scopes.append("code")
    if not scopes:
        return None
    check(d.get("teacher") is True, 403, "请登录教师查询站。")
    need(len(scopes) == 1 and not d.get("phone"), "请重新选择查询范围。")
    if scopes[0] == "code":
        need(
            isinstance(d["code"], str) and re.fullmatch(r"P[0-9]{3}", d["code"]),
            "请核对评测编号。",
        )
    return scopes[0]


def record_window(scope, code):
    # List and read use the same window, including same-second ties.
    base = "SELECT r.rowid FROM records r JOIN owners o ON r.owner=o.id "
    order = " ORDER BY r.at DESC,r.rowid DESC"
    if scope == "code":
        return base + "WHERE r.owner=?", ("survey-v5:" + code,)
    start, end = shanghai_day()
    if scope == "today":
        return base + "WHERE r.at>=? AND r.at<?" + order, (start, end)
    # One statement and one snapshot. Today's rows can exceed the lower limit.
    return (
        base
        + "WHERE r.at<?"
        + order
        + " LIMIT (SELECT max(200,count(*)) FROM records r JOIN owners o ON r.owner=o.id "
        "WHERE r.at>=? AND r.at<?)",
        (end, start, end),
    )


def teacher_summary(data):
    a = data.get("answers", {})
    papers = [f for f in data.get("files", []) if f["kind"] == "report"]
    verified = data.get("verifiedReports", [])
    # Earlier reviews cite a separately verified ADHD report by file id.
    # A generic dx marker or a teaching direction alone proves no diagnosis.
    source = data["result"].get("steps", {}).get("attentionSourceFile")
    reviewed_adhd = bool(source) and any(
        f.get("id") == source and f.get("dx") is True for f in papers
    )
    archived = data.get("archive", {})
    dob = a.get("dob") or archived.get("dob")

    def status(key, field, recorded):
        if any(
            f.get(key) or any(p.get(field) for p in f.get("parts", [])) for f in papers
        ):
            return "有原件"
        if recorded or any(p.get(field) for p in verified):
            return "有记录"
        return (
            "待核"
            if any(not f.get("dx") and not f.get("iq") for f in papers)
            else "未见"
        )

    return dict(
        types=data["result"]["types"],
        dob=dob,
        grade=a.get("grade"),
        schoolType=a.get("schoolType"),
        diagnoses=diagnosis_labels(a, verified, reviewed_adhd=reviewed_adhd),
        hasReports=bool(papers),
        diagnosis=status(
            "dx",
            "flags",
            bool(a.get("diagnoses")) or "正式诊断" in a.get("sources", [])
            or a.get("attention") in ("明确诊断", "明确排除"),
        ),
        iq=status("iq", "indices", a.get("iq") or a.get("low") or a.get("high")),
    )


def listed_records(ident, scope, code):
    window, params = record_window(scope, code)
    audit(ident, scope, code or str(shanghai_day()[0]))
    seen, rows = set(), []
    with db() as c:
        for r in c.execute(
            "SELECT r.id,r.at,o.name,r.payload,o.family,t.number FROM records r "
            "JOIN owners o ON r.owner=o.id LEFT JOIN contacts t ON t.lookup=o.phone "
            "WHERE r.rowid IN (" + window + ") "
            "ORDER BY r.at DESC,r.rowid DESC",
            params,
        ):
            data = unseal(r["payload"])
            seen.add(r["family"])
            row = dict(
                id=r["id"],
                at=r["at"],
                name=unseal(r["name"]),
                phone=None if data.get("simulation") else r["number"],
                **teacher_summary(data),
            )
            if data.get("simulation"):
                row["simulated"] = True
            rows.append(row)
    return dict(rows=rows, people=len(seen))


@app.post(API + "history")
def history(req: Request, d: dict):
    staff = teacher_view(d)
    ident, info = who(req, "teacher" if staff else "parent")
    scope = listing_scope(d)
    if scope:
        rate(req, "record-list", 240)
        return listed_records(ident, scope, d.get("code"))
    if not staff:
        require_role_view(req)
    field = "o.id"
    val = ident
    if staff:
        rate(req, "search", 150)
        number = phone_number(d.get("phone"))
        val = phone(number)
        field = "o.phone"
        audit(ident, "search", val)
    with db() as c:
        rows = c.execute(
            "SELECT r.id,r.at,o.name,r.payload FROM records r JOIN owners o ON r.owner=o.id WHERE "
            + field
            + "=? ORDER BY r.at DESC,r.rowid DESC",
            (val,),
        ).fetchall()
    return {
        "name": info["name"],
        **(
            {}
            if staff
            else {
                "latest": cards(unseal(rows[0][3])["result"]["types"]) if rows else []
            }
        ),
        "rows": [
            {
                "id": r[0],
                "at": r[1],
                "name": unseal(r[2]),
                **(
                    dict(phone=number, **teacher_summary(unseal(r[3])))
                    if staff
                    else {"roles": names(unseal(r[3])["result"]["types"])}
                ),
            }
            for r in rows
        ],
    }


@app.post(API + "read")
def read(req: Request, d: dict):
    staff = teacher_view(d)
    whoid, info = who(req, "teacher" if staff else "parent")
    scope = listing_scope(d)
    preview = d.get("preview") is True
    viewing = "view" in d
    thumb = d.get("thumbnail") is True
    if "thumbnail" in d:
        need(thumb and viewing and d["view"] == 1, "请从材料列表查看。")
    family_preview = d.get("familyPreview") is True
    if family_preview:
        check(staff and not preview and not viewing, 403, "请从教师列表打开家长视图。")
    if viewing:
        check(staff and d.get("file") and not preview, 403, "请重新选择材料。")
        if thumb:
            rate(req, "thumbnail", 2400, subject=whoid)
        else:
            rate(req, "preview", 300)
    if preview:
        check(staff and d.get("file"), 403, "请重新选择报告。")
        rate(req, "preview", 300)
    need(
        type(d.get("id")) is str and type(d.get("file", "")) is str, "请检查记录编号。"
    )
    with db() as c:
        sql = "SELECT o.phone,o.name,r.* FROM records r JOIN owners o ON r.owner=o.id WHERE r.id=?"
        params = (d["id"],)
        if scope:
            window, args = record_window(scope, d.get("code"))
            sql += " AND r.rowid IN (" + window + ")"
            params += args
        row = c.execute(sql, params).fetchone()
        if scope:
            allowed = row is not None
        elif staff:
            allowed = row and row["phone"] == phone(d.get("phone"))
        else:
            allowed = row and row["owner"] == whoid
        check(allowed, 404, "未找到该记录。")
        r = unseal(row["payload"])
        if r.get("simulation") or row["owner"].startswith("survey-v5:"):
            check(staff, 404, "未找到该记录。")
        if staff:
            r.pop("_origin", None)
            audit(whoid, "read", row["id"])
            if family_preview:
                family = family_record(r)
                if not d.get("file"):
                    return dict(**family, familyPreview=True, id=row["id"],
                                at=row["at"], name=unseal(row["name"]))
                check(any(f["id"] == d["file"] for f in family["files"]), 404, "未找到附件。")
        elif not on_origin(req, c, whoid, r):
            check(not d.get("file"), 404, "未找到附件。")
            require_role_view(req, saved=True)
            # No identity details, diagnoses, file references, or internal reasoning.
            a = r["answers"]
            return dict(
                id=row["id"],
                at=row["at"],
                name=info["name"],
                scaleOnly=True,
                answers={k: a[k] for k in ("scale", "scores", "detail") if k in a},
                roles=cards(r["result"]["types"]),
                files=[],
            )
        if d.get("file"):
            f = c.execute(
                "SELECT data,info FROM docs WHERE entry=? AND owner=? AND id=?",
                (row["id"], row["owner"], d["file"]),
            ).fetchone()
            check(f, 404, "未找到附件。")
            if viewing:
                info = unseal(f["info"])
                rendition = info.pop("_preview", None)
                check(
                    r.get("archive")
                    and info.get("view")
                    and info.get("id") == d["file"]
                    and info in r["files"],
                    404,
                    "未找到材料。",
                )
                page = d["view"]
                need(type(page) is int and 1 <= page <= info["pages"], "请核对页码。")
                audit(whoid, "preview", d["file"])
                raw = (
                    base64.b64decode(rendition, validate=True)
                    if rendition
                    else BOX.decrypt(f["data"])
                )
                if thumb or info["view"] == "pdf":
                    kind = "thumbnail" if thumb else f"page-{page}"
                    raw = base64.b64decode(
                        process(raw, info["view"], kind, False)["image"],
                        validate=True,
                    )
                return Response(raw, media_type="application/octet-stream")
            if preview:
                check(not r.get("archive"), 404, "请使用原件预览。")
                info = unseal(f["info"])
                check(info["kind"] == "report", 404, "未找到报告。")
                audit(whoid, "preview", d["file"])
                return process(
                    BOX.decrypt(f["data"]),
                    info["name"].rsplit(".", 1)[-1].lower(),
                    "preview",
                    False,
                )
            if staff:
                audit(whoid, "file", d["file"])
            return Response(
                BOX.decrypt(f[0]),
                media_type="application/octet-stream",
                headers={
                    "Content-Disposition": "attachment; filename*=UTF-8''"
                    + quote(unseal(f[1])["name"], safe="")
                },
            )
        if not staff:
            require_role_view(req, saved=True)
            r = family_record(r)
        return dict(**r, at=row["at"], name=unseal(row["name"]), id=row["id"])


@app.post(API + "remove")
def remove(req: Request, d: dict):
    sub, _ = who(req)
    need(type(d.get("id")) is str, "请检查记录编号。")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        record = c.execute(
            "SELECT payload FROM records WHERE id=? AND owner=?", (d["id"], sub)
        ).fetchone()
        check(
            record and on_origin(req, c, sub, unseal(record[0])), 404, "未找到该记录。"
        )
        c.execute("DELETE FROM docs WHERE entry=? AND owner=?", (d["id"], sub))
        c.execute("DELETE FROM records WHERE id=? AND owner=?", (d["id"], sub))
    return {}
