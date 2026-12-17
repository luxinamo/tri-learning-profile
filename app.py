import asyncio
import base64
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
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote
from uuid import UUID

import httpx
from cryptography.fernet import Fernet
from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response

from advice import QA, artwork, credential, inspect_evidence, recommend
from roles import ROLES, cards, names
from rules import ROOT, classify, need, validate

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
    CREATE INDEX IF NOT EXISTS search_phone ON owners(phone);
    CREATE TABLE IF NOT EXISTS devices(token TEXT, owner TEXT, expires INTEGER, PRIMARY KEY(token,owner));
    CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, role TEXT, subject TEXT, info BLOB, expires INTEGER);
    CREATE TABLE IF NOT EXISTS transfers(token TEXT PRIMARY KEY, owner TEXT, expires INTEGER);
    CREATE TABLE IF NOT EXISTS docs(id TEXT PRIMARY KEY, owner TEXT, entry TEXT, at INTEGER, size INTEGER, info BLOB, data BLOB);
    CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY, owner TEXT, at INTEGER, payload BLOB);
    CREATE INDEX IF NOT EXISTS history ON records(owner);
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
            "DELETE FROM owners WHERE id NOT IN (SELECT owner FROM devices UNION SELECT owner FROM records UNION SELECT owner FROM docs)"
        )


clean()


def rate(req, kind, max_n, span=3600):
    bucket = digest(
        kind
        + ":"
        + (req.headers.get("x-profile-ip") or req.client.host)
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
    resp.headers.update(
        {
            "Cache-Control": "private,no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "X-Robots-Tag": "noindex, nofollow",
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; connect-src 'self'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'",
        }
    )
    return resp


def put(resp, k, v, ttl):
    resp.set_cookie(
        k, v, max_age=ttl, path=BASE, httponly=True, secure=secure, samesite="strict"
    )


def session(req, resp, role, sub, info):
    key = "lp_" + role
    tok = uid()
    ttl = 12 * 3600 if role == "parent" else 3600
    with db() as c:
        c.execute(
            "DELETE FROM sessions WHERE token=?", (digest(req.cookies.get(key, "")),)
        )
        c.execute(
            "INSERT INTO sessions VALUES(?,?,?,?,?)",
            (digest(tok), role, sub, seal(info), stamp() + ttl),
        )
    put(resp, key, tok, ttl)
    resp.headers["X-Profile-Context"] = digest("context:" + tok)


BROWSER_HELP = "请在这个浏览器里用本人账号登录学生库，再回到这里重试。"
LOCAL_BROWSER_HELP = (
    "请用原来已登记的浏览器登录学生库，再回来重试。新设备请联系管理员。"
)
TEACHER_HELP = (
    "未能确认教师身份。请核对姓名或改用登记邮箱。仍无法登录，请联系管理员核对账号。"
)
VERIFY_DOWN = "教师登录服务暂时不可用，请稍后重试。"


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
        and str(t.get("epoch", "")).strip()
        and t.get("epoch") is not None,
        403,
        TEACHER_HELP,
    )
    return str(ident)


def verify_teacher(req, login):
    browser = req.cookies.get("pie_web_browser", "")
    browser_help = LOCAL_BROWSER_HELP if login == "lux" else BROWSER_HELP
    check(browser, 403, browser_help)
    try:
        token = credential("PROFILE_TEACHER_VERIFY_TOKEN_FILE", "teacher-verify-token")
        resp = httpx.post(
            os.environ["PROFILE_TEACHER_VERIFY_URL"],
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
                if code == "teacher_forbidden":
                    raise HTTPException(403, TEACHER_HELP)
            elif code == "teacher_email_ambiguous":
                raise HTTPException(409, "这个邮箱对应多个账号，请联系管理员核对邮箱。")
            elif code == "teacher_login_ambiguous":
                raise HTTPException(409, "有同名教师，请改用本人登记的邮箱登录。")
        # Only the adapter can send this 401/404. Neither is a teacher denial.
        if resp.status_code != 200:
            raise HTTPException(503, VERIFY_DOWN)
        t = resp.json()["teacher"]
        return teacher_subject(login, t), dict(
            login=login, name=t["name"], epoch=str(t["epoch"]), browser=digest(browser)
        )
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, VERIFY_DOWN)


