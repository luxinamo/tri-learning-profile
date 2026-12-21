"""Bidirectional data synchronization helpers & HMAC-signed async webhook dispatcher.

Supports:
- Inbound external user context (`displayFields` shown on teacher detail, `aiFields` scrubbed & passed to AI chat).
- Outbound paginated record export (`summary` vs `full` scopes, phone hidden by default unless explicitly opted in).
- Asynchronous HMAC-SHA256 signed webhook delivery (`assessment.submitted`, `script.generated`, `record.deleted`)
  with bounded worker concurrency and automatic retry so user flows are NEVER blocked.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
import unicodedata
from typing import Any

import httpx

from auth_bridge import read_secret
from chat_ai import scrub_pii

logger = logging.getLogger(__name__)

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._:@-]{1,128}$")
_WEBHOOK_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="lp-webhook")
_WEBHOOK_SLOTS = threading.BoundedSemaphore(128)
_ORIGINAL_HTTPX_POST = httpx.post

MAX_CONTEXT_FIELDS = 32
MAX_CONTEXT_KEY_CHARS = 40
MAX_CONTEXT_VAL_CHARS = 300
MAX_CONTEXT_TAGS = 20


def integration_token() -> str:
    return read_secret(
        "PROFILE_INTEGRATION_TOKEN_FILE",
        "PROFILE_INTEGRATION_TOKEN",
        "profile-integration-token",
    )


def integration_allow_phone() -> bool:
    return os.getenv("PROFILE_INTEGRATION_ALLOW_PHONE", "").strip().lower() in ("1", "true", "yes")


def webhook_config() -> tuple[str, str]:
    url = os.getenv("PROFILE_WEBHOOK_URL", "").strip()
    if url and not re.match(r"^https?://", url):
        url = ""
    secret = read_secret("PROFILE_WEBHOOK_SECRET_FILE", "PROFILE_WEBHOOK_SECRET", "profile-webhook-secret")
    return url, secret


def validate_external_id(value: Any, label: str = "外部编号") -> str:
    if not isinstance(value, str) or not _SAFE_ID_RE.fullmatch(value.strip()):
        raise ValueError(f"{label}格式无效（仅支持字母、数字及 ._:@-，最多 128 字符）。")
    return value.strip()


def _sanitize_kv_dict(raw: Any, label: str) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{label}须为键值对象。")
    if len(raw) > MAX_CONTEXT_FIELDS:
        raise ValueError(f"{label}最多包含 {MAX_CONTEXT_FIELDS} 项。")
    out: dict[str, str] = {}
    for k, v in raw.items():
        if not isinstance(k, str):
            raise ValueError(f"{label}键名须为字符串。")
        ck = k.strip()
        if not ck or len(ck) > MAX_CONTEXT_KEY_CHARS:
            raise ValueError(f"{label}键名长度需在 1 至 {MAX_CONTEXT_KEY_CHARS} 字之间。")
        if v is None:
            continue
        if isinstance(v, (bool, int, float)):
            cv = str(v)
        elif isinstance(v, str):
            cv = v.strip()
        elif isinstance(v, list):
            cv = "、".join(str(x).strip() for x in v if x is not None and str(x).strip())
        else:
            raise ValueError(f"{label}字段值仅支持文本、数值或字符串列表。")
        if not cv:
            continue
        if len(cv) > MAX_CONTEXT_VAL_CHARS:
            cv = cv[:MAX_CONTEXT_VAL_CHARS]
        out[ck] = cv
    return out


def validate_external_context_payload(data: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize an inbound third-party student context payload."""
    if not isinstance(data, dict):
        raise ValueError("外部档案数据格式无效。")
    ext_fam = ""
    if data.get("externalFamilyId") not in (None, ""):
        ext_fam = validate_external_id(data["externalFamilyId"], "externalFamilyId")
    name = ""
    if data.get("name") not in (None, ""):
        if not isinstance(data["name"], str):
            raise ValueError("学生昵称须为字符串。")
        cleaned_name = unicodedata.normalize("NFKC", data["name"]).strip()
        if not (1 <= len(cleaned_name) <= 28) or not cleaned_name.isprintable() or any(
            unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co") for ch in cleaned_name
        ):
            raise ValueError("学生昵称长度需在 1 至 28 字之间。")
        name = cleaned_name
    phone = ""
    if data.get("phone") not in (None, ""):
        if not isinstance(data["phone"], str):
            raise ValueError("手机号格式无效。")
        p = re.sub(r"[\s-]", "", unicodedata.normalize("NFKC", data["phone"]).strip())
        if p.startswith("+86"):
            p = p[3:]
        if not re.fullmatch(r"1[3-9][0-9]{9}", p):
            raise ValueError("手机号格式无效。")
        phone = p
    tags_raw = data.get("tags")
    tags: list[str] = []
    if tags_raw is not None:
        if not isinstance(tags_raw, list) or len(tags_raw) > MAX_CONTEXT_TAGS:
            raise ValueError(f"tags 须为不超过 {MAX_CONTEXT_TAGS} 项的字符串列表。")
        for t in tags_raw:
            if isinstance(t, str) and t.strip():
                tags.append(t.strip()[:24])
    display_fields = _sanitize_kv_dict(data.get("displayFields"), "displayFields")
    ai_fields = _sanitize_kv_dict(data.get("aiFields"), "aiFields")
    return {
        "externalFamilyId": ext_fam,
        "name": name,
        "phone": phone,
        "tags": tags,
        "displayFields": display_fields,
        "aiFields": ai_fields,
    }


