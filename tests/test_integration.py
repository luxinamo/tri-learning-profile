"""Comprehensive tests for third-party independent deployment modularization & standard APIs.

Covers all 6 integration capabilities + zero-regression fail-closed defaults:
1. Decoupled external SSO login (`external` & `hybrid` modes, HS256 JWT tickets, JTI replay defense, issuer/TTL checks).
2. External RBAC (`records:read`, `chat:use`, `speeches:edit`, strict isolation of SSO admin from built-in name allowlist, instant `sessions/revoke`).
3. Inbound external student context (`PUT/GET/DELETE /integration/v1/students/{id}/context`, UI `displayFields` vs PII-scrubbed `aiFields`).
4. Outbound data sync (`GET /integration/v1/records` cursor pagination, `latest`, `includePhone` opt-in gate, HMAC-SHA256 async Webhooks).
5. Embed mode security headers (`PROFILE_EMBED_ORIGINS` dynamic CSP `frame-ancestors`, optional `PROFILE_EMBED_CROSS_SITE` cookie SameSite, `externalChildId`/`ssoDirect` deep-link reads).
6. Stateless S2S Engine API (`/engine/v1/meta`, `/classify`, `/extract/report`, `/extract/artwork`, `/student-script`, `/chat`, `/humanize`, `/faq-summarize`).
"""

from __future__ import annotations

import base64
import io
import json
import secrets
import time
from concurrent.futures import Future

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from PIL import Image
import pytest

import app as lp_app
import auth_bridge
import chat_ai
import integration_api
import speech_gen