def who(req, role="parent"):
    k = digest(req.cookies.get("lp_" + role, ""))
    with db() as c:
        row = c.execute(
            "SELECT * FROM sessions WHERE token=? AND role=? AND expires>?",
            (k, role, stamp()),
        ).fetchone()
    check(row, 401, "登录已过期，请重新登录。")
    ctx = req.headers.get("x-profile-context")
    if ctx is not None:
        check(
            ctx == digest("context:" + req.cookies.get("lp_" + role, "")),
            401,
            "此浏览器的登录已改变，请重新登录。",
        )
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
    return row["subject"], info


def phone(x):
    n = re.sub(r"[\s-]", "", str(x or ""))
    need(re.fullmatch("1[3-9][0-9]{9}", n), "请填写 11 位手机号。")
    return digest("tel:" + n)


@app.get(BASE + "health")
def health():
    return {"ok": True, "release": os.getenv("PROFILE_VERSION", "local")[:16]}


@app.get(BASE)
@app.get(BASE + "teacher/")
def front():
    return FileResponse(ROOT / "static/index.html")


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
    number = demo_number(d.get("phone"))
    if number:
        return demo_login(req, number, nickname, d.get("transfer"))
    no = phone(d.get("phone"))
    family = digest(no + "|" + nickname.casefold())
    device = req.cookies.get("lp_device") or uid()
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        takeover = d.get("transfer")
        if takeover:
            need(type(takeover) is str, "链接无效。")
            row = c.execute(
                "SELECT owner FROM transfers JOIN owners ON owners.id=owner WHERE token=? AND family=? AND expires>?",
                (digest(str(takeover)), family, stamp()),
            ).fetchone()
            check(row, 403, "链接已失效或信息不匹配，请从原设备重新生成。")
            c.execute("DELETE FROM transfers WHERE token=?", (digest(takeover),))
        else:
            row = c.execute(
                "SELECT owner FROM devices JOIN owners ON owner=id WHERE family=? AND token=? AND expires>? ORDER BY expires DESC LIMIT 1",
                (family, digest(device), stamp()),
            ).fetchone()
        sub = row[0] if row else uid()
        if not row:
            c.execute(
                "INSERT INTO owners VALUES(?,?,?,?)", (sub, no, family, seal(nickname))
            )
        c.execute(
            "DELETE FROM devices WHERE token=? AND owner IN (SELECT id FROM owners WHERE family=?)",
            (digest(device), family),
        )
        c.execute(
            "INSERT INTO devices VALUES(?,?,?)",
            (digest(device), sub, stamp() + 31536000),
        )
    res = JSONResponse({"name": nickname})
    put(res, "lp_device", device, 31536000)
    session(req, res, "parent", sub, {"name": nickname})
    return res


@app.post(API + "teacher")
def teacher(req: Request, d: dict):
    rate(req, "teacher", 30, 600)
    need(isinstance(d.get("login"), str), "请输入教师姓名或邮箱。")
    name = d["login"].strip()
    need(1 <= len(name) <= 254, "请输入教师姓名或邮箱。")
    ident, info = verify_teacher(req, name)
    resp = JSONResponse(
        {"name": info["name"], "roleNames": {k: v[0] for k, v in ROLES.items()}}
    )
    session(req, resp, "teacher", ident, info)
    audit(ident, "login", ident)
    return resp


@app.post(API + "qna")
def teacher_qna(req: Request):
    teacher_id, _ = who(req, "teacher")
    audit(teacher_id, "qna", "library")
    return QA


@app.post(API + "exit")
def exit_account(req: Request, d: dict):
    key = (
        "lp_teacher"
        if d.get("teacher")
        else "lp_demo"
        if d.get("demo") is True
        else "lp_parent"
    )
    if key == "lp_demo":
        who(req, "demo")
    resp = JSONResponse({})
    with db() as c:
        c.execute(
            "DELETE FROM sessions WHERE token=?", (digest(req.cookies.get(key, "")),)
        )
        if d.get("forget") and key == "lp_parent":
            c.execute(
                "DELETE FROM devices WHERE token=?",
                (digest(req.cookies.get("lp_device", "")),),
            )
            resp.delete_cookie("lp_device", path=BASE)
    resp.delete_cookie(key, path=BASE)
    return resp


@app.post(API + "transfer")
def transfer(req: Request):
    sub, _ = who(req)
    token = uid()
    with db() as c:
        c.execute("DELETE FROM transfers WHERE owner=?", (sub,))
        c.execute(
            "INSERT INTO transfers VALUES(?,?,?)", (digest(token), sub, stamp() + 600)
        )
    return {"url": ORIGIN + BASE + "#restore=" + token}


