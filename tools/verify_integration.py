#!/usr/bin/env python3
"""Third-party deployment & post-upgrade self-check CLI for tri-learning-profile.

Usage:
  # 1. Offline contract self-test (no live server needed; uses isolated temp DB):
  python tools/verify_integration.py --self-test

  # 2. Live/staging instance check after `git pull` + restart:
  PROFILE_SSO_SECRET=... PROFILE_INTEGRATION_TOKEN=... PROFILE_ENGINE_TOKEN=... \
    python tools/verify_integration.py --base-url https://portal.example.com --origin https://portal.example.com
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import secrets
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from auth_bridge import sign_sso_ticket, sso_secret
from engine_api import engine_token
from integration_api import integration_token, sign_webhook_payload, verify_webhook_signature


def _sample_answers() -> dict:
    return {
        "scale": "four-v2",
        "dob": "2016-05-10",
        "sex": "男",
        "grade": "三年级",
        "hand": "右利手",
        "schoolType": "公办",
        "schoolLevel": "普通学校",
        "minutes": 120,
        "math": "70～89 分",
        "chinese": "70～89 分",
        "quiz": "大部分时候能做完",
        "goals": ["跟上学校进度"],
        "attention": "明确诊断",
        "diagnoses": [],
        "accept": True,
        "scores": {
            "calc": 1,
            "concept": 1,
            "word": 1,
            "read": 1,
            "write": 3,
            "listen": 1,
            "express": 1,
            "forget": 1,
            "mood": 1,
            "resist": 1,
            "school": 1,
            "rigid": 1,
            "start": 3,
            "focus": 4,
            "finish": 3,
            "absorb": 1,
            "repeat": 1,
            "logic": 2,
            "talk": 2,
            "topic": 1,
            "refuse": 1,
        },
        "detail": {
            "write": ["写字极慢"],
            "start": ["学习任务"],
            "focus": ["学习任务", "生活任务"],
            "finish": ["学习任务"],
        },
    }


def run_self_test() -> int:
    from cryptography.fernet import Fernet
    from fastapi.testclient import TestClient

    results: list[tuple[str, bool, str]] = []
    with tempfile.TemporaryDirectory(prefix="lp-verify-") as tmp:
        key_file = Path(tmp) / "profile-key"
        key_file.write_text(Fernet.generate_key().decode(), encoding="utf-8")
        sso_sec = "verify-sso-" + secrets.token_hex(16)
        int_tok = "verify-int-" + secrets.token_hex(16)
        eng_tok = "verify-eng-" + secrets.token_hex(16)
        wh_sec = "verify-wh-" + secrets.token_hex(16)

        env_backup = dict(os.environ)
        os.environ.update(
            {
                "PROFILE_DATA": tmp,
                "PROFILE_KEY_FILE": str(key_file),
                "PROFILE_ORIGIN": "https://portal.example.com",
                "PROFILE_AUTH_MODE": "external",
                "PROFILE_SSO_SECRET": sso_sec,
                "PROFILE_SSO_ISSUER": "portal-verify",
                "PROFILE_INTEGRATION_TOKEN": int_tok,
                "PROFILE_ENGINE_TOKEN": eng_tok,
                "PROFILE_EMBED_ORIGINS": "https://portal.example.com",
            }
        )
        try:
            import app as lp_app

            lp_app.HOME = Path(tmp)
            lp_app.ORIGIN = "https://portal.example.com"
            lp_app.secure = True

            with TestClient(lp_app.app, base_url="https://portal.example.com") as client:
                hdrs = {"Origin": "https://portal.example.com", "X-Profile": "1"}

                # 1. Health & dynamic embed header
                r = client.get("/learning-profile/health")
                csp = r.headers.get("content-security-policy", "")
                ok = r.status_code == 200 and r.json().get("ok") is True and "frame-ancestors 'self' https://portal.example.com" in csp and "x-frame-options" not in {k.lower() for k in r.headers}
                results.append(("健康检查与 Embed CSP 头", ok, f"status={r.status_code}"))

                # 2. Built-in login disabled in external mode
                r = client.post("/learning-profile/api/enter", headers=hdrs, json={"phone": "13800138000", "nickname": "测试"})
                results.append(("external 模式关闭内置登录", r.status_code == 403, f"status={r.status_code}"))

                # 3. Inbound external context push
                cid = "ext-child-verify-01"
                r = client.put(
                    f"/learning-profile/integration/v1/students/{cid}/context",
                    headers={"Authorization": f"Bearer {int_tok}"},
                    json={
                        "externalFamilyId": "ext-fam-01",
                        "name": "小测",
                        "tags": ["VIP", "数学加强"],
                        "displayFields": {"所属校区": "北京海淀", "班主任": "王老师"},
                        "aiFields": {"近期作业情况": "计算准确但应用题审题易漏条件"},
                    },
                )
                results.append(("外部档案写入（PUT context）", r.status_code == 200 and r.json().get("ok") is True, f"status={r.status_code}"))

                # 4. Parent SSO exchange + replay protection + submit
                now = int(time.time())
                p_ticket = sign_sso_ticket(
                    {
                        "iss": "portal-verify",
                        "actor": "parent",
                        "sub": "u-p-01",
                        "name": "小测",
                        "externalFamilyId": "ext-fam-01",
                        "externalChildId": cid,
                        "iat": now,
                        "exp": now + 120,
                        "jti": "jti-p-" + secrets.token_hex(8),
                    },
                    sso_sec,
                )
                r = client.post("/learning-profile/api/sso/exchange", headers=hdrs, json={"ticket": p_ticket})
                ctx_tok = r.headers.get("X-Profile-Context", "")
                results.append(("家长 SSO 票据换会话", r.status_code == 200 and r.json().get("actor") == "parent" and bool(ctx_tok), f"status={r.status_code}"))

                r_replay = client.post("/learning-profile/api/sso/exchange", headers=hdrs, json={"ticket": p_ticket})
                results.append(("SSO 一次性票据防重放", r_replay.status_code == 401, f"status={r_replay.status_code}"))

                r_sub = client.post(
                    "/learning-profile/api/submit",
                    headers={**hdrs, "X-Profile-Context": ctx_tok},
                    json={"answers": _sample_answers(), "files": [], "verified": [], "requestId": "verify-" + secrets.token_hex(8)},
                )
                rec_id = r_sub.json().get("id", "") if r_sub.status_code == 200 else ""
                results.append(("SSO 家长提交评测", r_sub.status_code == 200 and bool(rec_id), f"status={r_sub.status_code}"))

                # 5. Staff SSO + RBAC + read by externalChildId (with externalContext) + revoke
                s_ticket = sign_sso_ticket(
                    {
                        "iss": "portal-verify",
                        "actor": "staff",
                        "sub": "staff-01",
                        "name": "审核老师",
                        "role": "admin",
                        "externalChildId": cid,
                        "iat": now,
                        "exp": now + 120,
                        "jti": "jti-s-" + secrets.token_hex(8),
                    },
                    sso_sec,
                )
                r = client.post("/learning-profile/api/sso/exchange", headers=hdrs, json={"ticket": s_ticket})
                s_ctx = r.headers.get("X-Profile-Context", "")
                results.append(("后台员工 SSO + 管理员权限", r.status_code == 200 and r.json().get("isAdmin") is True and r.json().get("latestRecordId") == rec_id, f"status={r.status_code}"))

                r_read = client.post(
                    "/learning-profile/api/read",
                    headers={**hdrs, "X-Profile-Context": s_ctx},
                    json={"teacher": True, "externalChildId": cid},
                )
                body = r_read.json() if r_read.status_code == 200 else {}
                ext_ok = body.get("externalContext", {}).get("displayFields", {}).get("所属校区") == "北京海淀" and "aiFields" not in body.get("externalContext", {})
                results.append(("后台按 externalChildId 查记录与外部字段隔离", r_read.status_code == 200 and ext_ok, f"status={r_read.status_code}"))

                r_rev = client.post(
                    "/learning-profile/integration/v1/sessions/revoke",
                    headers={"Authorization": f"Bearer {int_tok}"},
                    json={"subject": "staff-01"},
                )
                r_after = client.post(
                    "/learning-profile/api/read",
                    headers={**hdrs, "X-Profile-Context": s_ctx},
                    json={"teacher": True, "externalChildId": cid},
                )
                results.append(("即时会话注销（sessions/revoke）", r_rev.status_code == 200 and r_after.status_code == 401, f"revoke={r_rev.status_code},after={r_after.status_code}"))

                # 6. Outbound records export
                r_exp = client.get(
                    "/learning-profile/integration/v1/records",
                    headers={"Authorization": f"Bearer {int_tok}"},
                    params={"externalChildId": cid, "scope": "full"},
                )
                exp_ok = r_exp.status_code == 200 and r_exp.json().get("count") == 1 and r_exp.json()["items"][0]["recordId"] == rec_id
                results.append(("双向数据导出（GET integration/v1/records）", exp_ok, f"status={r_exp.status_code}"))

                # 7. Stateless Engine API (/engine/v1/meta, /classify, /humanize)
                eng_hdrs = {"Authorization": f"Bearer {eng_tok}"}
                r_meta = client.get("/learning-profile/engine/v1/meta", headers=eng_hdrs)
                r_cls = client.post("/learning-profile/engine/v1/classify", headers=eng_hdrs, json={"answers": _sample_answers()})
                r_hum = client.post("/learning-profile/engine/v1/humanize", headers=eng_hdrs, json={"text": "1. 首先孩子注意力弱\n2. 其次需要分段"})
                eng_ok = (
                    r_meta.status_code == 200
                    and len(r_meta.json().get("roles", [])) == 6
                    and r_cls.status_code == 200
                    and bool(r_cls.json().get("parentCards"))
                    and r_hum.status_code == 200
                    and "1." not in r_hum.json().get("text", "")
                )
                results.append(("无状态引擎接口（meta / classify / humanize）", eng_ok, f"meta={r_meta.status_code},cls={r_cls.status_code},hum={r_hum.status_code}"))

                # 8. Webhook HMAC signature check
                sample_body = b'{"event":"assessment.submitted","data":{"recordId":"r1"}}'
                sig = sign_webhook_payload(sample_body, "1700000000", wh_sec)
                results.append(("Webhook HMAC-SHA256 验签", verify_webhook_signature(sample_body, "1700000000", sig, wh_sec), "sha256"))
        finally:
            os.environ.clear()
            os.environ.update(env_backup)

    passed = 0
    for name, ok, detail in results:
        mark = "PASS" if ok else "FAIL"
        print(f"[{mark}] {name} ({detail})")
        if ok:
            passed += 1
    print(f"\nSelf-test summary: {passed}/{len(results)} passed.")
    return 0 if passed == len(results) else 1


def run_live_check(base_url: str, origin: str, issuer: str) -> int:
    import httpx

    base = base_url.rstrip("/")
    results: list[tuple[str, bool, str]] = []
    with httpx.Client(timeout=15, trust_env=False) as client:
        r = client.get(f"{base}/learning-profile/health")
        results.append(("GET /learning-profile/health", r.status_code == 200 and r.json().get("ok") is True, f"status={r.status_code} release={r.json().get('release') if r.status_code == 200 else ''}"))

        eng_tok = engine_token()
        if eng_tok:
            r_meta = client.get(
                f"{base}/learning-profile/engine/v1/meta",
                headers={"Authorization": f"Bearer {eng_tok}"},
            )
            results.append(("GET /engine/v1/meta", r_meta.status_code == 200 and len(r_meta.json().get("roles", [])) == 6, f"status={r_meta.status_code}"))
            r_cls = client.post(
                f"{base}/learning-profile/engine/v1/classify",
                headers={"Authorization": f"Bearer {eng_tok}"},
                json={"answers": _sample_answers()},
            )
            results.append(("POST /engine/v1/classify", r_cls.status_code == 200 and bool(r_cls.json().get("parentCards")), f"status={r_cls.status_code}"))
        else:
            print("[SKIP] Engine API checks (PROFILE_ENGINE_TOKEN / _FILE not set in current shell)")

        int_tok = integration_token()
        if int_tok:
            r_rec = client.get(
                f"{base}/learning-profile/integration/v1/records",
                headers={"Authorization": f"Bearer {int_tok}"},
                params={"limit": 1},
            )
            results.append(("GET /integration/v1/records", r_rec.status_code == 200 and "items" in r_rec.json(), f"status={r_rec.status_code}"))
        else:
            print("[SKIP] Integration API checks (PROFILE_INTEGRATION_TOKEN / _FILE not set in current shell)")

        sec = sso_secret()
        if sec:
            now = int(time.time())
            ticket = sign_sso_ticket(
                {
                    **({"iss": issuer} if issuer else {}),
                    "actor": "staff",
                    "sub": "ops-smoke-check",
                    "name": "部署巡检",
                    "permissions": ["records:read"],
                    "iat": now,
                    "exp": now + 60,
                    "jti": "ops-" + secrets.token_hex(8),
                },
                sec,
            )
            r_sso = client.post(
                f"{base}/learning-profile/api/sso/exchange",
                headers={"Origin": origin, "X-Profile": "1"},
                json={"ticket": ticket},
            )
            results.append(("POST /api/sso/exchange (staff)", r_sso.status_code == 200 and r_sso.json().get("actor") == "staff", f"status={r_sso.status_code}"))
            if r_sso.status_code == 200 and int_tok:
                client.post(
                    f"{base}/learning-profile/integration/v1/sessions/revoke",
                    headers={"Authorization": f"Bearer {int_tok}"},
                    json={"subject": "ops-smoke-check"},
                )
        else:
            print("[SKIP] SSO exchange check (PROFILE_SSO_SECRET / _FILE not set in current shell)")

    passed = 0
    for name, ok, detail in results:
        mark = "PASS" if ok else "FAIL"
        print(f"[{mark}] {name} ({detail})")
        if ok:
            passed += 1
    print(f"\nLive check summary: {passed}/{len(results)} passed.")
    return 0 if passed == len(results) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify tri-learning-profile third-party integration interfaces.")
    parser.add_argument("--self-test", action="store_true", help="Run isolated offline contract self-test.")
    parser.add_argument("--base-url", default="", help="Live server base URL, e.g. https://portal.example.com")
    parser.add_argument("--origin", default="", help="Expected Origin header (defaults to --base-url).")
    parser.add_argument("--issuer", default=os.getenv("PROFILE_SSO_ISSUER", ""), help="Expected SSO issuer (iss claim).")
    args = parser.parse_args()

    if args.self_test:
        return run_self_test()
    if args.base_url:
        return run_live_check(args.base_url, args.origin or args.base_url.rstrip("/"), args.issuer)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