def _valid_answers() -> dict:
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


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    key_file = tmp_path / "profile-key"
    key_file.write_text(Fernet.generate_key().decode(), encoding="utf-8")
    monkeypatch.setenv("PROFILE_DATA", str(tmp_path))
    monkeypatch.setenv("PROFILE_KEY_FILE", str(key_file))
    monkeypatch.setenv("PROFILE_ORIGIN", "https://portal.example.com")
    for var in (
        "PROFILE_AUTH_MODE",
        "PROFILE_SSO_SECRET",
        "PROFILE_SSO_SECRET_FILE",
        "PROFILE_SSO_ISSUER",
        "PROFILE_SSO_SESSION_TTL",
        "PROFILE_INTEGRATION_TOKEN",
        "PROFILE_INTEGRATION_TOKEN_FILE",
        "PROFILE_INTEGRATION_ALLOW_PHONE",
        "PROFILE_ENGINE_TOKEN",
        "PROFILE_ENGINE_TOKEN_FILE",
        "PROFILE_EMBED_ORIGINS",
        "PROFILE_EMBED_CROSS_SITE",
        "PROFILE_WEBHOOK_URL",
        "PROFILE_WEBHOOK_SECRET",
        "PROFILE_WEBHOOK_SECRET_FILE",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(lp_app, "HOME", tmp_path)
    monkeypatch.setattr(lp_app, "ORIGIN", "https://portal.example.com")
    monkeypatch.setattr(lp_app, "secure", True)
    return tmp_path


def _hdrs(ctx: str = "") -> dict[str, str]:
    h = {"Origin": "https://portal.example.com", "X-Profile": "1", "X-Profile-View": "roles-v1"}
    if ctx:
        h["X-Profile-Context"] = ctx
    return h


# ---------------------------------------------------------------------------
# 0. Fail-Closed Defaults (Zero Impact on Existing Production Site)
# ---------------------------------------------------------------------------


def test_fail_closed_defaults_when_third_party_env_unset(isolated_env):
    with TestClient(lp_app.app, base_url="https://portal.example.com") as client:
        r = client.get("/learning-profile/health")
        assert r.status_code == 200
        assert r.headers.get("x-frame-options") == "DENY"
        assert "frame-ancestors 'none'" in r.headers.get("content-security-policy", "")

        # Anonymous session returns exact {} in tri_builtin mode
        rs = client.get("/learning-profile/api/session?role=parent", headers=_hdrs())
        assert rs.status_code == 200
        assert rs.json() == {}

        # SSO, Integration, and Engine endpoints all fail-closed with 404 (even on malformed body/query!)
        assert client.post("/learning-profile/api/sso/exchange", headers=_hdrs(), json={"ticket": "a.b.c"}).status_code == 404
        assert client.get("/learning-profile/integration/v1/records").status_code == 404
        assert client.get("/learning-profile/integration/v1/records?limit=notanint").status_code == 404
        assert client.put("/learning-profile/integration/v1/students/stu-1/context", content=b"not-json", headers={"Content-Type": "text/plain"}).status_code == 404
        assert client.post("/learning-profile/integration/v1/sessions/revoke", json={"subject": "x"}).status_code == 404
        assert client.get("/learning-profile/engine/v1/meta").status_code == 404
        assert client.post("/learning-profile/engine/v1/classify", content=b"not-json", headers={"Content-Type": "text/plain"}).status_code == 404
        assert client.post("/learning-profile/engine/v1/chat", json={"message": "hi"}).status_code == 404


# ---------------------------------------------------------------------------
# 1 & 2. Decoupled SSO Auth, Replay Protection, RBAC & Session Revocation
# ---------------------------------------------------------------------------


def test_external_sso_lifecycle_rbac_and_revoke(isolated_env, monkeypatch):
    sso_sec = "test-sso-secret-" + secrets.token_hex(12)
    int_tok = "test-int-token-" + secrets.token_hex(12)
    monkeypatch.setenv("PROFILE_AUTH_MODE", "external")
    monkeypatch.setenv("PROFILE_SSO_SECRET", sso_sec)
    monkeypatch.setenv("PROFILE_SSO_ISSUER", "dept-b")
    monkeypatch.setenv("PROFILE_INTEGRATION_TOKEN", int_tok)

    with TestClient(lp_app.app, base_url="https://portal.example.com") as client:
        # Anonymous session signals externalOnly=True so frontend hides built-in login form
        rs = client.get("/learning-profile/api/session?role=teacher", headers=_hdrs())
        assert rs.status_code == 200
        assert rs.json() == {"externalOnly": True}

        # Built-in login endpoints are cleanly rejected in external mode
        assert client.post("/learning-profile/api/enter", headers=_hdrs(), json={"phone": "13800138000", "nickname": "测试"}).status_code == 403
        assert client.post("/learning-profile/api/teacher", headers=_hdrs(), json={"login": "admindandan"}).status_code == 403

        now = int(time.time())
        # Wrong issuer rejected
        bad_iss = auth_bridge.sign_sso_ticket(
            {"iss": "wrong", "actor": "staff", "sub": "s1", "name": "王老师", "role": "staff", "iat": now, "exp": now + 60, "jti": "j-bad-iss"},
            sso_sec,
        )
        assert client.post("/learning-profile/api/sso/exchange", headers=_hdrs(), json={"ticket": bad_iss}).status_code == 401

        # Expired ticket rejected
        expired = auth_bridge.sign_sso_ticket(
            {"iss": "dept-b", "actor": "staff", "sub": "s1", "name": "王老师", "role": "staff", "iat": now - 300, "exp": now - 100, "jti": "j-exp"},
            sso_sec,
        )
        assert client.post("/learning-profile/api/sso/exchange", headers=_hdrs(), json={"ticket": expired}).status_code == 401

        # Over-long TTL rejected
        too_long = auth_bridge.sign_sso_ticket(
            {"iss": "dept-b", "actor": "staff", "sub": "s1", "name": "王老师", "role": "staff", "iat": now, "exp": now + 3600, "jti": "j-ttl"},
            sso_sec,
        )
        assert client.post("/learning-profile/api/sso/exchange", headers=_hdrs(), json={"ticket": too_long}).status_code == 401

        # Critical security test: SSO staff named "lux" WITHOUT speeches:edit MUST NOT inherit built-in admin!
        read_only_ticket = auth_bridge.sign_sso_ticket(
            {
                "iss": "dept-b",
                "actor": "staff",
                "sub": "emp-ro-01",
                "name": "lux",
                "permissions": ["records:read"],
                "iat": now,
                "exp": now + 120,
                "jti": "j-ro-01",
            },
            sso_sec,
        )
        r = client.post("/learning-profile/api/sso/exchange", headers=_hdrs(), json={"ticket": read_only_ticket})
        assert r.status_code == 200
        body = r.json()
        assert body["actor"] == "staff"
        assert body.get("isAdmin") is None
        assert body["permissions"] == ["records:read"]
        ctx = r.headers["X-Profile-Context"]

        # Ticket replay strictly rejected (401)
        assert client.post("/learning-profile/api/sso/exchange", headers=_hdrs(), json={"ticket": read_only_ticket}).status_code == 401

        # Can read guide & speeches, CANNOT edit speeches (403) and CANNOT use AI chat (403)
        assert client.post("/learning-profile/api/guide", headers=_hdrs(ctx), json={}).status_code == 200
        assert client.post("/learning-profile/api/speech-edit", headers=_hdrs(ctx), json={"paraId": "ROLE:ADHD", "action": "save", "text": "hack"}).status_code == 403
        assert client.post("/learning-profile/api/chat-faqs", headers=_hdrs(ctx), json={}).status_code == 403
        assert client.post("/learning-profile/api/chat", headers=_hdrs(ctx), json={"message": "你好"}).status_code == 403

        # Revoke session immediately invalidates active SSO cookie
        r_rev = client.post(
            "/learning-profile/integration/v1/sessions/revoke",
            headers={"Authorization": f"Bearer {int_tok}"},
            json={"subject": "emp-ro-01"},
        )
        assert r_rev.status_code == 200 and r_rev.json()["revoked"] == 1
        assert client.post("/learning-profile/api/guide", headers=_hdrs(ctx), json={}).status_code == 401

        # Admin SSO staff WITH speeches:edit + chat:use CAN edit speeches and call chat-faqs
        admin_ticket = auth_bridge.sign_sso_ticket(
            {
                "iss": "dept-b",
                "actor": "staff",
                "sub": "emp-admin-01",
                "name": "陈主管",
                "role": "admin",
                "iat": now,
                "exp": now + 120,
                "jti": "j-adm-01",
            },
            sso_sec,
        )
        r_adm = client.post("/learning-profile/api/sso/exchange", headers=_hdrs(), json={"ticket": admin_ticket})
        assert r_adm.status_code == 200 and r_adm.json()["isAdmin"] is True
        adm_ctx = r_adm.headers["X-Profile-Context"]
        assert client.post("/learning-profile/api/chat-faqs", headers=_hdrs(adm_ctx), json={}).status_code == 200
        r_edit = client.post(
            "/learning-profile/api/speech-edit",
            headers=_hdrs(adm_ctx),
            json={"paraId": "ROLE:ADHD", "action": "save", "text": "第三部门自定义分型说明。\n\n把任务拆短更容易坚持。"},
        )
        assert r_edit.status_code == 200 and r_edit.json()["edited"] is True


# ---------------------------------------------------------------------------
# 3, 4 & 5. Inbound External Context, AI Field Isolation, Outbound Export,
#           Webhooks, and Embed CSP Headers
# ---------------------------------------------------------------------------


def test_bidirectional_data_webhooks_and_embed_headers(isolated_env, monkeypatch):
    sso_sec = "test-sso-secret-" + secrets.token_hex(12)
    int_tok = "test-int-token-" + secrets.token_hex(12)
    wh_sec = "test-wh-secret-" + secrets.token_hex(12)
    monkeypatch.setenv("PROFILE_AUTH_MODE", "hybrid")
    monkeypatch.setenv("PROFILE_SSO_SECRET", sso_sec)
    monkeypatch.setenv("PROFILE_INTEGRATION_TOKEN", int_tok)
    monkeypatch.setenv("PROFILE_EMBED_ORIGINS", "https://portal.example.com https://crm.example.com")
    monkeypatch.setenv("PROFILE_EMBED_CROSS_SITE", "1")
    monkeypatch.setenv("PROFILE_WEBHOOK_URL", "https://portal.example.com/hooks/profile")
    monkeypatch.setenv("PROFILE_WEBHOOK_SECRET", wh_sec)

    # Intercept webhook HTTP delivery synchronously for deterministic assertion
    captured_hooks: list[dict] = []

    def fake_wh_submit(fn, *args, **kwargs):
        fn(*args, **kwargs)
        f: Future = Future()
        f.set_result(None)
        return f

    class FakeResp:
        status_code = 200

    def fake_httpx_post(url, content=b"", headers=None, **kwargs):
        captured_hooks.append({"url": url, "body": content, "headers": dict(headers or {})})
        return FakeResp()

    monkeypatch.setattr(integration_api._WEBHOOK_POOL, "submit", fake_wh_submit)
    monkeypatch.setattr(integration_api.httpx, "post", fake_httpx_post)

    # Intercept AI chat prompt so we can assert aiFields is injected & PII-scrubbed while displayFields is NOT
    captured_chat_ctx: list[dict] = []

    def fake_chat_assistant(message, **kwargs):
        captured_chat_ctx.append({"message": message, "external_ai_context": kwargs.get("external_ai_context")})
        return "结合外部补充背景看，这个孩子上课坐不住、容易分心。\n\n建议每次任务拆成十分钟一段。"

    monkeypatch.setattr(lp_app, "ask_profile_assistant", fake_chat_assistant)

    int_hdrs = {"Authorization": f"Bearer {int_tok}"}
    cid = "crm-stu-2026-009"
    now = int(time.time())

    with TestClient(lp_app.app, base_url="https://portal.example.com") as client:
        # Dynamic embed headers: allowlisted origins in frame-ancestors, X-Frame-Options omitted
        rh = client.get("/learning-profile/health")
        csp = rh.headers.get("content-security-policy", "")
        assert "frame-ancestors 'self' https://portal.example.com https://crm.example.com" in csp
        assert "x-frame-options" not in {k.lower() for k in rh.headers}

        # Bad Bearer rejected (401)
        assert client.get("/learning-profile/integration/v1/records", headers={"Authorization": "Bearer wrong"}).status_code == 401

        # 3a. Push inbound external context BEFORE child even logs in
        r_put = client.put(
            f"/learning-profile/integration/v1/students/{cid}/context",
            headers=int_hdrs,
            json={
                "externalFamilyId": "crm-fam-88",
                "name": "小宇",
                "tags": ["重点跟进", "春季班"],
                "displayFields": {"班主任": "林老师", "课程进度": "第 4 周"},
                "aiFields": {
                    "近两周作业": "小宇妈妈 13812345678 反馈做题容易分心，写着写着玩橡皮。",
                },
            },
        )
        assert r_put.status_code == 200 and r_put.json()["linked"] is False

        # Verify GET context round-trip
        r_get = client.get(f"/learning-profile/integration/v1/students/{cid}/context", headers=int_hdrs)
        assert r_get.status_code == 200
        assert r_get.json()["displayFields"]["班主任"] == "林老师"

        # 3b. Parent logs in via SSO with externalChildId + phone, submits survey
        p_ticket = auth_bridge.sign_sso_ticket(
            {
                "actor": "parent",
                "sub": "crm-parent-88",
                "name": "小宇",
                "phone": "13812345678",
                "externalFamilyId": "crm-fam-88",
                "externalChildId": cid,
                "iat": now,
                "exp": now + 180,
                "jti": "j-p-88",
            },
            sso_sec,
        )
        r_p = client.post("/learning-profile/api/sso/exchange", headers=_hdrs(), json={"ticket": p_ticket})
        assert r_p.status_code == 200
        # Cross-site cookie flag enabled -> SameSite=none
        set_cookie = " ".join(r_p.headers.get_list("set-cookie")).lower()
        assert "samesite=none" in set_cookie
        p_ctx = r_p.headers["X-Profile-Context"]

        r_sub = client.post(
            "/learning-profile/api/submit",
            headers=_hdrs(p_ctx),
            json={"answers": _valid_answers(), "files": [], "verified": [], "requestId": "req-ext-0011223344"},
        )
        assert r_sub.status_code == 200
        rec_id = r_sub.json()["id"]

        # Verify assessment.submitted webhook fired with valid HMAC signature!
        assert len(captured_hooks) == 1
        hk = captured_hooks[0]
        assert hk["headers"]["X-Profile-Event"] == "assessment.submitted"
        assert integration_api.verify_webhook_signature(
            hk["body"], hk["headers"]["X-Profile-Timestamp"], hk["headers"]["X-Profile-Signature"], wh_sec
        )
        hk_json = json.loads(hk["body"].decode("utf-8"))
        assert hk_json["data"]["recordId"] == rec_id
        assert hk_json["data"]["externalChildId"] == cid
        assert hk_json["data"]["externalFamilyId"] == "crm-fam-88"

        # Context is now linked AND pre-pushed displayFields/aiFields were preserved!
        r_get2 = client.get(f"/learning-profile/integration/v1/students/{cid}/context", headers=int_hdrs)
        assert r_get2.json()["linked"] is True
        assert r_get2.json()["displayFields"]["班主任"] == "林老师"

        # 4a. Outbound records export — phone hidden by default even with includePhone=true until env allows it
        r_rec = client.get(
            "/learning-profile/integration/v1/records",
            headers=int_hdrs,
            params={"externalChildId": cid, "scope": "full", "includePhone": "true"},
        )
        assert r_rec.status_code == 200
        rec_item = r_rec.json()["items"][0]
        assert rec_item["recordId"] == rec_id
        assert rec_item["phoneMasked"] == "138****5678"
        assert "phone" not in rec_item
        assert rec_item["externalContext"]["displayFields"]["课程进度"] == "第 4 周"

        # Enable PROFILE_INTEGRATION_ALLOW_PHONE -> phone returned when requested
        monkeypatch.setenv("PROFILE_INTEGRATION_ALLOW_PHONE", "1")
        r_latest = client.get(
            f"/learning-profile/integration/v1/students/{cid}/latest",
            headers=int_hdrs,
            params={"scope": "summary", "includePhone": "true"},
        )
        assert r_latest.status_code == 200
        assert r_latest.json()["record"]["phone"] == "13812345678"
        assert len(r_latest.json()["history"]) == 1

        # 5. Staff SSO opens record directly by externalChildId & chats with scrubbed aiFields!
        s_ticket = auth_bridge.sign_sso_ticket(
            {
                "actor": "staff",
                "sub": "crm-staff-1",
                "name": "林老师",
                "role": "staff",
                "externalChildId": cid,
                "iat": now,
                "exp": now + 180,
                "jti": "j-s-88",
            },
            sso_sec,
        )
        r_s = client.post("/learning-profile/api/sso/exchange", headers=_hdrs(), json={"ticket": s_ticket})
        assert r_s.status_code == 200 and r_s.json()["latestRecordId"] == rec_id
        s_ctx = r_s.headers["X-Profile-Context"]

        r_read = client.post(
            "/learning-profile/api/read",
            headers=_hdrs(s_ctx),
            json={"teacher": True, "externalChildId": cid},
        )
        assert r_read.status_code == 200
        r_data = r_read.json()
        assert r_data["id"] == rec_id
        assert r_data["externalContext"]["displayFields"]["班主任"] == "林老师"
        assert "aiFields" not in r_data["externalContext"]

        # Staff can also open via ssoDirect with recordId
        r_dir = client.post(
            "/learning-profile/api/read",
            headers=_hdrs(s_ctx),
            json={"teacher": True, "ssoDirect": True, "id": rec_id},
        )
        assert r_dir.status_code == 200 and r_dir.json()["id"] == rec_id

        # Teacher AI chat via externalChildId injects ONLY PII-scrubbed aiFields (phone & name scrubbed, displayFields excluded!)
        r_chat = client.post(
            "/learning-profile/api/chat",
            headers=_hdrs(s_ctx),
            json={"message": "这个孩子怎么安排任务？", "externalChildId": cid},
        )
        assert r_chat.status_code == 200
        assert len(captured_chat_ctx) == 1
        ai_ctx = captured_chat_ctx[0]["external_ai_context"]
        assert "近两周作业" in ai_ctx
        assert "班主任" not in ai_ctx  # displayFields never leaked into AI
        assert "13812345678" not in ai_ctx["近两周作业"]  # phone scrubbed
        assert "小宇" not in ai_ctx["近两周作业"]  # child name scrubbed

        # Delete context clears fields while preserving externalChildId -> owner link!
        r_del_ctx = client.delete(f"/learning-profile/integration/v1/students/{cid}/context", headers=int_hdrs)
        assert r_del_ctx.status_code == 200 and r_del_ctx.json()["deleted"] is True and r_del_ctx.json()["unlinked"] is False
        assert client.get(f"/learning-profile/integration/v1/students/{cid}/latest", headers=int_hdrs).status_code == 200

        # Explicit ?unlink=true removes the link row cleanly
        r_unlink = client.delete(f"/learning-profile/integration/v1/students/{cid}/context?unlink=true", headers=int_hdrs)
        assert r_unlink.status_code == 200 and r_unlink.json()["unlinked"] is True

        r_rem = client.post("/learning-profile/api/remove", headers=_hdrs(p_ctx), json={"id": rec_id})
        assert r_rem.status_code == 200
        assert any(h["headers"]["X-Profile-Event"] == "record.deleted" for h in captured_hooks)


def test_audit_regressions_p0_and_p1(isolated_env, monkeypatch):
    """Regression coverage for every P0 & P1 finding from the 4-subagent independent audit."""
    sso_sec = "audit-sso-" + secrets.token_hex(12)
    int_tok = "audit-int-" + secrets.token_hex(12)
    eng_tok = "audit-eng-" + secrets.token_hex(12)
    monkeypatch.setenv("PROFILE_AUTH_MODE", "external")
    monkeypatch.setenv("PROFILE_SSO_SECRET", sso_sec)
    monkeypatch.setenv("PROFILE_INTEGRATION_TOKEN", int_tok)
    monkeypatch.setenv("PROFILE_ENGINE_TOKEN", eng_tok)
    int_hdrs = {"Authorization": f"Bearer {int_tok}"}
    eng_hdrs = {"Authorization": f"Bearer {eng_tok}"}
    now = int(time.time())

    with TestClient(lp_app.app, base_url="https://portal.example.com") as client:
        # P0-1: Phone-less SSO parent later logs in WITH phone -> restart migrate_contacts() MUST NOT crash!
        t_nophone = auth_bridge.sign_sso_ticket(
            {"actor": "parent", "sub": "p-upgrade", "name": "乐乐", "externalFamilyId": "fam-up", "externalChildId": "c-up", "iat": now, "exp": now + 180, "jti": "j-up-1"},
            sso_sec,
        )
        assert client.post("/learning-profile/api/sso/exchange", headers=_hdrs(), json={"ticket": t_nophone, "expectedActor": "parent"}).status_code == 200

        t_withphone = auth_bridge.sign_sso_ticket(
            {"actor": "parent", "sub": "p-upgrade", "name": "乐乐", "phone": "13900139001", "externalFamilyId": "fam-up", "externalChildId": "c-up", "iat": now, "exp": now + 180, "jti": "j-up-2"},
            sso_sec,
        )
        r_p = client.post("/learning-profile/api/sso/exchange", headers=_hdrs(), json={"ticket": t_withphone, "expectedActor": "parent"})
        assert r_p.status_code == 200
        p_ctx = r_p.headers["X-Profile-Context"]
        # Simulate server restart (`initialize()` calls `migrate_contacts()`)
        lp_app.initialize()

        # P0-3: Parent SSO session IS revocable via /integration/v1/sessions/revoke!
        r_rev_p = client.post("/learning-profile/integration/v1/sessions/revoke", headers=int_hdrs, json={"subject": "p-upgrade"})
        assert r_rev_p.status_code == 200 and r_rev_p.json()["revoked"] == 1
        r_sess_stale = client.get("/learning-profile/api/session?role=parent", headers=_hdrs())
        assert r_sess_stale.status_code == 401 and r_sess_stale.json().get("externalOnly") is True

        # P1-3: Actor mismatch rejected with 403 BEFORE burning jti!
        t_staff = auth_bridge.sign_sso_ticket(
            {"actor": "staff", "sub": "st-mm", "name": "王老师", "permissions": ["records:read"], "iat": now, "exp": now + 180, "jti": "j-mm-1"},
            sso_sec,
        )
        assert client.post("/learning-profile/api/sso/exchange", headers=_hdrs(), json={"ticket": t_staff, "expectedActor": "parent"}).status_code == 403
        # Same ticket still works on the RIGHT portal!
        r_ok = client.post("/learning-profile/api/sso/exchange", headers=_hdrs(), json={"ticket": t_staff, "expectedActor": "staff"})
        assert r_ok.status_code == 200
        ro_ctx = r_ok.headers["X-Profile-Context"]

        # Re-login parent & submit a record, then verify P1-4 (read-only staff cannot regenerate script)
        t_p2 = auth_bridge.sign_sso_ticket(
            {"actor": "parent", "sub": "p-upgrade", "name": "乐乐", "phone": "13900139001", "externalFamilyId": "fam-up", "externalChildId": "c-up", "iat": now, "exp": now + 180, "jti": "j-up-3"},
            sso_sec,
        )
        r_p2 = client.post("/learning-profile/api/sso/exchange", headers=_hdrs(), json={"ticket": t_p2, "expectedActor": "parent"})
        p2_ctx = r_p2.headers["X-Profile-Context"]
        r_sub = client.post("/learning-profile/api/submit", headers=_hdrs(p2_ctx), json={"answers": _valid_answers(), "files": [], "verified": [], "requestId": "req-audit-00112233"})
        assert r_sub.status_code == 200
        rec_id = r_sub.json()["id"]

        # Read-only staff (no chat:use) gets 403 on fresh/regenerated /api/script
        r_scr_ro = client.post("/learning-profile/api/script", headers=_hdrs(ro_ctx), json={"teacher": True, "externalChildId": "c-up", "id": rec_id, "regenerate": True})
        assert r_scr_ro.status_code == 403

        # P1-2: Pre-pushed context with phone+name auto-links on subsequent login
        assert client.put(
            "/learning-profile/integration/v1/students/c-pre-link/context",
            headers=int_hdrs,
            json={"name": "豆豆", "phone": "138 0013 8899", "externalFamilyId": "fam-pre", "displayFields": {"校区": "西城"}},
        ).json()["linked"] is False
        t_pre = auth_bridge.sign_sso_ticket(
            {"actor": "parent", "sub": "p-pre", "name": "豆豆", "phone": "13800138899", "iat": now, "exp": now + 180, "jti": "j-pre-1"},
            sso_sec,
        )
        assert client.post("/learning-profile/api/sso/exchange", headers=_hdrs(), json={"ticket": t_pre, "expectedActor": "parent"}).status_code == 200
        assert client.get("/learning-profile/integration/v1/students/c-pre-link/context", headers=int_hdrs).json()["linked"] is True

        # P1-7 & P1-8: /engine/v1/classify malformed legacy answers -> 422 (never 500!), /engine/v1/chat scrubs studentRecord.name, /faq-summarize scrubs phones
        assert client.post("/learning-profile/engine/v1/classify", headers=eng_hdrs, json={"answers": {}, "validate": False}).status_code == 422
        assert client.post("/learning-profile/engine/v1/student-script", headers=eng_hdrs, json={"record": {"answers": {}}}).status_code == 422
        assert client.post("/learning-profile/engine/v1/classify", headers=eng_hdrs, json={"answers": _valid_answers(), "verifiedReports": ["bad"]}).status_code == 422
        assert client.post("/learning-profile/engine/v1/classify", headers=eng_hdrs, json={"answers": _valid_answers(), "overrides": {"ROLE:ADHD": 123}}).status_code == 422

        captured_prompts: list[str] = []
        monkeypatch.setattr(
            chat_ai,
            "_call_chat_model",
            lambda msgs, **kw: (captured_prompts.append(json.dumps(msgs, ensure_ascii=False)), "建议每次任务拆成十分钟。")[1],
        )
        r_echat = client.post(
            "/learning-profile/engine/v1/chat",
            headers=eng_hdrs,
            json={
                "message": "林小宇 13812345678 坐不住怎么办？",
                "studentRecord": {"name": "林小宇", "answers": _valid_answers(), "result": {"types": ["ADHD"]}},
                "externalAiContext": {"反馈": "林小宇妈妈 13812345678 说写作业走神"},
            },
        )
        assert r_echat.status_code == 200
        assert "林小宇" not in captured_prompts[0]
        assert "13812345678" not in captured_prompts[0]

        captured_faq: list = []
        monkeypatch.setattr(
            chat_ai,
            "_call_faq_model",
            lambda mode, weighted: (captured_faq.append(weighted), ["问1", "问2", "问3"])[1],
        )
        r_efaq = client.post(
            "/learning-profile/engine/v1/faq-summarize",
            headers=eng_hdrs,
            json={"mode": "general", "questions": ["帮查 13812345678 情况", "注意力怎么练", "规则依赖怎么办"]},
        )
        assert r_efaq.status_code == 200
        assert "13812345678" not in json.dumps(captured_faq, ensure_ascii=False)

        # P2-4: English-prefixed field validation errors are NOT masked to generic detail
        r_bad_scope = client.get("/learning-profile/integration/v1/records?scope=invalid", headers=int_hdrs)
        assert r_bad_scope.status_code == 422 and "scope" in r_bad_scope.json()["detail"]

        # P1-2 / P2-5: Simulation record skipped in /latest AND never produces empty page in /records!
        with lp_app.db() as c:
            own = c.execute("SELECT owner FROM external_links WHERE external_child_id='c-up'").fetchone()["owner"]
            sim_payload = {"answers": _valid_answers(), "files": [], "result": {"types": ["ADHD"]}, "simulation": True}
            c.execute("INSERT INTO records VALUES(?,?,?,?)", ("sim-rec-999", own, now + 50, lp_app.seal(sim_payload)))
        r_lat = client.get("/learning-profile/integration/v1/students/c-up/latest", headers=int_hdrs)
        assert r_lat.status_code == 200 and r_lat.json()["record"]["recordId"] == rec_id
        assert all(h["id"] != "sim-rec-999" for h in r_lat.json()["history"])
        r_pg = client.get("/learning-profile/integration/v1/records?limit=1&order=desc", headers=int_hdrs)
        assert r_pg.status_code == 200 and r_pg.json()["count"] == 1 and r_pg.json()["items"][0]["recordId"] == rec_id
        assert r_pg.json()["hasMore"] is False


# ---------------------------------------------------------------------------
# 6. Stateless S2S Engine API (`/learning-profile/engine/v1/*`)
# ---------------------------------------------------------------------------


def test_stateless_engine_api_endpoints(isolated_env, monkeypatch):
    eng_tok = "test-engine-token-" + secrets.token_hex(12)
    monkeypatch.setenv("PROFILE_ENGINE_TOKEN", eng_tok)
    eng_hdrs = {"Authorization": f"Bearer {eng_tok}"}

    # Mock LLM calls so tests run fast & offline
    monkeypatch.setattr(
        chat_ai,
        "_call_chat_model",
        lambda msgs, **kw: "1. 首先这是注意力障碍的核心特征。\n2. 建议把每次任务切短到十分钟。\n\n多给即时正向反馈。",
    )
    monkeypatch.setattr(
        chat_ai,
        "_call_faq_model",
        lambda mode, weighted: [
            "注意力障碍和规则依赖怎么区分？",
            "2E 孩子平时如何兼顾强项与短板？",
            "家长说孩子坐不住该怎么沟通？",
        ],
    )
    monkeypatch.setattr(lp_app, "artwork", lambda pic: {"valid": True, "complexity": 6, "detail": 7, "features": ["线条工整"]})

    with TestClient(lp_app.app, base_url="https://portal.example.com") as client:
        # Bad token -> 401
        assert client.get("/learning-profile/engine/v1/meta", headers={"Authorization": "Bearer nope"}).status_code == 401

        # GET /meta (compact & full speeches)
        r_meta = client.get("/learning-profile/engine/v1/meta", headers=eng_hdrs)
        assert r_meta.status_code == 200
        meta = r_meta.json()
        assert meta["engineApiVersion"] == "1.0"
        assert len(meta["roles"]) == 6
        assert "entries" not in meta
        assert "maxReplyChars" in meta["chatHumanizer"]

        r_meta_full = client.get("/learning-profile/engine/v1/meta?includeSpeeches=true", headers=eng_hdrs)
        assert r_meta_full.status_code == 200 and len(r_meta_full.json()["entries"]) > 200

        # POST /classify (stateless, zero DB rows created)
        r_cls = client.post(
            "/learning-profile/engine/v1/classify",
            headers=eng_hdrs,
            json={"answers": _valid_answers()},
        )
        assert r_cls.status_code == 200
        cls_data = r_cls.json()
        assert "ADHD" in cls_data["result"]["types"]
        assert len(cls_data["parentCards"]) == 1
        assert len(cls_data["typeScripts"]) >= 1

        # POST /humanize strips bullets & enforces plain natural paragraphs
        r_hum = client.post(
            "/learning-profile/engine/v1/humanize",
            headers=eng_hdrs,
            json={"text": "一、核心问题\n- 注意力时间短\n- 容易坐不住\n\n二、建议方法\n1. 先拆短任务"},
        )
        assert r_hum.status_code == 200
        hum = r_hum.json()
        assert "一、" not in hum["text"]
        assert "- " not in hum["text"]
        assert len(hum["paragraphs"]) >= 1

        # POST /chat stateless with studentRecord + externalAiContext -> humanized reply
        r_chat = client.post(
            "/learning-profile/engine/v1/chat",
            headers=eng_hdrs,
            json={
                "message": "这个孩子上课总走神怎么跟家长说？",
                "studentRecord": {"answers": _valid_answers(), "result": cls_data["result"]},
                "externalAiContext": {"近期反馈": "写作业 10 分钟就想起来喝水"},
            },
        )
        assert r_chat.status_code == 200
        chat_res = r_chat.json()
        assert "1." not in chat_res["reply"]
        assert len(chat_res["paragraphs"]) >= 1

        # POST /extract/artwork runs sandboxed extract.py + artwork observer
        buf = io.BytesIO()
        Image.new("RGB", (120, 120), (240, 240, 240)).save(buf, format="JPEG")
        b64_img = base64.b64encode(buf.getvalue()).decode("ascii")
        r_art = client.post(
            "/learning-profile/engine/v1/extract/artwork",
            headers=eng_hdrs,
            json={"filename": "drawing.jpg", "dataBase64": b64_img},
        )
        assert r_art.status_code == 200
        assert r_art.json()["pages"] == 1
        assert r_art.json()["observations"][0]["complexity"] == 6

        # POST /student-script
        import engine_api
        monkeypatch.setattr(engine_api, "evaluate_student_script", lambda rec: {"supported": True, "version": speech_gen.SCRIPT_VERSION, "items": [], "matchedTags": []})
        r_scr = client.post(
            "/learning-profile/engine/v1/student-script",
            headers=eng_hdrs,
            json={"record": {"answers": _valid_answers(), "result": cls_data["result"]}},
        )
        assert r_scr.status_code == 200 and r_scr.json()["supported"] is True

        # POST /faq-summarize
        r_faq = client.post(
            "/learning-profile/engine/v1/faq-summarize",
            headers=eng_hdrs,
            json={"mode": "general", "questions": ["怎么区分规则依赖和注意力障碍？", "2E孩子怎么学？"]},
        )
        assert r_faq.status_code == 200 and len(r_faq.json()["questions"]) == 3

        # Verify engine endpoints created ZERO records in vault.sqlite
        with lp_app.db() as c:
            assert c.execute("SELECT count(*) FROM records").fetchone()[0] == 0