def process(data, ext, kind, consent):
    if not pool.acquire(timeout=3):
        raise HTTPException(503, "正在处理其他材料，请稍后重试。")
    try:
        env = {
            "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
            "LANG": "C.UTF-8",
            "OMP_THREAD_LIMIT": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        p = subprocess.run(
            [sys.executable, str(ROOT / "extract.py"), ext, kind],
            input=data,
            capture_output=True,
            env=env,
            timeout=75,
            cwd=ROOT,
        )
        need(
            p.returncode == 0,
            "无法读取这份文件。请检查格式、页数、压缩包内容或密码后重试。",
        )
        files = json.loads(p.stdout)
        if kind == "art":
            need(len(files) == 1, "一份作品请单独上传。")
            return [artwork(files[0]["picture"]) if consent else {}]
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
    parts = process(data, ext, kind, consent)
    fid = uid()
    meta = dict(
        id=fid,
        name=name,
        kind=kind,
        size=len(data),
        parts=parts,
        imageConsent=bool(kind == "art" and consent),
    )
    with db() as c:
        c.execute(
            "INSERT INTO docs VALUES(?,?,?,?,?,?,?)",
            (fid, sub, None, stamp(), len(data), seal(meta), BOX.encrypt(data)),
        )
    # The family confirms transcription, never the artwork analysis.
    if kind == "art":
        return {**meta, "parts": []}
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
        c.execute(
            "DELETE FROM docs WHERE id=? AND owner=? AND entry IS NULL",
            (d.get("id"), sub),
        )
    return {}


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
        for fid in ids:
            f = c.execute(
                "SELECT info FROM docs WHERE owner=? AND id=? AND entry IS NULL",
                (sub, fid),
            ).fetchone()
            need(f, "附件已失效，请重新上传。")
            meta = unseal(f[0])
            files.append(meta)
            if meta["kind"] == "report":
                for i, p in enumerate(meta["parts"]):
                    if fid + ":" + str(i) in checked and (p["flags"] or p["indices"]):
                        reports.append(p)
            elif ans.get("imageConsent"):
                works.extend(w for w in meta["parts"] if w)
    need(sum(f["size"] for f in files) <= 64 * MB, "每次评测的附件总计不可超过 64 MB。")
    need(sum(f["kind"] == "art" for f in files) <= 1, "请只选一件作品。")
    model = inspect_evidence(ans, reports, works)
    result = classify(ans, reports, works, model=model)
    if sum(len(f["parts"]) for f in files if f["kind"] == "report") > len(reports):
        result["flags"].append(
            "有报告未识别或未确认，已保留给老师查看，未用于自动分析。"
        )
    recommend(ans, result, reports, works)
    payload = {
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


def today_view(d):
    if d.get("today") is not True:
        return False
    check(d.get("teacher") is True, 403, "请登录教师查询站。")
    need(not d.get("phone") and not d.get("demo"), "请重新选择查询范围。")
    return True


def todays_records(ident):
    start, end = shanghai_day()
    audit(ident, "today", str(start))
    seen = set()
    rows = []
    with db() as c:
        for r in c.execute(
            "SELECT r.id,r.at,o.name,r.payload,o.family FROM records r "
            "JOIN owners o ON r.owner=o.id WHERE r.at>=? AND r.at<? "
            "ORDER BY r.at DESC,r.rowid DESC",
            (start, end),
        ):
            seen.add(r["family"])
            rows.append(dict(id=r["id"], at=r["at"], name=unseal(r["name"]),
                             types=unseal(r["payload"])["result"]["types"]))
    return dict(rows=rows, people=len(seen))


@app.post(API + "history")
def history(req: Request, d: dict):
    staff = d.get("teacher") is True
    ident, info, demo = record_owner(req, d)
    if today_view(d):
        rate(req, "today", 240)
        return todays_records(ident)
    if not staff:
        require_role_view(req)
    if demo:
        rec = demo["record"]
        return {
            "name": info.get("name", rec["name"]),
            **({} if staff else {"latest": cards(rec["result"]["types"])}),
            "rows": [
                {
                    **{k: rec[k] for k in ("id", "name", "at")},
                    **(
                        {"types": rec["result"]["types"]}
                        if staff
                        else {"roles": names(rec["result"]["types"])}
                    ),
                    "demo": True,
                }
            ],
        }
    field = "o.id"
    val = ident
    if staff:
        rate(req, "search", 150)
        val = phone(d.get("phone"))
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
                    {"types": unseal(r[3])["result"]["types"]}
                    if staff
                    else {"roles": names(unseal(r[3])["result"]["types"])}
                ),
            }
            for r in rows
        ],
    }


