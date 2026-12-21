"""Pluggable identity & RBAC bridge separating authentication from core business logic.

Modes (`PROFILE_AUTH_MODE` env var):
- `tri_builtin` (default): Preserves existing Tri-Iron parent phone+nickname & 8121 teacher auth.
- `external`: Third-party portal owns all user login (password, SMS OTP, WeCom, etc.) and RBAC;
  exchanges short-lived HMAC-SHA256 signed SSO tickets for local sessions.
- `hybrid`: Supports both built-in auth and external SSO ticket exchange during migration.

Zero third-party crypto packages needed beyond stdlib (`hmac`, `hashlib`, `base64`, `json`).
Fail-closed by default: when no SSO secret is configured, ticket verification always rejects.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import time
from typing import Any

VALID_AUTH_MODES = frozenset({"tri_builtin", "external", "hybrid"})
VALID_STAFF_PERMISSIONS = frozenset({
    "records:read",
    "chat:use",
    "speeches:edit",
})
ROLE_PERMISSION_PRESETS: dict[str, tuple[str, ...]] = {
    "staff": ("records:read", "chat:use"),
    "teacher": ("records:read", "chat:use"),
    "admin": ("records:read", "chat:use", "speeches:edit"),
}
MAX_TICKET_TTL_SEC = 600
CLOCK_SKEW_SEC = 30
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._:@-]{1,128}$")
_PHONE_RE = re.compile(r"^1[3-9][0-9]{9}$")


@dataclass(frozen=True)
class Principal:
    """Unified authenticated identity consumed by core business routes."""

    actor: str  # "parent" | "staff"
    subject: str
    name: str
    permissions: tuple[str, ...] = ()
    phone: str = ""
    external_family_id: str = ""
    external_child_id: str = ""
    issuer: str = ""
    jti: str = ""
    exp: int = 0

    @property
    def is_admin(self) -> bool:
        return self.actor == "staff" and "speeches:edit" in self.permissions

    def has_permission(self, perm: str) -> bool:
        return perm in self.permissions


def auth_mode() -> str:
    raw = os.getenv("PROFILE_AUTH_MODE", "tri_builtin").strip().lower()
    return raw if raw in VALID_AUTH_MODES else "tri_builtin"


def read_secret(env_file: str, env_inline: str, cred_name: str = "") -> str:
    """Read a secret from systemd credential file, explicit file env, or inline env (never hardcoded)."""
    file_path = os.getenv(env_file, "").strip()
    if file_path:
        p = Path(file_path)
        if p.is_file():
            return p.read_text(encoding="utf-8").strip()
    if cred_name:
        cred_dir = os.getenv("CREDENTIALS_DIRECTORY", "").strip()
        if cred_dir:
            p = Path(cred_dir) / cred_name
            if p.is_file():
                return p.read_text(encoding="utf-8").strip()
    return os.getenv(env_inline, "").strip()


def sso_secret() -> str:
    return read_secret("PROFILE_SSO_SECRET_FILE", "PROFILE_SSO_SECRET", "profile-sso-secret")


def sso_enabled() -> bool:
    return auth_mode() in ("external", "hybrid") and bool(sso_secret())


def builtin_login_allowed() -> bool:
    return auth_mode() in ("tri_builtin", "hybrid")


def embed_origins() -> tuple[str, ...]:
    """Allowlisted host origins permitted to embed this app in an iframe (`PROFILE_EMBED_ORIGINS`)."""
    raw = os.getenv("PROFILE_EMBED_ORIGINS", "").strip()
    if not raw:
        return ()
    out: list[str] = []
    for part in re.split(r"[\s,]+", raw):
        origin = part.strip().rstrip("/")
        if re.fullmatch(r"https?://[A-Za-z0-9.-]+(?::\d{1,5})?", origin):
            if origin not in out:
                out.append(origin)
    return tuple(out)


def embed_cross_site_cookie() -> bool:
    return os.getenv("PROFILE_EMBED_CROSS_SITE", "").strip().lower() in ("1", "true", "yes")


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    if not isinstance(segment, str) or not segment or len(segment) > 8192:
        raise ValueError("凭据编码无效。")
    pad = "=" * (-len(segment) % 4)
    try:
        return base64.urlsafe_b64decode(segment + pad)
    except Exception as exc:
        raise ValueError("凭据解码失败。") from exc


def sign_sso_ticket(payload: dict[str, Any], secret: str) -> str:
    """Create a compact HS256 JWT-compatible SSO ticket (`header.payload.signature`)."""
    if not secret:
        raise ValueError("SSO 签名密钥未配置。")
    header = {"alg": "HS256", "typ": "JWT"}
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


def verify_sso_ticket(
    ticket: str,
    *,
    secret: str | None = None,
    now_ts: int | None = None,
    expected_issuer: str | None = None,
) -> Principal:
    """Verify an external HS256 SSO ticket and convert it into a normalized Principal."""
    key = secret if secret is not None else sso_secret()
    if not key:
        raise ValueError("未启用外部统一认证。")
    if not isinstance(ticket, str) or ticket.count(".") != 2:
        raise ValueError("认证票据格式无效。")
    raw_t = ticket.strip()
    if not raw_t.isascii():
        raise ValueError("认证票据包含非法字符。")
    h_b64, p_b64, s_b64 = raw_t.split(".")
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    expected_sig = hmac.new(key.encode("utf-8"), signing_input, hashlib.sha256).digest()
    got_sig = _b64url_decode(s_b64)
    if not hmac.compare_digest(expected_sig, got_sig):
        raise ValueError("认证票据签名无效。")

    try:
        header = json.loads(_b64url_decode(h_b64).decode("utf-8"))
        claims = json.loads(_b64url_decode(p_b64).decode("utf-8"))
    except Exception as exc:
        raise ValueError("认证票据内容无法解析。") from exc
    if not isinstance(header, dict) or header.get("alg") != "HS256":
        raise ValueError("不支持的签名算法。")
    if not isinstance(claims, dict):
        raise ValueError("认证票据载荷无效。")

    now = int(now_ts if now_ts is not None else time.time())
    exp = claims.get("exp")
    iat = claims.get("iat")
    if not isinstance(exp, int) or isinstance(exp, bool):
        raise ValueError("认证票据缺少有效过期时间。")
    if exp < now - CLOCK_SKEW_SEC:
        raise ValueError("认证票据已过期，请从原系统重新进入。")
    if isinstance(iat, int) and not isinstance(iat, bool):
        if iat > now + CLOCK_SKEW_SEC:
            raise ValueError("认证票据签发时间异常。")
        if exp - iat > MAX_TICKET_TTL_SEC:
            raise ValueError("认证票据有效期超出允许范围。")
    elif exp - now > MAX_TICKET_TTL_SEC + CLOCK_SKEW_SEC:
        raise ValueError("认证票据有效期超出允许范围。")

    req_iss = expected_issuer if expected_issuer is not None else os.getenv("PROFILE_SSO_ISSUER", "").strip()
    raw_iss = claims.get("iss")
    if raw_iss is not None and not isinstance(raw_iss, str):
        raise ValueError("认证票据签发方格式无效。")
    iss = (raw_iss or "").strip()
    if req_iss and iss != req_iss:
        raise ValueError("认证票据签发方不匹配。")

    raw_jti = claims.get("jti")
    jti = raw_jti.strip() if isinstance(raw_jti, str) else ""
    if not jti or not _SAFE_ID_RE.fullmatch(jti):
        raise ValueError("认证票据缺少有效一次性编号（jti）。")

    raw_actor = claims.get("actor")
    actor = raw_actor.strip().lower() if isinstance(raw_actor, str) else ""
    if actor not in ("parent", "staff"):
        raise ValueError("认证票据身份类型无效。")

    raw_sub = claims.get("sub")
    sub = raw_sub.strip() if isinstance(raw_sub, str) else ""
    if not sub or not _SAFE_ID_RE.fullmatch(sub):
        raise ValueError("认证票据缺少有效用户标识（sub）。")

    raw_name = claims.get("name")
    name = raw_name.strip() if isinstance(raw_name, str) else ""
    max_name = 28 if actor == "parent" else 40
    if not name or len(name) > max_name or not name.isprintable():
        raise ValueError(f"认证票据缺少有效显示名称（最多 {max_name} 字）。")

    raw_phone = claims.get("phone")
    if raw_phone is not None and not isinstance(raw_phone, str):
        raise ValueError("认证票据中的手机号格式无效。")
    phone = (raw_phone or "").strip()
    if phone and not _PHONE_RE.fullmatch(phone):
        raise ValueError("认证票据中的手机号格式无效。")

    raw_fam = claims.get("externalFamilyId")
    if raw_fam is not None and not isinstance(raw_fam, str):
        raise ValueError("externalFamilyId 格式无效。")
    ext_fam = (raw_fam or "").strip()
    if ext_fam and not _SAFE_ID_RE.fullmatch(ext_fam):
        raise ValueError("externalFamilyId 格式无效。")

    raw_child = claims.get("externalChildId")
    if raw_child is not None and not isinstance(raw_child, str):
        raise ValueError("externalChildId 格式无效。")
    ext_child = (raw_child or "").strip()
    if ext_child and not _SAFE_ID_RE.fullmatch(ext_child):
        raise ValueError("externalChildId 格式无效。")

    perms: list[str] = []
    if actor == "staff":
        raw_perms = claims.get("permissions")
        if isinstance(raw_perms, list):
            for p in raw_perms:
                if isinstance(p, str) and p in VALID_STAFF_PERMISSIONS and p not in perms:
                    perms.append(p)
        else:
            role_key = str(claims.get("role") or "staff").strip().lower()
            perms.extend(ROLE_PERMISSION_PRESETS.get(role_key, ()))
        if "records:read" not in perms:
            raise ValueError("当前后台账号未被授予访问权限（缺少 records:read）。")

    return Principal(
        actor=actor,
        subject=f"sso:{sub}",
        name=name,
        permissions=tuple(perms),
        phone=phone,
        external_family_id=ext_fam,
        external_child_id=ext_child,
        issuer=iss,
        jti=jti,
        exp=exp,
    )


def verify_bearer_token(auth_header: str | None, expected_token: str) -> bool:
    """Constant-time Bearer token comparison for S2S `/integration/v1/*` and `/engine/v1/*` APIs."""
    if not expected_token or not isinstance(auth_header, str):
        return False
    parts = auth_header.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return False
    return hmac.compare_digest(parts[1].strip(), expected_token)
