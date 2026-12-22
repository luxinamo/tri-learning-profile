import asyncio
import base64
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import ipaddress
import logging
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
import weakref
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

from advice import artwork, credential, recommend
from auth_bridge import (
    auth_mode,
    builtin_login_allowed,
    embed_cross_site_cookie,
    embed_origins,
    sso_enabled,
    verify_bearer_token,
    verify_sso_ticket,
)
from chat_ai import (
    FAQ_RETENTION_DAYS,
    FAQ_RETRY_COOLDOWN_SEC,
    FAQ_WINDOW_DAYS,
    MAX_MESSAGE_CHARS,
    MIN_FAQ_QUESTIONS,
    NICKNAME_PROMPT_REPLY,
    QUICK_QUESTIONS_GENERAL,
    QUICK_QUESTIONS_STUDENT,
    ask_profile_assistant,
    current_week_key,
    extract_china_phone,
    is_refusal_reply,
    looks_like_nickname_student_query,
    mask_phone,
    normalize_chat_images,
    sanitize_question_for_faq,
    summarize_weekly_faqs,
)
from engine_api import build_engine_router, engine_token, plain_result_view
from evidence import resolve_twice_pair
from integration_api import (
    emit_webhook,
    extract_ai_safe_external_context,
    integration_allow_phone,
    integration_token,
    validate_external_context_payload,
    validate_external_id,
)
from roles import (
    ROLES,
    ROLE_EDIT_ORIGINALS,
    cards,
    guide,
    names,
    order_types_for_display,
    parent_cards,
    parent_cta,
    parent_names,
)
from rules import FORM, ROOT, classify, need, validate, valid_minutes
from speech_guard import permits_script
from speech_gen import (
    PARA_INDEX,
    SCRIPT_VERSION,
    catalog_view,
    evaluate_student_script,
    hydrate_script,
    type_script_view,
)
from strategy import diagnosis_labels

BASE = "/learning-profile/"
API = BASE + "api/"
INTEGRATION_API = BASE + "integration/v1/"
ENGINE_API = BASE + "engine/v1/"
HOME = Path(os.getenv("PROFILE_DATA", "/var/lib/tri-learning-profile"))
KEY = BOX = None
PARENT_TTL = 7 * 86400
logger = logging.getLogger(__name__)
ORIGIN = os.getenv("PROFILE_ORIGIN", "https://tri.havingstar.com")
secure = ORIGIN.startswith("https:")


async def maintenance():
    while True:
        await asyncio.sleep(900)
        try:
            await asyncio.to_thread(clean)
        except Exception:
            logger.exception("评测站定期清理失败，下个周期继续")
        try:
            await asyncio.to_thread(refresh_weekly_chat_faqs)
        except Exception:
            logger.exception("分型助手每周常见问题聚合失败，下个周期继续")


def teacher_client():
    return httpx.Client(timeout=7, trust_env=False)


@asynccontextmanager
async def lifespan(app):
    os.umask(0o077)
    initialize()
    with teacher_client() as client, ThreadPoolExecutor(max_workers=8) as workers:
        app.state.teacher_client = client
        app.state.art_workers = workers
        task = asyncio.create_task(maintenance())
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            del app.state.teacher_client, app.state.art_workers


app = FastAPI(lifespan=lifespan, openapi_url=None, docs_url=None, redoc_url=None)
pool = threading.BoundedSemaphore(2)
preview_pool = threading.BoundedSemaphore(2)
script_pool = threading.BoundedSemaphore(4)
script_locks_guard = threading.Lock()


class _RecordLock:
    def __init__(self):
        self._lock = threading.Lock()

    def __enter__(self):
        self._lock.acquire()
        return self

    def __exit__(self, *args):
        self._lock.release()


script_locks: weakref.WeakValueDictionary[str, _RecordLock] = weakref.WeakValueDictionary()
MB = 1024**2


def script_lock(record_id):
    with script_locks_guard:
        lock = script_locks.get(record_id)
        if lock is None:
            lock = _RecordLock()
            script_locks[record_id] = lock
        return lock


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
    con.execute("PRAGMA secure_delete=ON")
    try:
        with con:
            yield con
    finally:
        con.close()


def initialize():
    global KEY, BOX
    KEY = credential("PROFILE_KEY_FILE", "profile-key").encode()
    BOX = Fernet(KEY)
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    with db() as c:
        c.executescript("""
    PRAGMA journal_mode=WAL;
    PRAGMA secure_delete=ON;
    CREATE TABLE IF NOT EXISTS owners(id TEXT PRIMARY KEY, phone TEXT, family TEXT, name BLOB);
    CREATE TABLE IF NOT EXISTS contacts(lookup TEXT PRIMARY KEY, number BLOB NOT NULL);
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
    CREATE TABLE IF NOT EXISTS scripts(record_id TEXT PRIMARY KEY, version TEXT NOT NULL, at INTEGER NOT NULL, payload BLOB NOT NULL);
    CREATE TABLE IF NOT EXISTS speech_votes(para_id TEXT NOT NULL, teacher_id TEXT NOT NULL, vote INTEGER NOT NULL CHECK(vote IN (1, -1)), at INTEGER NOT NULL, PRIMARY KEY(para_id, teacher_id));
    CREATE INDEX IF NOT EXISTS speech_votes_para ON speech_votes(para_id);
    CREATE TABLE IF NOT EXISTS speech_copies(para_id TEXT NOT NULL, teacher_id TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0, at INTEGER NOT NULL, PRIMARY KEY(para_id, teacher_id));
    CREATE INDEX IF NOT EXISTS speech_copies_para ON speech_copies(para_id);
    CREATE TABLE IF NOT EXISTS speech_edits(para_id TEXT PRIMARY KEY, text TEXT NOT NULL, updated_by TEXT NOT NULL, at INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS engagement(owner TEXT PRIMARY KEY, active_seconds INTEGER NOT NULL DEFAULT 0, result_visits INTEGER NOT NULL DEFAULT 0, last_active_at INTEGER NOT NULL DEFAULT 0, last_visit_at INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS chat_questions(id INTEGER PRIMARY KEY AUTOINCREMENT, mode TEXT NOT NULL CHECK(mode IN ('general','student')), question TEXT NOT NULL, at INTEGER NOT NULL);
    CREATE INDEX IF NOT EXISTS chat_questions_mode_at ON chat_questions(mode, at);
    CREATE TABLE IF NOT EXISTS chat_faq_cache(mode TEXT PRIMARY KEY CHECK(mode IN ('general','student')), questions TEXT NOT NULL, updated_at INTEGER NOT NULL, week_key TEXT NOT NULL, source_count INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS sso_nonces(jti TEXT PRIMARY KEY, expires INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS sso_sessions(token TEXT PRIMARY KEY, sso_subject TEXT NOT NULL, expires INTEGER);
    CREATE INDEX IF NOT EXISTS sso_sessions_subject ON sso_sessions(sso_subject);
    CREATE TABLE IF NOT EXISTS external_links(external_child_id TEXT PRIMARY KEY, owner TEXT, external_family_id TEXT NOT NULL DEFAULT '', context BLOB, updated_at INTEGER NOT NULL, match_phone TEXT NOT NULL DEFAULT '', match_family TEXT NOT NULL DEFAULT '');
    CREATE INDEX IF NOT EXISTS external_links_owner ON external_links(owner);
    CREATE INDEX IF NOT EXISTS external_links_family ON external_links(external_family_id);
        """)
        ext_cols = {r[1] for r in c.execute("PRAGMA table_info(external_links)").fetchall()}
        if "match_phone" not in ext_cols:
            c.execute("ALTER TABLE external_links ADD COLUMN match_phone TEXT NOT NULL DEFAULT ''")
        if "match_family" not in ext_cols:
            c.execute("ALTER TABLE external_links ADD COLUMN match_family TEXT NOT NULL DEFAULT ''")
        c.execute("CREATE INDEX IF NOT EXISTS external_links_match ON external_links(match_family, match_phone)")
        c.execute("BEGIN IMMEDIATE")
        migrate_contacts(c)
        # The one-time grace period starts only for former unlimited family sessions.
        c.execute("UPDATE sessions SET expires=? WHERE role='parent' AND expires IS NULL",
                  (stamp() + PARENT_TTL,))
    _faq_last_fail.clear()
    clean()


def contact_number(lookup, stored):
    if stored is None:
        return None
    number = unseal(stored) if isinstance(stored, bytes) else stored
    if not (isinstance(number, str) and re.fullmatch(r"1[3-9][0-9]{9}", number)
            and hmac.compare_digest(phone(number), lookup)):
        raise ValueError("联系人校验失败")
    return number


def migrate_contacts(c):
    rows = c.execute(
        "SELECT lookup,number,EXISTS(SELECT 1 FROM owners WHERE phone=lookup) FROM contacts"
    ).fetchall()
    for key, stored, linked in rows:
        if not linked:
            raise ValueError("联系人无关联家庭")
        number = contact_number(key, stored)
        if isinstance(stored, bytes):
            continue
        c.execute("UPDATE contacts SET number=? WHERE lookup=?", (seal(number), key))
        migrated = c.execute("SELECT number FROM contacts WHERE lookup=?", (key,)).fetchone()[0]
        if not isinstance(migrated, bytes) or contact_number(key, migrated) != number:
            raise ValueError("联系人迁移校验失败")


def audit(who, op, target):
    with db() as c:
        c.execute(
            "INSERT INTO events VALUES(?,?,?,?)",
            (stamp(), digest(who), op, digest(target)),
        )


def clean():
    with db() as c:
        for table in ("sessions", "transfers", "devices", "limits", "sso_nonces"):
            c.execute("DELETE FROM " + table + " WHERE expires<=?", (stamp(),))
        c.execute("DELETE FROM sso_sessions WHERE token NOT IN (SELECT token FROM sessions)")
        c.execute("DELETE FROM docs WHERE entry IS NULL AND at<?", (stamp() - 86400,))
        c.execute("DELETE FROM events WHERE at<?", (stamp() - 180 * 86400,))
        c.execute("DELETE FROM scripts WHERE record_id NOT IN (SELECT id FROM records)")
        c.execute(
            "DELETE FROM owners WHERE id NOT IN (SELECT owner FROM devices UNION SELECT owner FROM records "
            "UNION SELECT owner FROM docs UNION SELECT subject FROM sessions WHERE role='parent' "
            "UNION SELECT owner FROM external_links WHERE owner IS NOT NULL)"
        )
        c.execute("DELETE FROM contacts WHERE NOT EXISTS (SELECT 1 FROM owners WHERE phone=contacts.lookup)")
        c.execute("DELETE FROM engagement WHERE owner NOT IN (SELECT id FROM owners)")
        c.execute("DELETE FROM chat_questions WHERE at<?", (stamp() - FAQ_RETENTION_DAYS * 86400,))


def client_address(req):
    peer = req.client.host if req.client else ""
    try:
        if ipaddress.ip_address(peer).is_loopback:
            return str(ipaddress.ip_address(req.headers.get("x-profile-ip", peer)))
    except ValueError:
        pass
    return peer