@app.post(API + "read")
def read(req: Request, d: dict):
    staff = d.get("teacher") is True
    whoid, _, demo = record_owner(req, d)
    today = today_view(d)
    preview = d.get("preview") is True
    if preview:
        check(staff and not demo and d.get("file"), 403, "请重新选择报告。")
        rate(req, "preview", 300)
    need(
        type(d.get("id")) is str and type(d.get("file", "")) is str, "请检查记录编号。"
    )
    if demo:
        if not staff and not d.get("file") and demo["record"]["id"] == d["id"]:
            require_role_view(req)
        return demo_read(demo, d)
    with db() as c:
        row = c.execute(
            "SELECT o.phone,o.name,r.* FROM records r JOIN owners o ON r.owner=o.id WHERE r.id=?",
            (d.get("id"),),
        ).fetchone()
        if today:
            start, end = shanghai_day()
            allowed = row and start <= row["at"] < end
        elif staff:
            allowed = row and row["phone"] == phone(d.get("phone"))
        else:
            allowed = row and row["owner"] == whoid
        check(allowed, 404, "未找到该记录。")
        r = unseal(row["payload"])
        if staff:
            audit(whoid, "read", row["id"])
        if d.get("file"):
            f = c.execute(
                "SELECT data,info FROM docs WHERE entry=? AND owner=? AND id=?",
                (row["id"], row["owner"], d["file"]),
            ).fetchone()
            check(f, 404, "未找到附件。")
            if preview:
                info = unseal(f["info"])
                check(info["kind"] == "report", 404, "未找到报告。")
                audit(whoid, "preview", d["file"])
                return process(BOX.decrypt(f["data"]), info["name"].rsplit(".", 1)[-1].lower(), "preview", False)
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
        c.execute("DELETE FROM docs WHERE entry=? AND owner=?", (d["id"], sub))
        c.execute("DELETE FROM records WHERE id=? AND owner=?", (d["id"], sub))
    return {}


# Reserved numbers never enter the real family/device lookup, including on errors.
def demo_number(raw):
    n = re.sub(r"[\s-]", "", str(raw or ""))
    return n if re.fullmatch(r"100000000(?:0[1-9]|1[0-2])", n) else None


LEGACY_ITEMS = {
    "mood": "情绪",
    "calc": "数学",
    "write": "写字",
    "read": "漏读",
    "express": "表达",
    "listen": "听后",
    "focus": "分心",
    "forget": "遗忘",
    "resist": "对立",
}


def check_replay(rec):
    """A demo is a replay of one legacy form, with no label quota or imputation."""
    a, origin = rec["answers"], rec["origin"]
    validate(a)
    legacy = origin["legacy"]
    need(set(legacy) == set(LEGACY_ITEMS), "原表项目不完整")
    need(
        all(type(n) is int and a["scores"][k] == n for k, n in legacy.items()),
        "原表评分不一致",
    )
    need(
        all(n is None for k, n in a["scores"].items() if k not in legacy),
        "旧表没有该项评分",
    )
    need(
        not a.get("ai") and not a.get("imageConsent") and not rec["works"],
        "请核对演示材料",
    )
    reports = [
        p
        for f in rec["files"]
        if f["kind"] == "report"
        for p in f["parts"]
        if p.get("indices") or p.get("flags")
    ]
    need(reports == rec["verifiedReports"], "分项与确认的材料不一致")
    actual = classify(a, reports)
    expected = rec["result"]
    need(
        all(expected[k] == v for k, v in actual.items() if k != "flags"),
        "演示结果与答卷不一致",
    )
    need(expected["flags"][: len(actual["flags"])] == actual["flags"], "缺少观察提示")
    return actual["types"]