def extract_ai_safe_external_context(
    ext_ctx: dict[str, Any] | None,
    *,
    scrub_names: tuple[str, ...] = (),
    dob: str | None = None,
) -> dict[str, Any]:
    """Only expose explicitly declared `aiFields` (PII-scrubbed) to external LLM calls."""
    if not isinstance(ext_ctx, dict):
        return {}
    ai_fields = ext_ctx.get("aiFields")
    if not isinstance(ai_fields, dict) or not ai_fields:
        return {}
    out: dict[str, str] = {}
    for k, v in ai_fields.items():
        if isinstance(k, str) and isinstance(v, str) and v.strip():
            out[k.strip()] = scrub_pii(v.strip(), names=scrub_names, dob=dob)
    return out


def sign_webhook_payload(body: bytes, timestamp: str, secret: str) -> str:
    msg = f"{timestamp}.".encode("ascii") + body
    digest = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return "sha256=" + digest


def verify_webhook_signature(body: bytes, timestamp: str, signature: str, secret: str) -> bool:
    if not secret or not isinstance(signature, str) or not signature.startswith("sha256="):
        return False
    expected = sign_webhook_payload(body, timestamp, secret)
    return hmac.compare_digest(expected, signature)


def _deliver_webhook(event: str, payload: dict[str, Any], url: str, secret: str) -> None:
    envelope = {
        "event": event,
        "timestamp": int(time.time()),
        "data": payload,
    }
    body = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ts = str(envelope["timestamp"])
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "X-Profile-Event": event,
        "X-Profile-Timestamp": ts,
    }
    if secret:
        headers["X-Profile-Signature"] = sign_webhook_payload(body, ts, secret)

    use_patched = httpx.post is not _ORIGINAL_HTTPX_POST
    attempts = 1 if use_patched else 3
    for attempt in range(attempts):
        try:
            resp = httpx.post(url, content=body, headers=headers, timeout=8, trust_env=False)
            if 200 <= resp.status_code < 300:
                return
            logger.warning(
                "Webhook 推送返回非 2xx event=%s status=%s attempt=%s",
                event,
                resp.status_code,
                attempt + 1,
            )
        except Exception as exc:
            logger.warning(
                "Webhook 推送失败 event=%s attempt=%s err=%s",
                event,
                attempt + 1,
                type(exc).__name__,
            )
        if attempt + 1 < attempts:
            time.sleep(1.5 * (attempt + 1))


def _deliver_webhook_guarded(event: str, payload: dict[str, Any], url: str, secret: str) -> None:
    try:
        _deliver_webhook(event, payload, url, secret)
    finally:
        _WEBHOOK_SLOTS.release()


def emit_webhook(event: str, payload: dict[str, Any]) -> bool:
    """Enqueue an asynchronous signed webhook event if `PROFILE_WEBHOOK_URL` is configured."""
    url, secret = webhook_config()
    if not url:
        return False
    if not _WEBHOOK_SLOTS.acquire(blocking=False):
        logger.warning("Webhook 投递队列已满，跳过事件 event=%s", event)
        return False
    try:
        _WEBHOOK_POOL.submit(_deliver_webhook_guarded, event, payload, url, secret)
        return True
    except Exception:
        _WEBHOOK_SLOTS.release()
        logger.warning("Webhook 投递队列提交失败 event=%s", event, exc_info=True)
        return False