def rate(req, kind, max_n, span=3600, *, subject=None):
    bucket = digest(
        kind
        + ":"
        + (subject or client_address(req))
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
    s = str(exc).strip()
    return JSONResponse(
        {
            "detail": s
            if (s and len(s) <= 240 and "\n" not in s and re.search(r"[\u4e00-\u9fff]", s))
            else "请检查输入内容。"
        },
        422,
    )


@app.middleware("http")
async def guard(req, next_handler):
    path = req.url.path
    s2s = path.startswith(INTEGRATION_API) or path.startswith(ENGINE_API)
    if s2s:
        is_int = path.startswith(INTEGRATION_API)
        expected = integration_token() if is_int else engine_token()
        if not expected:
            resp = Response(status_code=404)
        elif not verify_bearer_token(req.headers.get("authorization"), expected):
            resp = JSONResponse(
                {"detail": "集成接口鉴权失败。" if is_int else "引擎接口鉴权失败。"},
                401,
            )
        elif req.method in ("POST", "PUT") and not req.headers.get("content-type", "").startswith("application/json"):
            resp = Response(status_code=415)
        elif req.method in ("POST", "PUT") and not req.headers.get("content-length", "").isdigit():
            resp = Response(status_code=411)
        elif (
            req.method in ("POST", "PUT")
            and int(req.headers["content-length"])
            > (
                34 * MB
                if path.startswith(ENGINE_API + "extract/")
                else 24 * MB
                if path == ENGINE_API + "chat"
                else 2 * MB
            )
        ):
            resp = Response(status_code=413)
        else:
            resp = await next_handler(req)
    else:
        if req.method not in ("GET", "HEAD") and (
            req.headers.get("origin") != ORIGIN or req.headers.get("x-profile") != "1"
        ):
            return Response(status_code=403)
        if (
            req.method == "POST"
            and req.headers.get("content-length", "").isdigit()
            and int(req.headers["content-length"])
            > (34 * MB if path == API + "file" else 24 * MB if path == API + "chat" else 64000)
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
    if not s2s:
        if resp.status_code < 400 and hasattr(req.state, "parent_session"):
            token, subject = req.state.parent_session
            if await asyncio.to_thread(renew_parent, token, subject, req.cookies.get("lp_device")):
                req.state.renew_login = ("lp_parent", token)
        if hasattr(req.state, "renew_login") and resp.status_code < 400:
            key, token = req.state.renew_login
            if key == "lp_parent":
                put(resp, key, token, PARENT_TTL)
                if req.cookies.get("lp_device"):
                    put(resp, "lp_device", req.cookies["lp_device"], 31536000)
            else:
                put(resp, key, token)
        if "lp_demo" in req.cookies:
            resp.delete_cookie("lp_demo", path=BASE)
    allowed_frames = embed_origins()
    frame_ancestors = ("'self' " + " ".join(allowed_frames)) if allowed_frames else "'none'"
    headers = {
        "Cache-Control": "private,no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "X-Robots-Tag": "noindex, nofollow",
        "Content-Security-Policy": (
            "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
            f"media-src blob:; connect-src 'self'; base-uri 'self'; frame-ancestors {frame_ancestors}; form-action 'self'"
        ),
    }
    if not allowed_frames:
        headers["X-Frame-Options"] = "DENY"
    if auth_mode() == "external":
        headers["X-Profile-Auth-Mode"] = "external"
    resp.headers.update(headers)
    return resp


def put(resp, k, v, ttl=None):
    # Persist across restarts. Browsers can cap retention or clear site data.
    same_site = "none" if (embed_cross_site_cookie() and secure) else "strict"
    resp.set_cookie(
        k, v, max_age=ttl, expires="Fri, 31 Dec 9999 23:59:59 GMT" if ttl is None else None,
        path=BASE,
        httponly=True, secure=secure, samesite=same_site,
    )


def session(req, resp, role, sub, info, *, ttl_override=None, sso_subject=None):
    key = "lp_" + role
    tok = uid()
    ttl = ttl_override if ttl_override is not None else (PARENT_TTL if role == "parent" else None)
    exp = stamp() + ttl if ttl else None
    old_hash = digest(req.cookies.get(key, ""))
    new_hash = digest(tok)
    with db() as c:
        c.execute("DELETE FROM sessions WHERE token=?", (old_hash,))
        c.execute("DELETE FROM sso_sessions WHERE token=?", (old_hash,))
        c.execute(
            "INSERT INTO sessions VALUES(?,?,?,?,?)",
            (new_hash, role, sub, seal(info), exp),
        )
        if sso_subject:
            c.execute(
                "INSERT OR REPLACE INTO sso_sessions(token, sso_subject, expires) VALUES(?,?,?)",
                (new_hash, sso_subject, exp),
            )
    put(resp, key, tok, ttl)
    resp.headers["X-Profile-Context"] = digest("context:" + tok)


BROWSER_COOKIE = "pie_web_browser"
BROWSER_VALUE = re.compile(r"[A-Za-z0-9_-]{43}")
BROWSER_HELP = "当前浏览器未通过验证。请重新登录，仍无法登录时请联系管理员。"
COOKIE_HELP = "浏览器没有保存登录信息。请允许本站使用 Cookie，刷新页面后重试。"
LOCAL_BROWSER_HELP = "请用原来登录过的浏览器。更换设备请联系管理员。"
TEACHER_HELP = "请核对姓名或邮箱。若填写无误，请联系管理员核对教师权限。"
BROWSER_LIMIT = "浏览器数量已达上限。请用原来登录过的浏览器，或联系管理员重置。"
VERIFY_DOWN = "教师登录服务暂时不可用，请稍后重试。"
LOCAL_ADMINS = frozenset({"admindandan"})
SPEECH_ADMIN_LOGINS = frozenset({"lux", "admindandan"})
DEFAULT_ADMIN_HASHES = {
    "admindandan": "pbkdf2_sha256:600000:94ba0d7c540121ad2363121bb19b09c0:a8dfe026f70ad07a243c2e2e72f0184a381bfe81c40cd067f052eb7ba1d90cf5",
}


def local_admin_hash_spec(login):
    env_val = os.getenv("PROFILE_ADMIN_PASSWORD_HASH", "").strip()
    if env_val:
        return env_val
    try:
        file_val = credential("PROFILE_ADMIN_PASSWORD_HASH_FILE", "admin-password-hash")
    except OSError:
        file_val = ""
    if file_val:
        return file_val.strip()
    return DEFAULT_ADMIN_HASHES.get(login, "")


def local_admin_hash_ver(login):
    return hashlib.sha256(local_admin_hash_spec(login).encode("utf-8")).hexdigest()[:16]


def verify_local_admin_password(login, password):
    spec = local_admin_hash_spec(login)
    if not spec or not isinstance(password, str):
        return False
    parts = spec.split(":")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iters = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected = bytes.fromhex(parts[3])
    except ValueError:
        return False
    if iters < 10000 or not salt or not expected:
        return False
    actual = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iters, dklen=len(expected)
    )
    return hmac.compare_digest(actual, expected)


def is_speech_admin(ident, info):
    if info.get("ssoAuth") is True:
        return bool(info.get("ssoAdmin") is True or "speeches:edit" in (info.get("permissions") or ()))
    extra = {
        x.strip().casefold()
        for x in os.getenv("PROFILE_ADMIN_LOGINS", "").split(",")
        if x.strip()
    }
    allowed = SPEECH_ADMIN_LOGINS | extra
    login_key = str(info.get("login") or "").strip().casefold()
    name_key = str(info.get("name") or "").strip().casefold()
    if ident.startswith("local:admin:") and info.get("localAdmin") is True:
        return login_key in allowed
    if ident.startswith("local:pie:") and login_key == "lux":
        return True
    return login_key in allowed or name_key in allowed


def has_teacher_permission(info, perm):
    if info.get("ssoAuth") is True:
        return perm in (info.get("permissions") or ())
    return True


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
        client = getattr(req.app.state, "teacher_client", None)
        post = client.post if client is not None else httpx.post
        resp = post(
            url,
            headers={"Authorization": "Bearer " + token},
            json={"login": login, "browser": browser},
            **({} if client is not None else {"timeout": 7, "trust_env": False}),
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


def renew_parent(token, subject, device):
    # Only a successful, authorised request can extend its own live session.
    now = stamp()
    with db() as c:
        active = c.execute(
            "UPDATE sessions SET expires=? WHERE token=? AND subject=? AND role='parent' "
            "AND (expires IS NULL OR expires>?)",
            (now + PARENT_TTL, digest(token), subject, now),
        ).rowcount
        if active and device:
            c.execute(
                "UPDATE devices SET expires=? WHERE token=? AND owner=? AND expires>?",
                (now + 31536000, digest(device), subject, now),
            )
    return bool(active)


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
    if role == "parent" and info.get("ssoAuth") is True:
        check(auth_mode() in ("external", "hybrid"), 403, "外部登录已停用，请重新登录。")
    if role == "teacher":
        if row["subject"].startswith("sso:") and info.get("ssoAuth") is True:
            check(
                auth_mode() in ("external", "hybrid")
                and "records:read" in (info.get("permissions") or ()),
                403,
                "权限已变化，请重新登录。",
            )
        elif row["subject"].startswith("local:admin:") and info.get("localAdmin") is True:
            admin_key = str(info.get("login") or "").strip().casefold()
            check(
                admin_key in LOCAL_ADMINS
                and row["subject"] == "local:admin:" + admin_key
                and info.get("hashVer") == local_admin_hash_ver(admin_key),
                403,
                "权限已变化，请重新登录。",
            )
        else:
            ident, actual = verify_teacher(req, info["login"])
            check(
                ident == row["subject"]
                and info["browser"] == actual["browser"]
                and info["epoch"] == actual["epoch"],
                403,
                "权限已变化，请重新登录。",
            )
    legacy = row["expires"] is not None
    if role == "parent":
        req.state.parent_session = (token, row["subject"])
    elif info.get("ssoAuth") is True:
        pass
    elif legacy or restoring:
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
    n = unicodedata.normalize("NFKC", str(x or ""))
    n = re.sub(r"[\s-]", "", n)
    if n.startswith("+86"):
        n = n[3:]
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


def clean_nickname(raw):
    need(isinstance(raw, str), "请填写孩子昵称。")
    nickname = unicodedata.normalize("NFKC", raw).strip()
    need(
        1 <= len(nickname) <= 28
        and nickname.isprintable()
        and not any(unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co") for ch in nickname),
        "请填写有效的孩子昵称，最多 28 个字。",
    )
    return nickname


def owner_has_verified_record(c, owner_id):
    for (blob,) in c.execute(
        "SELECT payload FROM records WHERE owner=? ORDER BY at DESC,rowid DESC LIMIT 5",
        (owner_id,),
    ):
        if not unseal(blob).get("_isolated"):
            return True
    return False


@app.post(API + "enter")
def login(req: Request, d: dict):
    check(builtin_login_allowed(), 403, "当前站点已切换为外部统一登录，请从所属平台进入。")
    rate(req, "login", 40, 600)
    nickname = clean_nickname(d.get("nickname"))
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
        phone_has_records = (
            c.execute(
                "SELECT 1 FROM records r JOIN owners o ON r.owner=o.id WHERE o.phone=? LIMIT 1",
                (no,),
            ).fetchone()
            is not None
        )
        owner_verified = bool(owners) and owner_has_verified_record(c, owners[0][0])
        verified_family = (not phone_has_records) or owner_verified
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
            (no, seal(number)),
        )
        c.execute(
            "UPDATE external_links SET owner=?, updated_at=? WHERE owner IS NULL AND match_family=? AND match_phone=?",
            (sub, stamp(), family, no),
        )
    info = {"name": nickname} if verified_family else {"name": nickname, "isolated": True}
    res = login_response("parent", info)
    put(res, "lp_device", device, 31536000)
    session(req, res, "parent", sub, info)
    return res


@app.post(API + "teacher")
def teacher(req: Request, d: dict):
    check(builtin_login_allowed(), 403, "当前站点已切换为外部统一登录，请从所属平台进入。")
    rate(req, "teacher", 30, 600)
    need(isinstance(d.get("login"), str), "请输入教师姓名或邮箱。")
    name = d["login"].strip()
    need(1 <= len(name) <= 254, "请输入教师姓名或邮箱。")
    need(name.isprintable() and not name.isdecimal(), "请输入教师姓名或邮箱。")
    admin_key = name.casefold()
    if admin_key in LOCAL_ADMINS:
        pwd = d.get("password")
        if not isinstance(pwd, str) or not pwd:
            return JSONResponse({"detail": "请输入管理员密码。", "needPassword": True}, 401)
        rate(req, "admin-login", 12, 600, subject=admin_key)
        if not verify_local_admin_password(admin_key, pwd):
            return JSONResponse({"detail": "密码错误，请重新输入。", "badPassword": True}, 403)
        ident = "local:admin:" + admin_key
        info = {
            "login": admin_key,
            "name": admin_key,
            "localAdmin": True,
            "hashVer": local_admin_hash_ver(admin_key),
        }
        resp = login_response("teacher", info, ident=ident)
        session(req, resp, "teacher", ident, info)
        audit(ident, "login", ident)
        return resp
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
    resp = login_response("teacher", info, ident=ident)
    session(req, resp, "teacher", ident, info)
    audit(ident, "login", ident)
    return resp


def login_response(role, info, ident=""):
    data = {"name": info["name"]}
    if role == "parent" and info.get("ssoAuth") is True:
        check(auth_mode() in ("external", "hybrid"), 403, "外部登录已停用，请重新登录。")
    if role == "teacher":
        data["roleNames"] = {k: v[0] for k, v in ROLES.items()}
        if is_speech_admin(ident, info):
            data["isAdmin"] = True
        if info.get("ssoAuth") is True:
            data["permissions"] = list(info.get("permissions") or ())
    return JSONResponse(data)


def load_external_context_by_owner(c, owner_id):
    row = c.execute(
        "SELECT external_child_id, external_family_id, context, updated_at "
        "FROM external_links WHERE owner=? ORDER BY updated_at DESC LIMIT 1",
        (owner_id,),
    ).fetchone()
    if not row:
        return None
    ctx = unseal(row["context"]) if row["context"] else {}
    return {
        "externalChildId": row["external_child_id"],
        "externalFamilyId": row["external_family_id"] or ctx.get("externalFamilyId") or "",
        "tags": list(ctx.get("tags") or ()),
        "displayFields": dict(ctx.get("displayFields") or {}),
        "aiFields": dict(ctx.get("aiFields") or {}),
        "updatedAt": int(row["updated_at"] or 0),
    }


def public_external_context(ext):
    if not ext:
        return None
    if not (ext.get("displayFields") or ext.get("tags") or ext.get("externalChildId")):
        return None
    return {
        "externalChildId": ext.get("externalChildId") or "",
        "externalFamilyId": ext.get("externalFamilyId") or "",
        "tags": ext.get("tags") or [],
        "displayFields": ext.get("displayFields") or {},
        "updatedAt": ext.get("updatedAt") or 0,
    }


def resolve_owner_by_external_child_id(c, ext_child_id):
    row = c.execute(
        "SELECT owner FROM external_links WHERE external_child_id=?",
        (ext_child_id,),
    ).fetchone()
    return row["owner"] if row and row["owner"] else None


def latest_record_id_for_owner(c, owner_id):
    if not owner_id:
        return None
    row = c.execute(
        "SELECT id FROM records WHERE owner=? ORDER BY at DESC, rowid DESC LIMIT 1",
        (owner_id,),
    ).fetchone()
    return row["id"] if row else None


@app.post(API + "sso/exchange")
def sso_exchange(req: Request, d: dict):
    check(sso_enabled(), 404, "Not Found")
    rate(req, "sso-exchange", 120, 600)
    raw_ticket = d.get("ticket")
    try:
        principal = verify_sso_ticket(raw_ticket)
    except ValueError as exc:
        raise HTTPException(401, str(exc)) from exc

    raw_expected = d.get("expectedActor") or d.get("expectedRole")
    if raw_expected is not None:
        exp_val = str(raw_expected).strip().lower()
        if exp_val == "teacher":
            exp_val = "staff"
        check(exp_val in ("parent", "staff"), 422, "expectedActor 参数无效。")
        check(principal.actor == exp_val, 403, "认证票据身份类型与当前页面不匹配。")

    now = stamp()
    nonce_key = digest("jti:" + principal.jti)
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("DELETE FROM sso_nonces WHERE expires<=?", (now,))
        inserted = c.execute(
            "INSERT OR IGNORE INTO sso_nonces(jti, expires) VALUES(?, ?)",
            (nonce_key, max(now + 60, principal.exp + 60)),
        ).rowcount
        check(inserted == 1, 401, "认证票据已使用，请从原系统重新进入。")

    if principal.actor == "staff":
        raw_ttl = os.getenv("PROFILE_SSO_SESSION_TTL", "43200").strip()
        try:
            ttl = max(300, min(86400 * 7, int(raw_ttl)))
        except ValueError:
            ttl = 43200
        info = {
            "name": principal.name,
            "login": principal.subject,
            "ssoAuth": True,
            "ssoSubject": principal.subject,
            "permissions": list(principal.permissions),
            "ssoAdmin": principal.is_admin,
            "issuer": principal.issuer,
        }
        latest_rid = None
        if principal.external_child_id:
            with db() as c:
                owner_id = resolve_owner_by_external_child_id(c, principal.external_child_id)
                latest_rid = latest_record_id_for_owner(c, owner_id)
        data = {
            "actor": "staff",
            "role": "teacher",
            "name": principal.name,
            "roleNames": {k: v[0] for k, v in ROLES.items()},
            "permissions": list(principal.permissions),
        }
        if principal.is_admin:
            data["isAdmin"] = True
        if principal.external_child_id:
            data["externalChildId"] = principal.external_child_id
        if latest_rid:
            data["latestRecordId"] = latest_rid
        resp = JSONResponse(data)
        session(req, resp, "teacher", principal.subject, info, ttl_override=ttl, sso_subject=principal.subject)
        audit(principal.subject, "sso_login", principal.subject)
        return resp

    # Parent SSO login
    nickname = clean_nickname(principal.name)
    raw_phone = phone_number(principal.phone) if principal.phone else None
    owner_phone_hash = (
        phone(raw_phone)
        if raw_phone
        else digest("sso-family:" + (principal.external_family_id or principal.subject))
    )
    family = digest(owner_phone_hash + "|" + nickname.casefold())
    device = req.cookies.get("lp_device") or uid()
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        sub = None
        actual_owner_phone = owner_phone_hash
        if principal.external_child_id:
            linked_owner = resolve_owner_by_external_child_id(c, principal.external_child_id)
            owner_row = (
                c.execute("SELECT id, phone FROM owners WHERE id=?", (linked_owner,)).fetchone()
                if linked_owner
                else None
            )
            if owner_row:
                sub = owner_row["id"]
                actual_owner_phone = owner_row["phone"]
        if not sub:
            existing = c.execute(
                "SELECT id, phone FROM owners WHERE family=? AND phone=? LIMIT 2",
                (family, owner_phone_hash),
            ).fetchall()
            check(len(existing) <= 1, 409, "有同名记录，请联系老师核对。")
            if existing:
                sub = existing[0]["id"]
                actual_owner_phone = existing[0]["phone"]
            else:
                sub = uid()
                actual_owner_phone = owner_phone_hash
                c.execute(
                    "INSERT INTO owners VALUES(?,?,?,?)",
                    (sub, owner_phone_hash, family, seal(nickname)),
                )
        if raw_phone and actual_owner_phone != owner_phone_hash:
            # Safely upgrade a synthetic phone-less SSO owner when a verified phone arrives later,
            # avoiding any orphan row in `contacts` that would break `migrate_contacts()`.
            prev_is_real = c.execute(
                "SELECT 1 FROM contacts WHERE lookup=?", (actual_owner_phone,)
            ).fetchone()
            conflict = c.execute(
                "SELECT 1 FROM owners WHERE family=? AND phone=? AND id<>? LIMIT 1",
                (family, owner_phone_hash, sub),
            ).fetchone()
            if not prev_is_real and not conflict:
                c.execute(
                    "UPDATE owners SET phone=?, family=? WHERE id=?",
                    (owner_phone_hash, family, sub),
                )
                actual_owner_phone = owner_phone_hash
        c.execute(
            "INSERT INTO devices(token, owner, expires) VALUES(?,?,?) "
            "ON CONFLICT(token, owner) DO UPDATE SET expires=excluded.expires",
            (digest(device), sub, now + 31536000),
        )
        if raw_phone and actual_owner_phone == owner_phone_hash:
            c.execute(
                "INSERT INTO contacts(lookup,number) VALUES(?,?) ON CONFLICT(lookup) DO NOTHING",
                (owner_phone_hash, seal(raw_phone)),
            )
        if principal.external_child_id:
            c.execute(
                "INSERT INTO external_links(external_child_id, owner, external_family_id, context, updated_at, match_phone, match_family) "
                "VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(external_child_id) DO UPDATE SET "
                "owner=excluded.owner, "
                "external_family_id=CASE WHEN excluded.external_family_id<>'' THEN excluded.external_family_id ELSE external_links.external_family_id END, "
                "updated_at=excluded.updated_at",
                (principal.external_child_id, sub, principal.external_family_id, None, now, "", ""),
            )
        elif raw_phone:
            c.execute(
                "UPDATE external_links SET owner=?, updated_at=? WHERE owner IS NULL AND match_family=? AND match_phone=?",
                (sub, now, family, owner_phone_hash),
            )
        latest_rid = latest_record_id_for_owner(c, sub)
    info = {
        "name": nickname,
        "ssoAuth": True,
        "ssoSubject": principal.subject,
        "issuer": principal.issuer,
    }
    if principal.external_child_id:
        info["externalChildId"] = principal.external_child_id
    if principal.external_family_id:
        info["externalFamilyId"] = principal.external_family_id
    data = {
        "actor": "parent",
        "role": "parent",
        "name": nickname,
    }
    if principal.external_child_id:
        data["externalChildId"] = principal.external_child_id
    if latest_rid:
        data["latestRecordId"] = latest_rid
    resp = JSONResponse(data)
    put(resp, "lp_device", device, 31536000)
    session(req, resp, "parent", sub, info, sso_subject=principal.subject)
    return resp


@app.get(API + "session")
def resume(req: Request, role: str):
    allowed_sfs = ("same-origin", "same-site", "cross-site") if embed_cross_site_cookie() else ("same-origin",)
    check(
        req.headers.get("x-profile") == "1"
        and req.headers.get("origin", ORIGIN) == ORIGIN
        and req.headers.get("sec-fetch-site", "same-origin") in allowed_sfs,
        403, "请从本站打开。",
    )
    need(role in ("parent", "teacher"), "请检查登录入口。")
    token = req.cookies.get("lp_" + role)
    rate(req, "resume", 240, 60)
    if not token:
        return {"externalOnly": True} if auth_mode() == "external" else {}
    rate(req, "resume-session", 30, 60, subject=digest(token))
    try:
        ident, info = who(req, role, restoring=True)
    except HTTPException as exc:
        if auth_mode() == "external" and exc.status_code in (401, 403):
            resp = JSONResponse({"detail": exc.detail, "externalOnly": True}, exc.status_code)
            resp.delete_cookie("lp_" + role, path=BASE)
            return resp
        raise
    resp = login_response(role, info, ident=ident)
    resp.headers["X-Profile-Context"] = digest("context:" + token)
    if role == "parent" and not req.cookies.get("lp_device"):
        # A missing device gets a fresh ID, never access to prior originals.
        put(resp, "lp_device", uid(), 31536000)
    return resp


def vote_stats(teacher_id, para_ids=None):
    voter = digest("vote:" + teacher_id)
    with db() as c:
        if para_ids is None:
            v_rows = c.execute(
                "SELECT para_id, teacher_id, vote FROM speech_votes"
            ).fetchall()
            c_rows = c.execute(
                "SELECT para_id, teacher_id, n FROM speech_copies"
            ).fetchall()
        else:
            ids = list(dict.fromkeys(para_ids))
            if not ids:
                return {}
            q = ",".join("?" * len(ids))
            v_rows = c.execute(
                f"SELECT para_id, teacher_id, vote FROM speech_votes WHERE para_id IN ({q})",
                ids,
            ).fetchall()
            c_rows = c.execute(
                f"SELECT para_id, teacher_id, n FROM speech_copies WHERE para_id IN ({q})",
                ids,
            ).fetchall()
    votes_by = {(r[0], r[1]): int(r[2]) for r in v_rows}
    copies_by = {(r[0], r[1]): int(r[2] or 0) for r in c_rows}
    out = {}
    for pid, tid in set(votes_by) | set(copies_by):
        v = votes_by.get((pid, tid), 0)
        cn = copies_by.get((pid, tid), 0)
        slot = out.setdefault(pid, {"up": 0, "down": 0, "mine": 0})
        slot["up"] += max(1 if v == 1 else 0, cn)
        if v == -1:
            slot["down"] += 1
        if tid == voter:
            slot["mine"] = v
    return out


def cached_script(record_id):
    with db() as c:
        row = c.execute(
            "SELECT version, payload FROM scripts WHERE record_id=?",
            (record_id,),
        ).fetchone()
    if not row or row["version"] != SCRIPT_VERSION:
        return None
    try:
        return unseal(row["payload"])
    except Exception:
        return None


def speech_overrides(para_ids=None):
    with db() as c:
        if para_ids is None:
            rows = c.execute("SELECT para_id, text FROM speech_edits").fetchall()
        else:
            ids = list(dict.fromkeys(para_ids))
            if not ids:
                return {}
            q = ",".join("?" * len(ids))
            rows = c.execute(
                f"SELECT para_id, text FROM speech_edits WHERE para_id IN ({q})",
                ids,
            ).fetchall()
    return {r[0]: r[1] for r in rows}


@app.post(API + "guide")
def teacher_guide(req: Request):
    ident, _ = who(req, "teacher")
    audit(ident, "guide", "roles")
    return guide(votes=vote_stats(ident), overrides=speech_overrides())


@app.post(API + "speeches")
def teacher_speeches(req: Request):
    ident, _ = who(req, "teacher")
    audit(ident, "speeches", "catalog")
    return catalog_view(votes=vote_stats(ident), overrides=speech_overrides())


@app.post(API + "speech-edit")
def speech_edit(req: Request, d: dict):
    ident, info = who(req, "teacher")
    check(is_speech_admin(ident, info), 403, "仅管理员可修改话术。")
    rate(req, "speech-edit", 180, subject=ident)
    pid = d.get("paraId")
    action = d.get("action", "save")
    need(
        type(pid) is str and (pid in PARA_INDEX or pid in ROLE_EDIT_ORIGINALS),
        "未找到该话术段落。",
    )
    need(action in ("save", "revert"), "请检查操作类型。")
    original = PARA_INDEX[pid]["text"] if pid in PARA_INDEX else ROLE_EDIT_ORIGINALS[pid]
    now = stamp()
    if action == "revert":
        with db() as c:
            c.execute("DELETE FROM speech_edits WHERE para_id=?", (pid,))
        audit(ident, "speech_revert", pid)
        return {"paraId": pid, "text": original, "edited": False}
    raw = d.get("text")
    need(isinstance(raw, str), "请填写话术内容。")
    cleaned = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
    need(
        1 <= len(cleaned) <= 4000
        and not any(
            unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co") and ch not in ("\n", "\t")
            for ch in cleaned
        ),
        "话术内容不能为空且不能超过 4000 字。",
    )
    with db() as c:
        if cleaned == original:
            c.execute("DELETE FROM speech_edits WHERE para_id=?", (pid,))
            edited = False
        else:
            c.execute(
                "INSERT INTO speech_edits(para_id, text, updated_by, at) VALUES(?,?,?,?) "
                "ON CONFLICT(para_id) DO UPDATE SET text=excluded.text, updated_by=excluded.updated_by, at=excluded.at",
                (pid, cleaned, ident, now),
            )
            edited = True
    audit(ident, "speech_edit", pid)
    return {"paraId": pid, "text": cleaned, "edited": edited}


@app.post(API + "speech-vote")
def speech_vote(req: Request, d: dict):
    ident, _ = who(req, "teacher")
    rate(req, "speech-vote", 600, subject=ident)
    pid = d.get("paraId")
    vote = d.get("vote")
    copied = d.get("copy") is True
    need(type(pid) is str and pid in PARA_INDEX, "未找到该话术段落。")
    need(type(vote) is int and vote in (-1, 0, 1), "请检查评价选项。")
    voter = digest("vote:" + ident)
    now = stamp()
    with db() as c:
        if vote == 0:
            c.execute(
                "DELETE FROM speech_votes WHERE para_id=? AND teacher_id=?",
                (pid, voter),
            )
        else:
            c.execute(
                "INSERT INTO speech_votes(para_id, teacher_id, vote, at) VALUES(?,?,?,?) "
                "ON CONFLICT(para_id, teacher_id) DO UPDATE SET vote=excluded.vote, at=excluded.at",
                (pid, voter, vote, now),
            )
            if vote == 1 and copied:
                c.execute(
                    "INSERT INTO speech_copies(para_id, teacher_id, n, at) VALUES(?,?,1,?) "
                    "ON CONFLICT(para_id, teacher_id) DO UPDATE SET n=n+1, at=excluded.at",
                    (pid, voter, now),
                )
    stats = vote_stats(ident, [pid]).get(pid, {"up": 0, "down": 0, "mine": 0})
    return {"paraId": pid, **stats}


def teacher_view(d):
    # An old open tab must not fall back to a real family session on this device.
    check(not d.get("demo"), 410, "该页面已停用，请刷新页面。")
    return d.get("teacher") is True


@app.post(API + "exit")
def exit_account(req: Request, d: dict):
    key = "lp_teacher" if teacher_view(d) else "lp_parent"
    tok_hash = digest(req.cookies.get(key, ""))
    check_context(req, req.cookies.get(key, ""))
    resp = JSONResponse({})
    with db() as c:
        c.execute("DELETE FROM sessions WHERE token=?", (tok_hash,))
        c.execute("DELETE FROM sso_sessions WHERE token=?", (tok_hash,))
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
    gate = preview_pool if kind == "thumbnail" or kind.startswith(("page-", "work-")) else pool
    if not gate.acquire(timeout=3):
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
    except subprocess.TimeoutExpired:
        raise HTTPException(422, "处理时间过长，请只上传关键页。")
    finally:
        gate.release()

    if kind != "art":
        return files
    need(1 <= len(files) <= 32, "请核对作品的图片或页数。")
    if not consent:
        return [{} for _ in files]

    def observe(page):
        return {**artwork(page["picture"]), "location": page["location"]}

    # Share the previous upper bound of eight remote calls without holding
    # either local extraction slot. Submit at most four pages per upload.
    workers = getattr(app.state, "art_workers", None)
    if workers is None:
        with ThreadPoolExecutor(max_workers=4) as executor:
            return list(executor.map(observe, files))
    results = []
    for start in range(0, len(files), 4):
        results.extend(workers.map(observe, files[start:start + 4]))
    return results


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
    need("." in name and not name.endswith("."), "请上传带有效扩展名的文件。")
    ext = name.rsplit(".", 1)[-1].lower()
    need(len(data) > 0, "文件为空，请重新选择有效文件。")
    need(len(data) <= 32 * MB, "单个文件须在 32 MB 以内。")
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


def family_record(payload, overrides=None):
    """Only entered values and links to the family's own original documents."""
    cta_text, _ = parent_cta(overrides)
    return {
        "answers": payload["answers"],
        "roles": parent_cards(payload["result"], payload, overrides=overrides),
        "parentCta": cta_text,
        "files": [
            {
                **{key: f[key] for key in ("id", "name", "size", "kind")},
                **({"pages": len(f["parts"])} if f["kind"] == "art" and f.get("parts") else {}),
            }
            for f in payload["files"]
            if not f.get("teacherOnly")
        ],
    }


@app.post(API + "discard")
def discard(req: Request, d: dict):
    sub, info = who(req)
    need(type(d.get("id")) is str, "请检查文件编号。")
    with db() as c:
        draft = c.execute(
            "SELECT info FROM docs WHERE id=? AND owner=? AND entry IS NULL",
            (d["id"], sub),
        ).fetchone()
        if draft and not info.get("ssoAuth"):
            check(on_origin(req, c, sub, unseal(draft[0])), 404, "未找到附件。")
        c.execute(
            "DELETE FROM docs WHERE id=? AND owner=? AND entry IS NULL",
            (d.get("id"), sub),
        )
    return {}


def check_identity(answers, *, strict_time=True):
    fields = FORM["identity"]
    need(
        not answers.get("sex") or answers["sex"] in fields["sex"],
        "请从列表中选择性别。",
    )
    if strict_time:
        need(
            "hours" not in answers
            and (
                "minutes" not in answers
                or valid_minutes(answers["minutes"])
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
    sub, info = who(req)
    rate(req, "submit", 12)
    ans = d.get("answers", {})
    validate(ans)
    raw_nick = d.get("nickname")
    target_nick = clean_nickname(raw_nick) if raw_nick is not None else info["name"]
    raw_active = d.get("activeSeconds", 0)
    need(type(raw_active) is int and 0 <= raw_active <= 7200, "参数无效。")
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
        owner_row = c.execute("SELECT phone FROM owners WHERE id=?", (sub,)).fetchone()
        check(owner_row, 401, "请重新登录。")
        owner_phone = owner_row["phone"]
        existing = c.execute(
            "SELECT r.owner FROM records r JOIN owners o ON r.owner=o.id WHERE r.id=? AND o.phone=?",
            (key, owner_phone),
        ).fetchone()
        if existing:
            return {"id": key}
        if ans.get("scale") == "four-v2":
            check_identity(ans)
        elif ans.get("scale") == "four-v1":
            check_identity(ans, strict_time=False)
        for fid in ids:
            f = c.execute(
                "SELECT info FROM docs WHERE owner=? AND id=? AND entry IS NULL",
                (sub, fid),
            ).fetchone()
            need(f, "附件已失效，请重新上传。")
            meta = unseal(f[0])
            check(on_origin(req, c, sub, meta), 404, "未找到附件。")
            files.append(meta)
            if ans.get("scale") == "four-v2":
                label = "报告" if meta["kind"] == "report" else "作品"
                need(meta.get("scale") == "four-v2", f"请重新上传这份{label}。")
            if meta["kind"] == "report":
                for i, p in enumerate(meta["parts"]):
                    if fid + ":" + str(i) in checked and (
                        p["flags"] or p["indices"] or p.get("observations")
                    ):
                        reports.append(p)
            elif ans.get("scale") == "four-v2":
                works.extend(w for w in meta["parts"] if w.get("valid"))
            elif ans.get("imageConsent") and meta.get("imageConsent"):
                works.extend(w for w in meta["parts"] if w.get("valid"))
    need(sum(f["size"] for f in files) <= 64 * MB, "每次评测的附件总计不可超过 64 MB。")
    need(sum(f["kind"] == "art" for f in files) <= 1, "请只选一件作品。")
    # Extract evidence before this point. Only local rules select and rank types.
    result = classify(ans, reports, works)
    if sum(len(f["parts"]) for f in files if f["kind"] == "report") > len(reports):
        result["flags"].append(
            "不是本次自动分型的依据（有上传的报告未能识别或家长未确认，请在“作品与报告”里直接看原件）。"
        )
    payload = {
        "_origin": origin_key(req),
        "answers": ans,
        "files": files,
        "result": result,
        "verifiedReports": reports,
        "works": works,
    }
    if info.get("isolated"):
        payload["_isolated"] = True
    switched = False
    target_sub = sub
    saved_nick = info["name"]
    device = req.cookies.get("lp_device")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        if c.execute("SELECT 1 FROM records WHERE id=?", (key,)).fetchone():
            return {"id": key}
        if target_nick.casefold() != info["name"].casefold():
            target_family = digest(owner_phone + "|" + target_nick.casefold())
            matches = c.execute(
                "SELECT id,name FROM owners WHERE family=? AND phone=? LIMIT 2",
                (target_family, owner_phone),
            ).fetchall()
            check(len(matches) <= 1, 409, "有同名记录，请联系老师核对。")
            if matches:
                target_sub = matches[0]["id"]
                saved_nick = unseal(matches[0]["name"])
                if device:
                    c.execute(
                        "UPDATE devices SET expires=? WHERE token=? AND owner=? AND expires>?",
                        (stamp() + 31536000, digest(device), target_sub, stamp()),
                    )
            else:
                target_sub = uid()
                saved_nick = target_nick
                c.execute(
                    "INSERT INTO owners VALUES(?,?,?,?)",
                    (target_sub, owner_phone, target_family, seal(target_nick)),
                )
                if device:
                    c.execute(
                        "INSERT OR IGNORE INTO devices VALUES(?,?,?)",
                        (digest(device), target_sub, stamp() + 31536000),
                    )
            switched = target_sub != sub
        for fid in ids:
            need(
                c.execute(
                    "UPDATE docs SET owner=?,entry=? WHERE id=? AND owner=? AND entry IS NULL",
                    (target_sub, key, fid, sub),
                ).rowcount
                == 1,
                "附件已过期，请重新上传。",
            )
        submitted_at = stamp()
        c.execute(
            "INSERT INTO records VALUES(?,?,?,?)", (key, target_sub, submitted_at, seal(payload))
        )
        if not switched and info.get("externalChildId"):
            c.execute(
                "INSERT INTO external_links(external_child_id, owner, external_family_id, context, updated_at, match_phone, match_family) "
                "VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(external_child_id) DO UPDATE SET owner=excluded.owner, updated_at=excluded.updated_at",
                (info["externalChildId"], target_sub, info.get("externalFamilyId") or "", None, submitted_at, "", ""),
            )
        ext_meta = load_external_context_by_owner(c, target_sub)
        if raw_active > 0:
            credit_engagement(
                c,
                target_sub,
                delta=raw_active,
                max_delta=7200 if switched else 120,
                enforce_wall_clock=not switched,
            )
    view_res = plain_result_view(result, payload)
    ordered_types = view_res.get("types") or []
    role_ov = speech_overrides(list(ROLE_EDIT_ORIGINALS))
    emit_webhook(
        "assessment.submitted",
        {
            "recordId": key,
            "at": submitted_at,
            "name": saved_nick,
            "externalChildId": (ext_meta or {}).get("externalChildId") or "",
            "externalFamilyId": (ext_meta or {}).get("externalFamilyId") or info.get("externalFamilyId") or "",
            "grade": ans.get("grade") or "",
            "types": ordered_types,
            "primaryType": ordered_types[0] if ordered_types else None,
            "twicePair": view_res.get("twicePair"),
            "parentCards": parent_cards(view_res, payload, overrides=role_ov),
            "parentCta": parent_cta(role_ov)[0],
        },
    )
    if switched:
        new_info = (
            {"name": saved_nick, "isolated": True}
            if info.get("isolated")
            else {"name": saved_nick}
        )
        if info.get("ssoAuth"):
            new_info["ssoAuth"] = True
        if info.get("ssoSubject"):
            new_info["ssoSubject"] = info["ssoSubject"]
        if info.get("externalFamilyId"):
            new_info["externalFamilyId"] = info["externalFamilyId"]
        if hasattr(req.state, "parent_session"):
            delattr(req.state, "parent_session")
        resp = JSONResponse({"id": key, "name": saved_nick})
        session(req, resp, "parent", target_sub, new_info, sso_subject=info.get("ssoSubject"))
        return resp
    return {"id": key}


def credit_engagement(
    c,
    owner_id,
    *,
    delta=0,
    result_visit=False,
    max_delta=120,
    enforce_wall_clock=True,
):
    row = c.execute(
        "SELECT active_seconds, result_visits, last_active_at, last_visit_at "
        "FROM engagement WHERE owner=?",
        (owner_id,),
    ).fetchone()
    now = stamp()
    active = int(row["active_seconds"]) if row else 0
    visits = int(row["result_visits"]) if row else 0
    last_act = int(row["last_active_at"]) if row else 0
    last_vis = int(row["last_visit_at"]) if row else 0
    if delta > 0:
        inc = min(delta, max_delta)
        if enforce_wall_clock and last_act > 0:
            inc = min(inc, max(0, now - last_act + 3))
        if inc > 0:
            active += inc
            last_act = now
    if result_visit:
        has_rec = c.execute(
            "SELECT 1 FROM records WHERE owner=? LIMIT 1", (owner_id,)
        ).fetchone()
        if has_rec and (last_vis == 0 or now - last_vis >= 30):
            visits += 1
            last_vis = now
    if active > 0 or visits > 0:
        c.execute(
            "INSERT INTO engagement(owner, active_seconds, result_visits, last_active_at, last_visit_at) "
            "VALUES(?,?,?,?,?) "
            "ON CONFLICT(owner) DO UPDATE SET "
            "active_seconds=excluded.active_seconds, "
            "result_visits=excluded.result_visits, "
            "last_active_at=excluded.last_active_at, "
            "last_visit_at=excluded.last_visit_at",
            (owner_id, active, visits, last_act, last_vis),
        )


def resolve_activity_owner(c, ident, info, child_name):
    if not child_name or child_name.casefold() == info["name"].casefold():
        return ident
    if info.get("isolated"):
        return None
    owner_row = c.execute("SELECT phone FROM owners WHERE id=?", (ident,)).fetchone()
    if not owner_row or owner_row["phone"] is None:
        return None
    seen = set()
    for r in c.execute(
        "SELECT r.owner, o.name, r.payload FROM records r JOIN owners o ON r.owner=o.id "
        "WHERE o.phone=? ORDER BY r.at DESC, r.rowid DESC",
        (owner_row["phone"],),
    ):
        if r["owner"] in seen:
            continue
        data = unseal(r["payload"])
        if data.get("_isolated") and r["owner"] != ident:
            continue
        seen.add(r["owner"])
        if unseal(r["name"]).casefold() == child_name.casefold():
            return r["owner"]
    return None


def owner_engagement_map(c, owner_ids):
    if not owner_ids:
        return {}
    q = ",".join("?" * len(owner_ids))
    return {
        r["owner"]: {
            "onlineSeconds": int(r["active_seconds"] or 0),
            "resultVisits": int(r["result_visits"] or 0),
            "lastActiveAt": int(r["last_active_at"] or 0),
            "lastVisitAt": int(r["last_visit_at"] or 0),
        }
        for r in c.execute(
            "SELECT owner, active_seconds, result_visits, last_active_at, last_visit_at "
            f"FROM engagement WHERE owner IN ({q})",
            tuple(owner_ids),
        )
    }


@app.post(API + "activity")
def activity(req: Request, d: dict):
    ident, info = who(req, "parent")
    rate(req, "activity", 600, subject=ident)
    raw_delta = d.get("delta", 0)
    need(type(raw_delta) is int and 0 <= raw_delta <= 120, "参数无效。")
    result_visit = d.get("resultVisit") is True
    child_name = d.get("childName")
    if child_name is not None:
        child_name = clean_nickname(child_name)
    if raw_delta == 0 and not result_visit:
        return {"ok": True}
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        target = resolve_activity_owner(c, ident, info, child_name)
        check(target is not None, 404, "未找到该记录。")
        credit_engagement(c, target, delta=raw_delta, result_visit=result_visit)
    return {"ok": True}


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


def normalize_query(q):
    need(isinstance(q, str), "请输入手机号或昵称。")
    clean = unicodedata.normalize("NFKC", q).strip()
    need(1 <= len(clean) <= 64 and clean.isprintable(), "请输入有效的手机号或昵称。")
    return clean


def listing_scope(d):
    scopes = [key for key in ("today", "recent") if d.get(key) is True]
    if "code" in d:
        scopes.append("code")
    if "query" in d:
        scopes.append("query")
    if "externalChildId" in d:
        scopes.append("externalChildId")
    if d.get("ssoDirect") is True:
        scopes.append("ssoDirect")
    if not scopes:
        return None
    check(d.get("teacher") is True, 403, "请登录教师查询站。")
    need(len(scopes) == 1 and not d.get("phone"), "请重新选择查询范围。")
    if scopes[0] == "code":
        need(
            isinstance(d["code"], str) and re.fullmatch(r"P[0-9]{3}", d["code"]),
            "请核对评测编号。",
        )
    elif scopes[0] == "query":
        normalize_query(d["query"])
    elif scopes[0] == "externalChildId":
        validate_external_id(d["externalChildId"], "externalChildId")
    return scopes[0]


def matched_query_owners(c, raw_query):
    """Match teachers' phone/nickname query across evaluated owners (decrypted in memory)."""
    clean = normalize_query(raw_query)
    q_fold = clean.casefold()
    q_digits = re.sub(r"[\s-]", "", clean)
    if q_digits.startswith("+86"):
        q_digits = q_digits[3:]
    exact_digits = q_digits if re.fullmatch(r"1[3-9][0-9]{9}", q_digits) else None
    exact_hash = digest("tel:" + exact_digits) if exact_digits else None
    partial_phone = q_digits if len(q_digits) >= 3 and q_digits.isdigit() else None
    matched = {}
    for row in c.execute(
        "SELECT o.id, o.name, o.phone, t.number FROM owners o "
        "LEFT JOIN contacts t ON t.lookup=o.phone "
        "WHERE EXISTS (SELECT 1 FROM records r WHERE r.owner=o.id)"
    ):
        name = unseal(row["name"])
        number = contact_number(row["phone"], row["number"])
        hit_exact = exact_hash is not None and row["phone"] == exact_hash
        hit_partial = partial_phone is not None and number is not None and partial_phone in number
        hit_name = q_fold in name.casefold()
        if hit_exact or hit_partial or hit_name:
            matched[row["id"]] = exact_digits if (hit_exact and number is None) else number
    return matched


def grouped_recent_owners(c):
    """Top 200 distinct children (or all today's children if > 200), ordered by latest submission."""
    start, end = shanghai_day()
    today_people = c.execute(
        "SELECT count(DISTINCT r.owner) FROM records r JOIN owners o ON r.owner=o.id "
        "WHERE r.at>=? AND r.at<?",
        (start, end),
    ).fetchone()[0]
    limit = max(200, today_people)
    rows = c.execute(
        "SELECT r.owner, count(*) AS cnt, max(r.at) AS max_at, max(r.rowid) AS max_rid "
        "FROM records r JOIN owners o ON r.owner=o.id WHERE r.at<? "
        "GROUP BY r.owner ORDER BY max_at DESC, max_rid DESC LIMIT ?",
        (end, limit),
    ).fetchall()
    return {r["owner"]: r["cnt"] for r in rows}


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


def teacher_result_view(result, record=None):
    # Adjust only explanations produced by older classifiers. Never rewrite
    # stored assessments, free text, answers, diagnoses or attachments.
    return plain_result_view(result, record)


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
        types=order_types_for_display(data["result"], data),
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


def listed_records(ident, scope, code, query=None, *, grouped=False):
    if scope == "query":
        clean_q = normalize_query(query)
        audit(ident, "query", clean_q.casefold())
        rows = []
        total_records = 0
        with db() as c:
            owners = matched_query_owners(c, clean_q)
            if not owners:
                return dict(rows=[], people=0, totalRecords=0)
            q_marks = ",".join("?" * len(owners))
            counts = dict(
                c.execute(
                    f"SELECT owner, count(*) FROM records WHERE owner IN ({q_marks}) GROUP BY owner",
                    tuple(owners),
                ).fetchall()
            )
            eng_map = owner_engagement_map(c, list(owners))
            seen_owners = set()
            for r in c.execute(
                "SELECT r.id,r.at,r.owner,o.name,r.payload FROM records r "
                f"JOIN owners o ON r.owner=o.id WHERE r.owner IN ({q_marks}) "
                "ORDER BY r.at DESC,r.rowid DESC",
                tuple(owners),
            ):
                if grouped and r["owner"] in seen_owners:
                    continue
                seen_owners.add(r["owner"])
                data = unseal(r["payload"])
                eng = eng_map.get(r["owner"]) or {}
                row = dict(
                    id=r["id"],
                    at=r["at"],
                    name=unseal(r["name"]),
                    phone=None if data.get("simulation") else owners[r["owner"]],
                    onlineSeconds=eng.get("onlineSeconds", 0),
                    resultVisits=eng.get("resultVisits", 0),
                    twicePair=resolve_twice_pair(data),
                    **teacher_summary(data),
                )
                if grouped:
                    row["count"] = counts[r["owner"]]
                rows.append(row)
            total_records = sum(counts.values())
        return dict(rows=rows, people=len(seen_owners), totalRecords=total_records)

    if scope == "recent" and grouped:
        audit(ident, scope, str(shanghai_day()[0]))
        rows = []
        with db() as c:
            owner_counts = grouped_recent_owners(c)
            if not owner_counts:
                return dict(rows=[], people=0, totalRecords=0)
            q_marks = ",".join("?" * len(owner_counts))
            eng_map = owner_engagement_map(c, list(owner_counts))
            _, end = shanghai_day()
            seen_owners = set()
            for r in c.execute(
                "SELECT r.id,r.at,r.owner,o.name,r.payload,o.phone,t.number FROM records r "
                "JOIN owners o ON r.owner=o.id LEFT JOIN contacts t ON t.lookup=o.phone "
                f"WHERE r.at<? AND r.owner IN ({q_marks}) "
                "ORDER BY r.at DESC,r.rowid DESC",
                (end, *owner_counts),
            ):
                if r["owner"] in seen_owners:
                    continue
                seen_owners.add(r["owner"])
                data = unseal(r["payload"])
                eng = eng_map.get(r["owner"]) or {}
                rows.append(
                    dict(
                        id=r["id"],
                        at=r["at"],
                        name=unseal(r["name"]),
                        phone=None if data.get("simulation") else contact_number(r["phone"], r["number"]),
                        count=owner_counts[r["owner"]],
                        onlineSeconds=eng.get("onlineSeconds", 0),
                        resultVisits=eng.get("resultVisits", 0),
                        twicePair=resolve_twice_pair(data),
                        **teacher_summary(data),
                    )
                )
        return dict(rows=rows, people=len(rows), totalRecords=sum(owner_counts.values()))

    window, params = record_window(scope, code)
    audit(ident, scope, code or str(shanghai_day()[0]))
    seen, rows = set(), []
    with db() as c:
        for r in c.execute(
            "SELECT r.id,r.at,o.name,r.payload,o.family,o.phone,t.number FROM records r "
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
                phone=None if data.get("simulation") else contact_number(r["phone"], r["number"]),
                **teacher_summary(data),
            )
            rows.append(row)
    return dict(rows=rows, people=len(seen))


def parent_children_summary(c, ident, isolated, overrides=None):
    """Return latest role cards for all evaluated children in this verified household."""
    if isolated:
        row = c.execute(
            "SELECT r.at, o.name, r.payload FROM records r JOIN owners o ON r.owner=o.id "
            "WHERE r.owner=? ORDER BY r.at DESC, r.rowid DESC LIMIT 1",
            (ident,),
        ).fetchone()
        if not row:
            return []
        data = unseal(row["payload"])
        return [
            {
                "name": unseal(row["name"]),
                "at": row["at"],
                "current": True,
                "roles": parent_cards(data["result"], data, overrides=overrides),
            }
        ]
    owner_row = c.execute("SELECT phone FROM owners WHERE id=?", (ident,)).fetchone()
    if not owner_row:
        return []
    children = []
    seen_owners = set()
    for r in c.execute(
        "SELECT r.owner, r.at, o.name, r.payload FROM records r JOIN owners o ON r.owner=o.id "
        "WHERE o.phone=? ORDER BY r.at DESC, r.rowid DESC",
        (owner_row["phone"],),
    ):
        if r["owner"] in seen_owners:
            continue
        data = unseal(r["payload"])
        if data.get("_isolated") and r["owner"] != ident:
            continue
        seen_owners.add(r["owner"])
        children.append(
            {
                "name": unseal(r["name"]),
                "at": r["at"],
                "current": r["owner"] == ident,
                "roles": parent_cards(data["result"], data, overrides=overrides),
            }
        )
    return children


@app.post(API + "history")
def history(req: Request, d: dict):
    staff = teacher_view(d)
    ident, info = who(req, "teacher" if staff else "parent")
    scope = listing_scope(d)
    if scope in ("today", "recent", "code", "query"):
        rate(req, "search" if scope == "query" else "record-list", 150 if scope == "query" else 240)
        return listed_records(ident, scope, d.get("code"), d.get("query"), grouped=d.get("grouped") is True)
    if scope == "externalChildId":
        rate(req, "search", 150)
        ext_cid = str(d["externalChildId"]).strip()
        audit(ident, "external_search", ext_cid)
        with db() as c:
            ext_owner = resolve_owner_by_external_child_id(c, ext_cid)
            if not ext_owner:
                return dict(rows=[], people=0, totalRecords=0)
            eng = owner_engagement_map(c, [ext_owner]).get(ext_owner) or {}
            rows = []
            for r in c.execute(
                "SELECT r.id,r.at,r.owner,o.name,r.payload,o.phone,t.number FROM records r "
                "JOIN owners o ON r.owner=o.id LEFT JOIN contacts t ON t.lookup=o.phone "
                "WHERE r.owner=? ORDER BY r.at DESC,r.rowid DESC",
                (ext_owner,),
            ):
                data = unseal(r["payload"])
                rows.append(
                    dict(
                        id=r["id"],
                        at=r["at"],
                        name=unseal(r["name"]),
                        phone=None if data.get("simulation") else contact_number(r["phone"], r["number"]),
                        onlineSeconds=eng.get("onlineSeconds", 0),
                        resultVisits=eng.get("resultVisits", 0),
                        twicePair=resolve_twice_pair(data),
                        **teacher_summary(data),
                    )
                )
        return dict(rows=rows, people=1 if rows else 0, totalRecords=len(rows))
    need(scope is None, "请重新选择查询范围。")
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
    role_overrides = speech_overrides(list(ROLE_EDIT_ORIGINALS)) if not staff else None
    with db() as c:
        rows = c.execute(
            "SELECT r.id,r.at,o.name,r.payload FROM records r JOIN owners o ON r.owner=o.id WHERE "
            + field
            + "=? ORDER BY r.at DESC,r.rowid DESC",
            (val,),
        ).fetchall()
        children = (
            parent_children_summary(c, ident, bool(info.get("isolated")), overrides=role_overrides)
            if not staff
            else None
        )
    return {
        "name": info["name"],
        **(
            {}
            if staff
            else {
                "latest": (
                    parent_cards((latest_rec := unseal(rows[0][3]))["result"], latest_rec, overrides=role_overrides)
                    if rows
                    else []
                ),
                "children": children,
                "parentCta": parent_cta(role_overrides)[0],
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
                    else {"roles": parent_names((rec_p := unseal(r[3]))["result"], rec_p)}
                ),
            }
            for r in rows
        ],
    }


def fetch_authorized_record(c, d, scope, staff, whoid, *, staff_info=None):
    """Fetch a record row if authorized under the caller's role and listing scope."""
    rec_id = d.get("id")
    if scope == "externalChildId":
        ext_owner = resolve_owner_by_external_child_id(c, str(d["externalChildId"]).strip())
        if not ext_owner:
            return None
        if not rec_id:
            rec_id = latest_record_id_for_owner(c, ext_owner)
            if not rec_id:
                return None
    if not isinstance(rec_id, str) or not rec_id:
        return None
    sql = "SELECT o.phone,o.name,r.* FROM records r JOIN owners o ON r.owner=o.id WHERE r.id=?"
    params = (rec_id,)
    grouped = d.get("grouped") is True
    if scope in ("today", "code") or (scope == "recent" and not grouped):
        window, args = record_window(scope, d.get("code"))
        sql += " AND r.rowid IN (" + window + ")"
        params += args
    row = c.execute(sql, params).fetchone()
    if scope == "query":
        allowed = row is not None and row["owner"] in matched_query_owners(c, d["query"])
    elif scope == "recent" and grouped:
        allowed = row is not None and row["owner"] in grouped_recent_owners(c)
    elif scope == "externalChildId":
        ext_owner = resolve_owner_by_external_child_id(c, str(d["externalChildId"]).strip())
        allowed = row is not None and ext_owner is not None and row["owner"] == ext_owner
    elif scope == "ssoDirect":
        allowed = (
            row is not None
            and staff
            and isinstance(staff_info, dict)
            and staff_info.get("ssoAuth") is True
        )
    elif scope:
        allowed = row is not None
    elif staff:
        allowed = row is not None and row["phone"] == phone(d.get("phone"))
    else:
        allowed = row is not None and row["owner"] == whoid
    return row if allowed else None


def owner_record_history(c, owner_id, *, skip_simulation=False):
    rows = c.execute(
        "SELECT id, at, payload FROM records WHERE owner=? ORDER BY at DESC, rowid DESC",
        (owner_id,),
    ).fetchall()
    out = []
    for h in rows:
        hp = unseal(h["payload"])
        if skip_simulation and hp.get("simulation"):
            continue
        out.append(
            {
                "id": h["id"],
                "at": h["at"],
                "grade": (hp.get("answers") or {}).get("grade") or "",
                "types": order_types_for_display(hp.get("result") or {}, hp),
                "twicePair": resolve_twice_pair(hp),
            }
        )
    return out


@app.post(API + "read")
def read(req: Request, d: dict):
    staff = teacher_view(d)
    whoid, info = who(req, "teacher" if staff else "parent")
    scope = listing_scope(d)
    preview = d.get("preview") is True
    work_page = "workPage" in d
    check("view" not in d or (staff and not work_page), 403, "请重新选择材料。")
    viewing = "view" in d or work_page
    thumb = d.get("thumbnail") is True
    if "thumbnail" in d:
        need(thumb and viewing and d.get("workPage" if work_page else "view") == 1, "请从材料列表查看。")
    family_preview = d.get("familyPreview") is True
    if family_preview:
        check(staff and not preview and "view" not in d, 403, "请从教师列表打开家长视图。")
    if viewing:
        check(d.get("file") and not preview, 403, "请重新选择材料。")
        if thumb:
            rate(req, "thumbnail", 2400, subject=whoid)
        else:
            rate(req, "preview", 300, subject=whoid)
    if preview:
        check(staff and d.get("file"), 403, "请重新选择报告。")
        rate(req, "preview", 300)
    need(
        (type(d.get("id")) is str or (staff and scope == "externalChildId" and "id" not in d))
        and type(d.get("file", "")) is str,
        "请检查记录编号。",
    )
    with db() as c:
        row = fetch_authorized_record(c, d, scope, staff, whoid, staff_info=info)
        check(row, 404, "未找到该记录。")
        r = unseal(row["payload"])
        if r.get("simulation") or row["owner"].startswith("survey-v5:"):
            check(staff, 404, "未找到该记录。")
        limited = not staff and not info.get("ssoAuth") and not on_origin(req, c, whoid, r)
        if limited:
            check(not d.get("file"), 404, "未找到附件。")
        f = None
        if d.get("file"):
            if not staff or family_preview:
                check(any(x["id"] == d["file"] and not x.get("teacherOnly")
                          for x in r["files"]), 404, "未找到附件。")
            f = c.execute(
                "SELECT data,info FROM docs WHERE entry=? AND owner=? AND id=?",
                (row["id"], row["owner"], d["file"]),
            ).fetchone()
            check(f, 404, "未找到附件。")
        record_history = (
            owner_record_history(c, row["owner"])
            if staff and not family_preview and not f
            else None
        )
        engagement = (
            owner_engagement_map(c, [row["owner"]]).get(
                row["owner"],
                {"onlineSeconds": 0, "resultVisits": 0, "lastActiveAt": 0, "lastVisitAt": 0},
            )
            if staff and not family_preview and not f
            else None
        )
        ext_context = (
            public_external_context(load_external_context_by_owner(c, row["owner"]))
            if staff and not family_preview and not f
            else None
        )

    # Keep this single authorised snapshot. No open connection while auditing,
    # decrypting the original, performing OCR or rendering a page.
    if staff:
        r.pop("_origin", None)
        audit(whoid, "read", row["id"])
        if family_preview and not f:
            role_overrides = speech_overrides(list(ROLE_EDIT_ORIGINALS))
            return dict(**family_record(r, overrides=role_overrides), familyPreview=True, id=row["id"],
                        at=row["at"], name=unseal(row["name"]))
    elif limited:
        require_role_view(req, saved=True)
        a = r["answers"]
        role_overrides = speech_overrides(list(ROLE_EDIT_ORIGINALS))
        return dict(
            id=row["id"], at=row["at"], name=info["name"], scaleOnly=True,
            answers={k: a[k] for k in ("scale", "scores", "detail") if k in a},
            roles=parent_cards(r["result"], r, overrides=role_overrides),
            parentCta=parent_cta(role_overrides)[0],
            files=[],
        )
    if f:
        return render_file(r, f, d, whoid, staff, viewing, thumb, preview)
    if not staff:
        require_role_view(req, saved=True)
        role_overrides = speech_overrides(list(ROLE_EDIT_ORIGINALS))
        r = family_record(r, overrides=role_overrides)
        return dict(**r, at=row["at"], name=unseal(row["name"]), id=row["id"])
    # Teacher-only speech payload: Part 1 type scripts (immediate) + cached Part 2 if ready.
    stored = cached_script(row["id"])
    votes = vote_stats(whoid)
    overrides = speech_overrides()
    ordered_types = order_types_for_display(r["result"], r)
    type_scripts = type_script_view(ordered_types, votes=votes, overrides=overrides)
    can_generate = permits_script(r)
    student_script = hydrate_script(stored, votes, overrides=overrides) if stored is not None else None
    # Import provenance stays in storage. Only the viewer mode is needed here.
    view = {k: v for k, v in r.items() if k not in ("simulation", "_isolated")}
    if r.get("simulation") or r.get("archive"):
        view["materialGallery"] = True
    view["result"] = teacher_result_view(r["result"], r)
    out = dict(
        **view,
        roles=cards(ordered_types, overrides=overrides),
        at=row["at"],
        name=unseal(row["name"]),
        id=row["id"],
        recordHistory=record_history or [],
        engagement=engagement or {"onlineSeconds": 0, "resultVisits": 0, "lastActiveAt": 0, "lastVisitAt": 0},
        typeScripts=type_scripts,
        studentScript=student_script,
        studentScriptPending=(can_generate and student_script is None and has_teacher_permission(info, "chat:use")),
    )
    if ext_context:
        out["externalContext"] = ext_context
    return out


def _chat_student_meta(row_id, name, at_ts, payload, *, source="page", phone_masked=""):
    ordered = order_types_for_display(payload.get("result") or {}, payload)
    return {
        "recordId": row_id,
        "name": name,
        "at": at_ts,
        "grade": (payload.get("answers") or {}).get("grade") or "",
        "types": ordered,
        "twicePair": resolve_twice_pair(payload),
        "source": source,
        **({"phoneMasked": phone_masked} if phone_masked else {}),
    }


_faq_refresh_lock = threading.Lock()
_faq_last_fail: dict[str, int] = {}


def _record_chat_question(mode: str, message: str, *, scrub_names=(), dob=None) -> None:
    if mode not in ("general", "student"):
        return
    clean_q = sanitize_question_for_faq(message, scrub_names=tuple(scrub_names), dob=dob)
    if not clean_q:
        return
    try:
        with db() as c:
            c.execute(
                "INSERT INTO chat_questions(mode, question, at) VALUES(?,?,?)",
                (mode, clean_q, stamp()),
            )
    except Exception:
        logger.warning("记录聊天提问用于每周聚合失败", exc_info=True)


def _cached_faqs_snapshot() -> tuple[dict[str, list[str]], dict[str, str], dict[str, int], dict[str, int]]:
    faqs = {"general": list(QUICK_QUESTIONS_GENERAL), "student": list(QUICK_QUESTIONS_STUDENT)}
    weeks: dict[str, str] = {}
    updated: dict[str, int] = {"general": 0, "student": 0}
    counts: dict[str, int] = {"general": 0, "student": 0}
    cutoff = stamp() - FAQ_WINDOW_DAYS * 86400
    with db() as c:
        for r in c.execute("SELECT mode, questions, updated_at, week_key FROM chat_faq_cache"):
            m = r["mode"]
            if m not in faqs:
                continue
            try:
                parsed = json.loads(r["questions"])
            except Exception:
                continue
            if isinstance(parsed, list) and len(parsed) == 3 and all(isinstance(x, str) and x.strip() for x in parsed):
                faqs[m] = parsed
                weeks[m] = r["week_key"]
                updated[m] = int(r["updated_at"] or 0)
        for m in ("general", "student"):
            row = c.execute(
                "SELECT count(*) AS n FROM chat_questions WHERE mode=? AND at>=?",
                (m, cutoff),
            ).fetchone()
            counts[m] = int(row["n"] or 0) if row else 0
    return faqs, weeks, updated, counts


def refresh_weekly_chat_faqs(*, force: bool = False, call_model=None) -> dict[str, bool]:
    """Cluster recent real teacher questions into Top 3 per mode at most once per Beijing ISO week."""
    acquired = _faq_refresh_lock.acquire(blocking=force)
    if not acquired:
        return {"general": False, "student": False}
    refreshed = {"general": False, "student": False}
    try:
        now = stamp()
        wk = current_week_key(now)
        cutoff = now - FAQ_WINDOW_DAYS * 86400
        for mode in ("general", "student"):
            if not force:
                with db() as c:
                    cur = c.execute("SELECT week_key FROM chat_faq_cache WHERE mode=?", (mode,)).fetchone()
                if cur and cur["week_key"] == wk:
                    continue
                if now - _faq_last_fail.get(mode, 0) < FAQ_RETRY_COOLDOWN_SEC:
                    continue
            with db() as c:
                rows = c.execute(
                    "SELECT question FROM chat_questions WHERE mode=? AND at>=? ORDER BY at DESC LIMIT 300",
                    (mode, cutoff),
                ).fetchall()
            if len(rows) < MIN_FAQ_QUESTIONS:
                continue
            freq = Counter(r["question"] for r in rows if r["question"])
            weighted = freq.most_common(60)
            qs, ok = summarize_weekly_faqs(mode, weighted, call_model=call_model)
            if ok:
                with db() as c:
                    c.execute(
                        "INSERT INTO chat_faq_cache(mode, questions, updated_at, week_key, source_count) "
                        "VALUES(?,?,?,?,?) "
                        "ON CONFLICT(mode) DO UPDATE SET questions=excluded.questions, "
                        "updated_at=excluded.updated_at, week_key=excluded.week_key, source_count=excluded.source_count",
                        (mode, json.dumps(qs, ensure_ascii=False), now, wk, len(rows)),
                    )
                _faq_last_fail.pop(mode, None)
                refreshed[mode] = True
            else:
                _faq_last_fail[mode] = now
    finally:
        _faq_refresh_lock.release()
    return refreshed


def _maybe_trigger_weekly_faq_refresh(weeks: dict[str, str], counts: dict[str, int]) -> None:
    now = stamp()
    wk = current_week_key(now)
    needs = any(
        counts.get(m, 0) >= MIN_FAQ_QUESTIONS
        and weeks.get(m) != wk
        and (now - _faq_last_fail.get(m, 0) >= FAQ_RETRY_COOLDOWN_SEC)
        for m in ("general", "student")
    )
    if not needs or _faq_refresh_lock.locked():
        return
    threading.Thread(target=refresh_weekly_chat_faqs, daemon=True, name="chat-faq-weekly").start()


@app.post(API + "chat-faqs")
def teacher_chat_faqs(req: Request, d: dict):
    ident, info = who(req, "teacher")
    check(has_teacher_permission(info, "chat:use"), 403, "当前账号暂未开通分型沟通助手权限。")
    rate(req, "chat_faqs", 120, 600, subject=ident)
    faqs, weeks, updated, counts = _cached_faqs_snapshot()
    _maybe_trigger_weekly_faq_refresh(weeks, counts)
    return {
        "general": faqs["general"],
        "student": faqs["student"],
        "weekKey": current_week_key(stamp()),
        "updatedAt": updated,
    }


@app.post(API + "chat")
def teacher_chat(req: Request, d: dict):
    ident, info = who(req, "teacher")
    check(has_teacher_permission(info, "chat:use"), 403, "当前账号暂未开通分型沟通助手权限。")
    rate(req, "chat", 60, 600, subject=ident)
    raw_msg = d.get("message", "")
    need(isinstance(raw_msg, str), "请检查提问内容。")
    msg = raw_msg.strip()
    need(len(msg) <= MAX_MESSAGE_CHARS, f"单条提问不能超过 {MAX_MESSAGE_CHARS} 字。")
    imgs = normalize_chat_images(d.get("images"))
    need(bool(msg) or bool(imgs), "请输入问题或粘贴图片。")
    hist = d.get("history")
    need(hist is None or (isinstance(hist, list) and len(hist) <= 40), "对话历史格式无效。")

    req_record_id = d.get("recordId")
    if req_record_id is not None:
        need(isinstance(req_record_id, str), "记录编号无效。")
        req_record_id = req_record_id.strip() or None
    req_ext_child = d.get("externalChildId")
    if not req_record_id and isinstance(req_ext_child, str) and req_ext_child.strip():
        ext_cid = validate_external_id(req_ext_child, "externalChildId")
        with db() as c:
            ext_owner = resolve_owner_by_external_child_id(c, ext_cid)
            req_record_id = latest_record_id_for_owner(c, ext_owner)
    raw_source = d.get("studentSource")
    student_source = raw_source if raw_source in ("page", "phone") else "page"

    student_record = None
    student_owner = None
    student_at = None
    student_history = None
    student_script = None
    student_meta = None
    external_ai_context = None
    scrub_names: list[str] = []
    switched_student = False
    mentioned_phone = extract_china_phone(msg)

    if mentioned_phone:
        tel_hash = phone(mentioned_phone)
        masked = mask_phone(mentioned_phone)
        matched_children = []
        seen_owners = set()
        with db() as c:
            for r in c.execute(
                "SELECT r.id, r.at, r.owner, o.name, r.payload FROM records r "
                "JOIN owners o ON r.owner=o.id WHERE o.phone=? "
                "ORDER BY r.at DESC, r.rowid DESC",
                (tel_hash,),
            ):
                if r["owner"] in seen_owners:
                    continue
                payload = unseal(r["payload"])
                if payload.get("simulation") or r["owner"].startswith("survey-v5:"):
                    continue
                seen_owners.add(r["owner"])
                cname = unseal(r["name"])
                scrub_names.append(cname)
                matched_children.append((r["id"], r["owner"], r["at"], cname, payload))
            if not matched_children:
                audit(ident, "chat_phone_miss", tel_hash)
                return {
                    "reply": f"未查到手机号 {masked} 对应的评测记录，请核对 11 位手机号是否输入正确，或确认家长是否已提交问卷。",
                    "student": None,
                    "candidates": [],
                }
            chosen = None
            if len(matched_children) == 1:
                chosen = matched_children[0]
            else:
                if req_record_id:
                    exact = [ch for ch in matched_children if ch[0] == req_record_id]
                    if len(exact) == 1:
                        chosen = exact[0]
                if chosen is None:
                    msg_fold = msg.casefold()
                    named = [ch for ch in matched_children if ch[3] and ch[3].casefold() in msg_fold]
                    if len(named) == 1:
                        chosen = named[0]
            if chosen is None:
                cands = [
                    _chat_student_meta(rid, nm, at_v, pay, source="phone", phone_masked=masked)
                    for rid, _own, at_v, nm, pay in matched_children
                ]
                audit(ident, "chat_phone_multi", tel_hash)
                return {
                    "reply": f"手机号 {masked} 名下查到 {len(cands)} 位孩子的评测记录，请先点选想了解的孩子，我马上结合他的原始记录为您解答。",
                    "student": None,
                    "candidates": cands,
                }
            rid, own_id, student_at, cname, student_record = chosen
            student_owner = own_id
            switched_student = bool(req_record_id and req_record_id != rid)
            student_history = owner_record_history(c, own_id)
            student_meta = _chat_student_meta(rid, cname, student_at, student_record, source="phone", phone_masked=masked)
            raw_ext = load_external_context_by_owner(c, own_id)
        student_script = cached_script(student_meta["recordId"])
    elif req_record_id:
        with db() as c:
            row = c.execute(
                "SELECT r.id, r.at, r.owner, o.name, o.phone, r.payload FROM records r "
                "JOIN owners o ON r.owner=o.id WHERE r.id=?",
                (req_record_id,),
            ).fetchone()
            check(row is not None, 404, "未找到该学生的评测记录。")
            student_record = unseal(row["payload"])
            student_owner = row["owner"]
            student_at = row["at"]
            cname = unseal(row["name"])
            scrub_names.append(cname)
            phone_masked = ""
            if student_source == "phone" and row["phone"]:
                crow = c.execute("SELECT number FROM contacts WHERE lookup=?", (row["phone"],)).fetchone()
                if crow:
                    raw_num = unseal(crow["number"]) if isinstance(crow["number"], (bytes, memoryview)) else str(crow["number"])
                    phone_masked = mask_phone(raw_num)
            student_history = owner_record_history(c, row["owner"])
            student_meta = _chat_student_meta(
                row["id"],
                cname,
                row["at"],
                student_record,
                source=student_source,
                phone_masked=phone_masked,
            )
            raw_ext = load_external_context_by_owner(c, row["owner"])
        student_script = cached_script(student_meta["recordId"])
    elif not imgs and looks_like_nickname_student_query(msg):
        audit(ident, "chat_nickname_prompt", "general")
        return {
            "reply": NICKNAME_PROMPT_REPLY,
            "student": None,
            "candidates": [],
        }
    else:
        raw_ext = None

    if student_record is not None and raw_ext:
        rec_dob_for_ext = (student_record.get("answers") or {}).get("dob") or (student_record.get("archive") or {}).get("dob")
        external_ai_context = extract_ai_safe_external_context(
            raw_ext, scrub_names=tuple(scrub_names), dob=rec_dob_for_ext
        ) or None

    overrides = speech_overrides()
    result_view = (
        teacher_result_view(student_record.get("result") or {}, student_record)
        if student_record is not None
        else None
    )
    try:
        reply = ask_profile_assistant(
            msg,
            images_b64=imgs,
            history=[] if switched_student else hist,
            student_record=student_record,
            student_at=student_at,
            result_view=result_view,
            record_history=student_history,
            cached_script=student_script,
            external_ai_context=external_ai_context,
            overrides=overrides,
            scrub_names=tuple(scrub_names),
        )
    except RuntimeError as exc:
        logger.warning("AI 分型助手返回业务失败: %s", exc)
        raise HTTPException(503, str(exc)) from exc
    except Exception:
        logger.exception("AI 分型助手调用失败")
        raise HTTPException(503, "分型助手暂时无法响应，请稍后重试。")

    if msg and not is_refusal_reply(reply):
        rec_dob = (
            ((student_record.get("answers") or {}).get("dob") or (student_record.get("archive") or {}).get("dob"))
            if student_record is not None
            else None
        )
        _record_chat_question(
            "student" if student_record is not None else "general",
            msg,
            scrub_names=scrub_names,
            dob=rec_dob,
        )

    audit(ident, "chat", student_meta["recordId"] if student_meta else "general")
    return {
        "reply": reply,
        "student": student_meta,
        "candidates": [],
    }


@app.post(API + "script")
def teacher_script(req: Request, d: dict):
    check(teacher_view(d), 403, "请登录教师查询站。")
    whoid, info = who(req, "teacher")
    scope = listing_scope(d)
    need(type(d.get("id")) is str, "请检查记录编号。")
    regenerate = d.get("regenerate") is True
    with db() as c:
        row = fetch_authorized_record(c, d, scope, True, whoid, staff_info=info)
        check(row, 404, "未找到该记录。")
        record_id = row["id"]
        record_owner = row["owner"]
        record_data = unseal(row["payload"])

    if not regenerate:
        stored = cached_script(record_id)
        if stored is not None:
            return hydrate_script(stored, vote_stats(whoid), overrides=speech_overrides())

    if not permits_script(record_data):
        return {"supported": False, "version": SCRIPT_VERSION, "items": []}

    check(
        has_teacher_permission(info, "chat:use"),
        403,
        "当前账号仅支持查阅已生成内容，无权触发或重新生成解读。",
    )

    saved_fresh = False
    with script_lock(record_id):
        if not regenerate:
            stored = cached_script(record_id)
            if stored is not None:
                return hydrate_script(stored, vote_stats(whoid), overrides=speech_overrides())
        rate(req, "script", 60, subject=whoid)
        if not script_pool.acquire(timeout=30):
            raise HTTPException(503, "当前同时生成的解读较多，请稍后重试。")
        try:
            generated = evaluate_student_script(record_data)
        except Exception:
            logger.exception("本生话术生成失败 record_id=%s", record_id)
            raise HTTPException(503, "本生话术暂时无法生成，请稍后重试。")
        finally:
            script_pool.release()
        if not generated.get("partial"):
            with db() as c:
                c.execute(
                    "INSERT INTO scripts(record_id, version, at, payload) VALUES(?,?,?,?) "
                    "ON CONFLICT(record_id) DO UPDATE SET version=excluded.version, at=excluded.at, payload=excluded.payload",
                    (record_id, SCRIPT_VERSION, stamp(), seal(generated)),
                )
                ext_meta = load_external_context_by_owner(c, record_owner)
            saved_fresh = True
    if saved_fresh:
        emit_webhook(
            "script.generated",
            {
                "recordId": record_id,
                "externalChildId": (ext_meta or {}).get("externalChildId") or "",
                "externalFamilyId": (ext_meta or {}).get("externalFamilyId") or "",
                "version": SCRIPT_VERSION,
                "itemCount": len(generated.get("items") or []),
            },
        )
    audit(whoid, "script", record_id)
    return hydrate_script(generated, vote_stats(whoid), overrides=speech_overrides())


def render_file(record, file_row, request, actor, staff, viewing, thumb, preview):
    meta = unseal(file_row["info"])
    fid = request["file"]
    ext = meta["name"].rsplit(".", 1)[-1].lower()
    if viewing:
        page = request.get("workPage", request.get("view"))
        if record.get("archive"):
            rendition = meta.pop("_preview", None)
            check(staff and "view" in request and meta.get("view") and meta.get("id") == fid
                  and meta in record["files"], 404, "未找到材料。")
            pages = meta["pages"]
            ext = meta["view"]
            mode = "thumbnail" if thumb else f"page-{page}" if ext == "pdf" else None
        else:
            check(meta["kind"] == "art" and meta.get("id") == fid
                  and any(f["id"] == fid and f["kind"] == "art" for f in record["files"]),
                  404, "未找到作品。")
            pages = len(meta.get("parts", ()))
            rendition = None
            mode = "work-thumb" if thumb else f"work-{page}"
        need(type(page) is int and 1 <= page <= pages, "请核对页码。")
        if staff:
            audit(actor, "preview", fid)
        raw = base64.b64decode(rendition, validate=True) if rendition else BOX.decrypt(file_row["data"])
        if mode:
            raw = base64.b64decode(process(raw, ext, mode, False)["image"], validate=True)
        return Response(raw, media_type="application/octet-stream")
    if preview:
        check(not record.get("archive"), 404, "请使用原件预览。")
        check(meta["kind"] == "report", 404, "未找到报告。")
        audit(actor, "preview", fid)
        return process(BOX.decrypt(file_row["data"]), ext, "preview", False)
    if staff:
        audit(actor, "file", fid)
    return Response(
        BOX.decrypt(file_row["data"]),
        media_type="application/octet-stream",
        headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(meta["name"], safe="")},
    )


@app.post(API + "remove")
def remove(req: Request, d: dict):
    sub, info = who(req)
    need(type(d.get("id")) is str, "请检查记录编号。")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        record = c.execute(
            "SELECT payload FROM records WHERE id=? AND owner=?", (d["id"], sub)
        ).fetchone()
        check(
            record and (info.get("ssoAuth") is True or on_origin(req, c, sub, unseal(record[0]))),
            404,
            "未找到该记录。",
        )
        ext_meta = load_external_context_by_owner(c, sub)
        c.execute("DELETE FROM docs WHERE entry=? AND owner=?", (d["id"], sub))
        c.execute("DELETE FROM scripts WHERE record_id=?", (d["id"],))
        c.execute("DELETE FROM records WHERE id=? AND owner=?", (d["id"], sub))
    emit_webhook(
        "record.deleted",
        {
            "recordId": d["id"],
            "externalChildId": (ext_meta or {}).get("externalChildId") or "",
            "externalFamilyId": (ext_meta or {}).get("externalFamilyId") or "",
        },
    )
    return {}


# ---------------------------------------------------------------------------
# Third-Party Server-to-Server Integration API (`/learning-profile/integration/v1/*`)
# Fail-closed (404) when `PROFILE_INTEGRATION_TOKEN` / `_FILE` is unset.
# ---------------------------------------------------------------------------


def require_integration_auth(req: Request) -> None:
    expected = integration_token()
    if not expected:
        raise HTTPException(404)
    if not verify_bearer_token(req.headers.get("authorization"), expected):
        raise HTTPException(401, "集成接口鉴权失败。")


def _format_integration_record(
    c,
    row,
    *,
    scope: str = "summary",
    include_phone: bool = False,
    overrides=None,
    payload=None,
):
    payload = payload if payload is not None else unseal(row["payload"])
    view = plain_result_view(payload.get("result") or {}, payload)
    ordered = view.get("types") or []
    summary = teacher_summary(payload)
    eng = owner_engagement_map(c, [row["owner"]]).get(
        row["owner"],
        {"onlineSeconds": 0, "resultVisits": 0, "lastActiveAt": 0, "lastVisitAt": 0},
    )
    ext = load_external_context_by_owner(c, row["owner"])
    ext_fam = (ext or {}).get("externalFamilyId") or ""
    if not ext_fam and row["phone"]:
        fam_row = c.execute(
            "SELECT el.external_family_id FROM external_links el "
            "JOIN owners o2 ON el.owner=o2.id "
            "WHERE o2.phone=? AND el.external_family_id<>'' ORDER BY el.updated_at DESC LIMIT 1",
            (row["phone"],),
        ).fetchone()
        if fam_row:
            ext_fam = fam_row["external_family_id"]
    raw_phone = None
    if row["phone"]:
        crow = c.execute("SELECT number FROM contacts WHERE lookup=?", (row["phone"],)).fetchone()
        if crow:
            raw_phone = contact_number(row["phone"], crow["number"])
    script_row = c.execute(
        "SELECT version, payload FROM scripts WHERE record_id=?",
        (row["id"],),
    ).fetchone()
    has_script = bool(script_row and script_row["version"] == SCRIPT_VERSION)
    out = {
        "recordId": row["id"],
        "at": row["at"],
        "name": unseal(row["name"]),
        "externalChildId": (ext or {}).get("externalChildId") or "",
        "externalFamilyId": ext_fam,
        "grade": summary.get("grade") or "",
        "schoolType": summary.get("schoolType") or "",
        "dob": summary.get("dob") or "",
        "types": ordered,
        "primaryType": ordered[0] if ordered else None,
        "twicePair": view.get("twicePair"),
        "diagnoses": summary.get("diagnoses") or [],
        "parentCards": parent_cards(view, payload, overrides=overrides),
        "engagement": eng,
        "hasCachedScript": has_script,
    }
    if raw_phone:
        out["phoneMasked"] = mask_phone(raw_phone)
        if include_phone and integration_allow_phone():
            out["phone"] = raw_phone
    if scope == "full":
        out["answers"] = payload.get("answers") or {}
        out["result"] = view
        out["verifiedReports"] = payload.get("verifiedReports") or []
        out["works"] = payload.get("works") or []
        out["typeScripts"] = type_script_view(ordered, overrides=overrides)
        if has_script:
            try:
                out["studentScript"] = hydrate_script(unseal(script_row["payload"]), {}, overrides=overrides)
            except Exception:
                out["studentScript"] = None
        else:
            out["studentScript"] = None
        if ext:
            out["externalContext"] = {
                "tags": ext.get("tags") or [],
                "displayFields": ext.get("displayFields") or {},
                "aiFields": ext.get("aiFields") or {},
                "updatedAt": ext.get("updatedAt") or 0,
            }
    return out


@app.put(INTEGRATION_API + "students/{external_child_id}/context")
def integration_put_context(req: Request, external_child_id: str, d: dict):
    require_integration_auth(req)
    cid = validate_external_id(external_child_id, "externalChildId")
    ctx = validate_external_context_payload(d)
    now = stamp()
    stored_ctx = {
        "externalFamilyId": ctx["externalFamilyId"],
        "name": ctx["name"],
        "tags": ctx["tags"],
        "displayFields": ctx["displayFields"],
        "aiFields": ctx["aiFields"],
    }
    match_phone_hash = ""
    match_family_hash = ""
    if ctx["phone"] and ctx["name"]:
        match_phone_hash = phone(ctx["phone"])
        match_family_hash = digest(match_phone_hash + "|" + ctx["name"].casefold())
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        existing = c.execute(
            "SELECT owner, external_family_id FROM external_links WHERE external_child_id=?",
            (cid,),
        ).fetchone()
        linked_owner = existing["owner"] if existing and existing["owner"] else None
        ext_fam = ctx["externalFamilyId"] or (existing["external_family_id"] if existing else "")
        if not linked_owner and match_phone_hash and match_family_hash:
            matches = c.execute(
                "SELECT id FROM owners WHERE family=? AND phone=? LIMIT 2",
                (match_family_hash, match_phone_hash),
            ).fetchall()
            if len(matches) == 1:
                linked_owner = matches[0]["id"]
        c.execute(
            "INSERT INTO external_links(external_child_id, owner, external_family_id, context, updated_at, match_phone, match_family) "
            "VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(external_child_id) DO UPDATE SET "
            "owner=COALESCE(external_links.owner, excluded.owner), "
            "external_family_id=CASE WHEN excluded.external_family_id<>'' THEN excluded.external_family_id ELSE external_links.external_family_id END, "
            "context=excluded.context, "
            "updated_at=excluded.updated_at, "
            "match_phone=CASE WHEN excluded.match_phone<>'' THEN excluded.match_phone ELSE external_links.match_phone END, "
            "match_family=CASE WHEN excluded.match_family<>'' THEN excluded.match_family ELSE external_links.match_family END",
            (cid, linked_owner, ext_fam, seal(stored_ctx), now, match_phone_hash, match_family_hash),
        )
        final_owner = c.execute(
            "SELECT owner FROM external_links WHERE external_child_id=?",
            (cid,),
        ).fetchone()["owner"]
    return {
        "ok": True,
        "externalChildId": cid,
        "externalFamilyId": ext_fam,
        "linked": bool(final_owner),
        "updatedAt": now,
    }


@app.get(INTEGRATION_API + "students/{external_child_id}/context")
def integration_get_context(req: Request, external_child_id: str):
    require_integration_auth(req)
    cid = validate_external_id(external_child_id, "externalChildId")
    with db() as c:
        row = c.execute(
            "SELECT external_child_id, owner, external_family_id, context, updated_at "
            "FROM external_links WHERE external_child_id=?",
            (cid,),
        ).fetchone()
    check(row is not None, 404, "未找到该外部学生的补充档案。")
    ctx = unseal(row["context"]) if row["context"] else {}
    return {
        "externalChildId": row["external_child_id"],
        "externalFamilyId": row["external_family_id"] or ctx.get("externalFamilyId") or "",
        "linked": bool(row["owner"]),
        "name": ctx.get("name") or "",
        "tags": list(ctx.get("tags") or ()),
        "displayFields": dict(ctx.get("displayFields") or {}),
        "aiFields": dict(ctx.get("aiFields") or {}),
        "updatedAt": int(row["updated_at"] or 0),
    }


@app.delete(INTEGRATION_API + "students/{external_child_id}/context")
def integration_delete_context(req: Request, external_child_id: str, unlink: bool = False):
    require_integration_auth(req)
    cid = validate_external_id(external_child_id, "externalChildId")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(
            "SELECT owner, context FROM external_links WHERE external_child_id=?",
            (cid,),
        ).fetchone()
        if not row:
            return {"ok": True, "deleted": False, "unlinked": False}
        if unlink or not row["owner"]:
            c.execute("DELETE FROM external_links WHERE external_child_id=?", (cid,))
            return {"ok": True, "deleted": True, "unlinked": True}
        had_ctx = row["context"] is not None
        c.execute(
            "UPDATE external_links SET context=NULL, updated_at=? WHERE external_child_id=?",
            (stamp(), cid),
        )
        return {"ok": True, "deleted": had_ctx, "unlinked": False}


@app.get(INTEGRATION_API + "students/{external_child_id}/latest")
def integration_student_latest(
    req: Request,
    external_child_id: str,
    scope: str = "summary",
    includePhone: bool = False,
):
    require_integration_auth(req)
    cid = validate_external_id(external_child_id, "externalChildId")
    need(scope in ("summary", "full"), "scope 仅支持 summary 或 full。")
    overrides = speech_overrides()
    with db() as c:
        owner_id = resolve_owner_by_external_child_id(c, cid)
        check(owner_id is not None, 404, "未找到该外部学生的关联记录。")
        rows = c.execute(
            "SELECT r.rowid AS rid, r.id, r.owner, r.at, r.payload, o.name, o.phone "
            "FROM records r JOIN owners o ON r.owner=o.id "
            "WHERE r.owner=? ORDER BY r.at DESC, r.rowid DESC",
            (owner_id,),
        ).fetchall()
        chosen_row = None
        chosen_payload = None
        for r in rows:
            p = unseal(r["payload"])
            if p.get("simulation"):
                continue
            chosen_row = r
            chosen_payload = p
            break
        check(chosen_row is not None, 404, "该学生尚未提交评测。")
        item = _format_integration_record(
            c,
            chosen_row,
            scope=scope,
            include_phone=includePhone,
            overrides=overrides,
            payload=chosen_payload,
        )
        hist = owner_record_history(c, owner_id, skip_simulation=True)
    return {"record": item, "history": hist}


@app.get(INTEGRATION_API + "records")
def integration_list_records(
    req: Request,
    since: int | None = None,
    until: int | None = None,
    limit: int = 50,
    cursor: str | None = None,
    order: str = "asc",
    scope: str = "summary",
    externalChildId: str | None = None,
    externalFamilyId: str | None = None,
    phoneQuery: str | None = None,
    includePhone: bool = False,
):
    require_integration_auth(req)
    need(scope in ("summary", "full"), "scope 仅支持 summary 或 full。")
    need(order in ("asc", "desc"), "order 仅支持 asc 或 desc。")
    page_size = max(1, min(100, int(limit)))
    raw_phone_q = phoneQuery or req.query_params.get("phone")
    base_where = ["r.owner NOT LIKE 'survey-v5:%'"]
    base_params: list = []
    if since is not None:
        base_where.append("r.at>=?")
        base_params.append(int(since))
    if until is not None:
        base_where.append("r.at<?")
        base_params.append(int(until))
    cur_pos: tuple[int, int] | None = None
    if cursor:
        parts = cursor.split(":", 1)
        need(len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit(), "cursor 格式无效。")
        cur_pos = (int(parts[0]), int(parts[1]))
    if externalChildId:
        cid = validate_external_id(externalChildId, "externalChildId")
        base_where.append("r.owner IN (SELECT owner FROM external_links WHERE external_child_id=? AND owner IS NOT NULL)")
        base_params.append(cid)
    if externalFamilyId:
        fid = validate_external_id(externalFamilyId, "externalFamilyId")
        syn_fam_phone = digest("sso-family:" + fid)
        base_where.append(
            "(r.owner IN (SELECT owner FROM external_links WHERE external_family_id=? AND owner IS NOT NULL) "
            "OR o.phone=? "
            "OR o.phone IN (SELECT o2.phone FROM owners o2 JOIN external_links el ON el.owner=o2.id "
            "WHERE el.external_family_id=? AND el.owner IS NOT NULL))"
        )
        base_params.extend([fid, syn_fam_phone, fid])
    if raw_phone_q:
        base_where.append("o.phone=?")
        base_params.append(phone(raw_phone_q))

    direction = "ASC" if order == "asc" else "DESC"
    cursor_clause = "(r.at>? OR (r.at=? AND r.rowid>?))" if order == "asc" else "(r.at<? OR (r.at=? AND r.rowid<?))"
    overrides = speech_overrides()
    items = []
    next_cursor = None
    real_collected: list[tuple] = []
    batch_limit = max(page_size + 1, 20)
    with db() as c:
        scan_pos = cur_pos
        while len(real_collected) <= page_size:
            where = list(base_where)
            params = list(base_params)
            if scan_pos is not None:
                where.append(cursor_clause)
                params.extend([scan_pos[0], scan_pos[0], scan_pos[1]])
            sql = (
                "SELECT r.rowid AS rid, r.id, r.owner, r.at, r.payload, o.name, o.phone "
                "FROM records r JOIN owners o ON r.owner=o.id "
                "WHERE " + " AND ".join(where) + f" ORDER BY r.at {direction}, r.rowid {direction} LIMIT ?"
            )
            batch = c.execute(sql, (*params, batch_limit)).fetchall()
            if not batch:
                break
            for row in batch:
                payload = unseal(row["payload"])
                if payload.get("simulation"):
                    continue
                real_collected.append((row, payload))
                if len(real_collected) > page_size:
                    break
            if len(batch) < batch_limit:
                break
            last_raw = batch[-1]
            scan_pos = (last_raw["at"], last_raw["rid"])
        has_more = len(real_collected) > page_size
        page_entries = real_collected[:page_size]
        for row, payload in page_entries:
            items.append(
                _format_integration_record(
                    c,
                    row,
                    scope=scope,
                    include_phone=includePhone,
                    overrides=overrides,
                    payload=payload,
                )
            )
        if has_more and page_entries:
            last_row = page_entries[-1][0]
            next_cursor = f"{last_row['at']}:{last_row['rid']}"
    return {
        "items": items,
        "count": len(items),
        "hasMore": bool(next_cursor),
        "nextCursor": next_cursor,
    }


@app.post(INTEGRATION_API + "sessions/revoke")
def integration_revoke_sessions(req: Request, d: dict):
    require_integration_auth(req)
    raw_list: list[str] = []
    if isinstance(d.get("subject"), str) and d["subject"].strip():
        raw_list.append(d["subject"].strip())
    if isinstance(d.get("subjects"), list):
        for s in d["subjects"]:
            if isinstance(s, str) and s.strip():
                raw_list.append(s.strip())
    need(1 <= len(raw_list) <= 50, "请提供 1 至 50 个待注销的 subject。")
    targets: list[str] = []
    for raw in raw_list:
        val = validate_external_id(raw, "subject")
        targets.append(val)
        if not val.startswith("sso:"):
            targets.append("sso:" + val)
    targets = list(dict.fromkeys(targets))
    q_marks = ",".join("?" * len(targets))
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        revoked = c.execute(
            f"DELETE FROM sessions WHERE subject IN ({q_marks}) "
            f"OR token IN (SELECT token FROM sso_sessions WHERE sso_subject IN ({q_marks}))",
            tuple(targets) + tuple(targets),
        ).rowcount
        c.execute(f"DELETE FROM sso_sessions WHERE sso_subject IN ({q_marks})", tuple(targets))
    return {"ok": True, "revoked": int(revoked)}


app.include_router(
    build_engine_router(
        ENGINE_API.rstrip("/"),
        process_fn=process,
        overrides_fn=speech_overrides,
        script_pool=script_pool,
    )
)