@lru_cache(maxsize=1)
def load_demos(path, version):
    # Immutable, read-only snapshot. The browser only receives explicit projections.
    rows = json.loads(Path(path).read_bytes())
    assert_valid = (
        isinstance(rows, list)
        and len(rows) == 12
        and {r["phone"] for r in rows} == {str(10000000001 + i) for i in range(12)}
        and len({r["nickname"].casefold() for r in rows}) == 12
        and len({r["record"]["id"] for r in rows}) == 12
    )
    if not assert_valid:
        raise ValueError
    for row in rows:
        rec = row["record"]
        directions = check_replay(rec)
        if "teacherOriginal" in row:
            from datetime import date

            dates = row["teacherOriginal"]
            need(
                type(dates) is dict
                and set(dates) == {"registered", "original"}
                and dates["registered"]
                and all(
                    type(v) is str and date.fromisoformat(v).isoformat() == v
                    for v in dates.values()
                    if v is not None
                )
                and not rec["answers"].get("dob"),
                "请核对演示日期来源",
            )
        fs = rec["files"]
        if not (
            row["nickname"].startswith(rec["name"])
            and 12 <= len(row["nickname"]) <= 28
            and row["group"] == (directions[0] if directions else "待补充观察")
            and sum(f["kind"] == "art" for f in fs) == 1
            and all(f["kind"] in ("art", "report") for f in fs)
            and all(f["name"].lower().endswith((".jpg", ".jpeg", ".webp", ".png")) for f in fs)
            and all(f["kind"] != "art" or not f.get("teacherOnly") for f in fs)
            and len(fs) == len(row["attachments"])
            and {f["id"] for f in fs} == set(row["attachments"])
        ):
            raise ValueError
    return {r["phone"]: r for r in rows}


def demo_store():
    path = Path(
        os.getenv("PROFILE_EXAMPLES", ROOT / "data" / "demos" / "profiles.json")
    )
    try:
        stat = path.stat()
        return load_demos(path, (stat.st_ino, stat.st_size, stat.st_mtime_ns))
    except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError):
        raise HTTPException(503, "演示记录暂时不可用，请稍后重试。") from None


def demo_identity(row):
    return digest("demo:" + row["record"]["id"] + ":" + row["nickname"])


def demo_login(req, number, nickname, transfer):
    row = demo_store()[number]
    check(
        not transfer
        and hmac.compare_digest(nickname.encode(), row["nickname"].encode()),
        403,
        "演示手机号和昵称不匹配，请复制完整昵称。",
    )
    resp = JSONResponse({"name": row["record"]["name"], "demo": True})
    session(req, resp, "demo", demo_identity(row), {"number": number})
    return resp


def record_owner(req, d):
    staff = d.get("teacher") is True
    if staff:
        ident, info = who(req, "teacher")
        number = demo_number(d.get("phone"))
        if number:
            rate(req, "demo-read", 600)
            audit(ident, "demo-access", number)
            return ident, info, demo_store()[number]
        return ident, info, None
    if d.get("demo") is True:
        ident, info = who(req, "demo")
        row = demo_store()[info["number"]]
        check(ident == demo_identity(row), 401, "演示用户已更新，请重新登录。")
        return ident, info, row
    ident, info = who(req, "parent")
    return ident, info, None


def demo_read(row, d):
    rec = row["record"]
    check(rec["id"] == d.get("id"), 404, "未找到该记录。")
    if d.get("file"):
        f = next((x for x in rec["files"] if x["id"] == d["file"]), None)
        check(f and (not f.get("teacherOnly") or d.get("teacher") is True), 404, "未找到附件。")
        content = base64.b64decode(row["attachments"][f["id"]], validate=True)
        check(len(content) == f["size"], 503, "附件不完整，请联系管理员。")
        return Response(
            content,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''"
                + quote(f["name"], safe="")
            },
        )
    if d.get("teacher") is not True:
        origin = rec["origin"]
        return {
            **family_record(rec),
            **{k: rec[k] for k in ("id", "name", "at")},
            "demo": True,
            "origin": {k: origin[k] for k in ("fields", "mapped") if k in origin},
        }
    return {
        **(
            {"teacherOriginal": row["teacherOriginal"]}
            if "teacherOriginal" in row
            else {}
        ),
        **{
            k: rec[k]
            for k in (
                "id",
                "at",
                "name",
                "origin",
                "answers",
                "files",
                "works",
                "verifiedReports",
            )
        },
        "demo": True,
        "result": rec["result"],
    }


@app.post(API + "examples")
def demos(req: Request):
    ident, _ = who(req, "teacher")
    audit(ident, "examples", "training")
    return [
        dict(
            phone=n,
            nickname=r["nickname"],
            group=r["group"],
            types=r["record"]["result"]["types"],
            name=r["record"]["name"],
            id=r["record"]["id"],
            count=len(r["record"]["files"]),
        )
        for n, r in sorted(demo_store().items())
    ]
