"""Stateless Server-to-Server (S2S) Engine API for third-party reuse of rules, speeches & DeepSeek prompts.

Exposes the complete classification strategy, report/artwork extraction, Part 2 speech generation,
humanized multimodal AI chat, and knowledge manifest under `/learning-profile/engine/v1/*`:
- Zero dependency on local user accounts, cookies, or `vault.sqlite`.
- Authenticated strictly via constant-time `Authorization: Bearer <PROFILE_ENGINE_TOKEN>`.
- Fail-closed: returns 404 on every endpoint when `PROFILE_ENGINE_TOKEN` / `PROFILE_ENGINE_TOKEN_FILE` is unset.
"""

from __future__ import annotations

import base64
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from auth_bridge import read_secret, verify_bearer_token
from chat_ai import (
    MAX_MESSAGE_CHARS,
    ask_profile_assistant,
    normalize_chat_images,
    redact_phones,
    summarize_weekly_faqs,
)
from chat_humanizer import HUMANIZER_PROMPT, MAX_REPLY_CHARS, sanitize_chat_reply
from evidence import resolve_twice_pair
from integration_api import _sanitize_kv_dict
from roles import (
    CRITERIA,
    PARENT_PRIORITY,
    ROLES,
    cards as role_cards,
    order_types_for_display,
    parent_cards,
    parent_cta,
)
from rules import FORM, classify, need, validate
from speech_gen import (
    ENTRIES,
    LIB_VERSION,
    SCRIPT_VERSION,
    TAGS,
    evaluate_student_script,
    hydrate_script,
    type_script_view,
)
from speech_guard import permits_script

logger = logging.getLogger(__name__)

ENGINE_API_VERSION = "1.0"
MAX_S2S_FILE_BYTES = 24 * 1024 * 1024


def engine_token() -> str:
    return read_secret(
        "PROFILE_ENGINE_TOKEN_FILE",
        "PROFILE_ENGINE_TOKEN",
        "profile-engine-token",
    )


def require_engine_auth(req: Request) -> None:
    expected = engine_token()
    if not expected:
        raise HTTPException(404)
    if not verify_bearer_token(req.headers.get("authorization"), expected):
        raise HTTPException(401, "引擎接口鉴权失败。")


def plain_result_view(result: dict[str, Any], record: dict[str, Any] | None = None) -> dict[str, Any]:
    """Shared plain-Chinese result projection used by teacher UI, AI chat, integration export & engine API."""

    def wording(text: str) -> str:
        return (
            text.replace("原表强项伴多项困难", "有突出强项，同时有多项困难")
            .replace("原表情绪表达组合", "情绪与表达表现")
            .replace("旧表情绪、表达与漏读符合原组合，需核同伴互动。", "情绪、表达与漏读需结合同伴互动情况核对。")
            .replace("读写两项表现与模型核对", "读写两项表现")
            .replace("，模型复核一致。", "。")
            .replace(
                "注意维持困难仍需支持，教学分组未把它另列一项。",
                "不是明确的注意力障碍（虽有分心表现，但以当前所列分型为主）。",
            )
            .replace(
                "勾选了物品遗失，不能直接推断学过的内容记不住。",
                "不是明确的学习记忆问题（家长只勾了容易丢东西，未勾“常忘记所学”）。",
            )
            .replace(
                "多项表现尚不清楚，可以补充一次具体任务的表现。",
                "不是完整的观察记录（问卷里有多项表现选了“不清楚”，建议先跟家长补充了解）。",
            )
            .replace(
                "作品中暂未读到结构复杂或细节丰富的依据。",
                "不是明确的规则依赖作品特征（上传作品暂未见明显结构复杂或细节丰富）。",
            )
            .replace(
                "主指数不全，不能据此判断整体偏低。",
                "不是完整的韦氏主指数报告（缺少部分分项，无法据此判断是否属于迁移性障碍）。",
            )
            .replace(
                "最高和最低两项来自家长手填，未核原报告。",
                "不是核对过的韦氏原件（最高/最低分来自家长手填，建议结合原报告确认）。",
            )
            .replace(
                "最高和最低项未能配对到同一版韦氏的两项主指数。请核对名称和分数。",
                "不是同一版本的韦氏主指数（家长手填的最高/最低项无法配对，本次未纳入自动判断）。",
            )
            .replace(
                "多份韦氏指数不一致，逐份保留，待核实版本和日期。",
                "不是可合并的同一套韦氏分数（多份报告数值不一致，请先核实版本和日期）。",
            )
            .replace(
                "有报告未识别或未确认，已保留给老师查看，未用于自动分析。",
                "不是本次自动分型的依据（有上传的报告未能识别或家长未确认，请在“作品与报告”里直接看原件）。",
            )
        )

    out = dict(result or {})
    out["types"] = order_types_for_display(out, record)
    for key in ("facts", "evidence", "flags", "comparison"):
        if key in out and isinstance(out[key], list):
            out[key] = [wording(t) if isinstance(t, str) else t for t in out[key]]
    steps = out.get("steps") or {}
    if isinstance(steps, dict) and steps.get("checks"):
        out["steps"] = dict(
            steps,
            checks=[
                dict(item, reason=wording(item["reason"])) if item.get("reason") else item
                for item in steps["checks"]
            ],
        )
    if "2E" in (out.get("types") or ()) and not out.get("twicePair") and record is not None:
        pair = resolve_twice_pair(record)
        if pair:
            out["twicePair"] = pair
    return out


def _decode_b64_payload(raw_b64: Any, label: str = "文件") -> bytes:
    if not isinstance(raw_b64, str) or not raw_b64.strip():
        raise ValueError(f"{label}内容不能为空。")
    s = raw_b64.strip()
    if s.startswith("data:"):
        comma = s.find(",")
        if comma < 0:
            raise ValueError(f"{label} Data URL 格式无效。")
        s = s[comma + 1 :]
    max_b64_chars = int(MAX_S2S_FILE_BYTES * 1.4) + 1024
    if len(s) > max_b64_chars * 2:
        raise ValueError(f"{label}大小需在 1 B 至 24 MiB 之间。")
    compact = "".join(s.split())
    if not compact or len(compact) > max_b64_chars:
        raise ValueError(f"{label}大小需在 1 B 至 24 MiB 之间。")
    try:
        raw = base64.b64decode(compact, validate=True)
    except Exception as exc:
        raise ValueError(f"{label} Base64 解码失败。") from exc
    if not raw or len(raw) > MAX_S2S_FILE_BYTES:
        raise ValueError(f"{label}大小需在 1 B 至 24 MiB 之间。")
    return raw


def _extract_ext(filename: Any, default_ext: str) -> str:
    raw = str(filename or "").strip()
    if "." in raw and not raw.endswith("."):
        ext = raw.rsplit(".", 1)[-1].lower()
        if ext.isalnum() and len(ext) <= 8:
            return ext
    return default_ext


def build_engine_router(
    prefix: str = "/learning-profile/engine/v1",
    *,
    process_fn: Any = None,
    overrides_fn: Any = None,
    script_pool: Any = None,
) -> APIRouter:
    router = APIRouter(prefix=prefix)

    def _live_overrides(explicit: Any = None, *, use_live: bool = True) -> dict[str, str] | None:
        if explicit is not None:
            need(
                isinstance(explicit, dict)
                and len(explicit) <= 1000
                and all(isinstance(k, str) and isinstance(v, str) for k, v in explicit.items()),
                "overrides 须为字符串键值对象。",
            )
            return explicit
        if use_live and callable(overrides_fn):
            try:
                return overrides_fn()
            except Exception:
                return None
        return None

    @router.get("/meta")
    def engine_meta(req: Request, includeSpeeches: bool = False, useOverrides: bool = True):
        require_engine_auth(req)
        ov = _live_overrides(use_live=useOverrides)
        cards_by_code = {code: role_cards([code], overrides=ov)[0] for code in ROLES}
        payload: dict[str, Any] = {
            "engineApiVersion": ENGINE_API_VERSION,
            "speechLibraryVersion": LIB_VERSION,
            "scriptVersion": SCRIPT_VERSION,
            "parentPriority": list(PARENT_PRIORITY),
            "parentCta": parent_cta(ov)[0],
            "roles": [
                {
                    "type": code,
                    "name": ROLES[code][0],
                    "scene": ROLES[code][1],
                    "theme": ROLES[code][2],
                    "story": cards_by_code[code]["story"],
                    "practice": cards_by_code[code]["practice"],
                    "criteria": CRITERIA[code],
                }
                for code in ROLES
            ],
            "form": FORM,
            "tags": TAGS,
            "typeScripts": type_script_view(list(ROLES.keys()), overrides=ov),
            "chatHumanizer": {
                "maxReplyChars": MAX_REPLY_CHARS,
                "rules": HUMANIZER_PROMPT,
            },
        }
        if includeSpeeches:
            if ov:
                payload["entries"] = [
                    dict(
                        entry,
                        paragraphs=[
                            dict(p, text=ov.get(p["id"], p["text"])) if isinstance(p, dict) and "id" in p else p
                            for p in (entry.get("paragraphs") or [])
                        ],
                    )
                    for entry in ENTRIES
                ]
            else:
                payload["entries"] = ENTRIES
        return payload

    @router.post("/classify")
    def engine_classify(req: Request, d: dict[str, Any]):
        require_engine_auth(req)
        answers = d.get("answers")
        need(isinstance(answers, dict), "answers 须为对象。")
        verified_reports = d.get("verifiedReports") or []
        works = d.get("works") or []
        need(
            isinstance(verified_reports, list) and all(isinstance(x, dict) for x in verified_reports),
            "verifiedReports 须为对象数组。",
        )
        need(
            isinstance(works, list) and all(isinstance(x, dict) for x in works),
            "works 须为对象数组。",
        )
        ov = _live_overrides(d.get("overrides"), use_live=d.get("useOverrides", True) is not False)
        if d.get("validate", True):
            validate(answers)
        try:
            raw_result = classify(answers, verified_reports, works)
        except ValueError:
            raise
        except (KeyError, TypeError, AttributeError, ZeroDivisionError) as exc:
            raise ValueError("答卷或报告字段结构不完整，请检查输入格式。") from exc
        record = {
            "answers": answers,
            "verifiedReports": verified_reports,
            "works": works,
            "result": raw_result,
        }
        view = plain_result_view(raw_result, record)
        ordered = view["types"]
        return {
            "result": view,
            "parentCards": parent_cards(view, record, overrides=ov),
            "parentCta": parent_cta(ov)[0],
            "teacherRoles": role_cards(ordered, overrides=ov),
            "typeScripts": type_script_view(ordered, overrides=ov),
            "twicePair": view.get("twicePair"),
        }

    @router.post("/extract/report")
    def engine_extract_report(req: Request, d: dict[str, Any]):
        require_engine_auth(req)
        if not callable(process_fn):
            raise HTTPException(503, "文件解析工作进程未就绪。")
        ext = _extract_ext(d.get("filename"), "pdf")
        scale = str(d.get("scale") or "four-v2").strip()
        need(scale in ("", "four-v2"), "scale 参数无效。")
        raw = _decode_b64_payload(d.get("dataBase64"), "报告文件")
        parts = process_fn(raw, ext, "report", True, current=(scale == "four-v2"))
        inventory: dict[str, Any] = {}
        for part in parts:
            if isinstance(part, dict) and "_document" in part:
                inventory.update(part.pop("_document") or {})
        return {"ok": True, "parts": parts, "inventory": inventory}

    @router.post("/extract/artwork")
    def engine_extract_artwork(req: Request, d: dict[str, Any]):
        require_engine_auth(req)
        if not callable(process_fn):
            raise HTTPException(503, "作品分析工作进程未就绪。")
        ext = _extract_ext(d.get("filename"), "jpg")
        consent = d.get("consent", True) is not False
        raw = _decode_b64_payload(d.get("dataBase64"), "作品文件")
        observations = process_fn(raw, ext, "art", consent, current=True)
        return {"ok": True, "pages": len(observations), "observations": observations}

    @router.post("/student-script")
    def engine_student_script(req: Request, d: dict[str, Any]):
        require_engine_auth(req)
        record = d.get("record")
        need(isinstance(record, dict), "record 须为包含 answers 与 result 的对象。")
        ov = _live_overrides(d.get("overrides"), use_live=d.get("useOverrides", True) is not False)
        answers = record.get("answers")
        if answers is not None:
            need(isinstance(answers, dict), "record.answers 须为对象。")
        if "result" not in record and isinstance(answers, dict):
            vr = record.get("verifiedReports") or []
            wk = record.get("works") or []
            need(isinstance(vr, list) and all(isinstance(x, dict) for x in vr), "verifiedReports 须为对象数组。")
            need(isinstance(wk, list) and all(isinstance(x, dict) for x in wk), "works 须为对象数组。")
            try:
                validate(answers)
                computed = classify(answers, vr, wk)
            except ValueError:
                raise
            except (KeyError, TypeError, AttributeError, ZeroDivisionError) as exc:
                raise ValueError("record.answers 缺少必要字段。") from exc
            record = dict(record, result=computed)
        if not permits_script(record):
            return {"supported": False, "version": SCRIPT_VERSION, "items": []}
        acquired = False
        if script_pool is not None:
            acquired = script_pool.acquire(timeout=30)
            if not acquired:
                raise HTTPException(503, "当前同时生成的解读较多，请稍后重试。")
        try:
            generated = evaluate_student_script(record)
        except Exception as exc:
            logger.exception("无状态专项解读生成失败")
            raise HTTPException(503, "本生话术暂时无法生成，请稍后重试。") from exc
        finally:
            if acquired and script_pool is not None:
                script_pool.release()
        return hydrate_script(generated, {}, overrides=ov)

    @router.post("/chat")
    def engine_chat(req: Request, d: dict[str, Any]):
        require_engine_auth(req)
        raw_msg = d.get("message", "")
        need(isinstance(raw_msg, str), "message 须为字符串。")
        msg = raw_msg.strip()
        need(len(msg) <= MAX_MESSAGE_CHARS, f"单条提问不能超过 {MAX_MESSAGE_CHARS} 字。")
        imgs = normalize_chat_images(d.get("images"))
        need(bool(msg) or bool(imgs), "请输入问题或附带图片。")
        hist = d.get("history")
        need(hist is None or (isinstance(hist, list) and len(hist) <= 40), "history 格式无效。")
        student_record = d.get("studentRecord")
        need(student_record is None or isinstance(student_record, dict), "studentRecord 须为对象。")
        scrub_names: list[str] = []
        if student_record is not None:
            if "answers" in student_record and student_record["answers"] is not None:
                need(isinstance(student_record["answers"], dict), "studentRecord.answers 须为对象。")
            if "result" in student_record and student_record["result"] is not None:
                need(isinstance(student_record["result"], dict), "studentRecord.result 须为对象。")
            rec_name = student_record.get("name")
            if isinstance(rec_name, str) and rec_name.strip():
                scrub_names.append(rec_name.strip())
        extra_names = d.get("scrubNames")
        if extra_names is not None:
            need(
                isinstance(extra_names, list)
                and len(extra_names) <= 10
                and all(isinstance(x, str) for x in extra_names),
                "scrubNames 须为不超过 10 项的字符串列表。",
            )
            for nm in extra_names:
                if nm.strip() and nm.strip() not in scrub_names:
                    scrub_names.append(nm.strip())
        raw_ext_ctx = d.get("externalAiContext")
        ext_ai_ctx = _sanitize_kv_dict(raw_ext_ctx, "externalAiContext") if raw_ext_ctx is not None else None
        overrides = _live_overrides(d.get("overrides"), use_live=d.get("useOverrides", True) is not False)
        result_view = (
            plain_result_view(student_record.get("result") or {}, student_record)
            if student_record is not None
            else None
        )
        try:
            reply = ask_profile_assistant(
                msg,
                images_b64=imgs,
                history=hist,
                student_record=student_record,
                result_view=result_view,
                external_ai_context=ext_ai_ctx or None,
                overrides=overrides,
                scrub_names=tuple(scrub_names),
            )
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc
        except Exception as exc:
            logger.exception("无状态 AI 分型助手调用失败")
            raise HTTPException(503, "分型助手暂时无法响应，请稍后重试。") from exc
        paragraphs = [p.strip() for p in reply.split("\n\n") if p.strip()]
        return {"reply": reply, "paragraphs": paragraphs}

    @router.post("/humanize")
    def engine_humanize(req: Request, d: dict[str, Any]):
        require_engine_auth(req)
        text = d.get("text")
        need(isinstance(text, str) and bool(text.strip()), "text 不能为空。")
        max_chars = d.get("maxChars", MAX_REPLY_CHARS)
        need(isinstance(max_chars, int) and not isinstance(max_chars, bool) and 50 <= max_chars <= 1000, "maxChars 需在 50 至 1000 之间。")
        cleaned = sanitize_chat_reply(text, max_chars=max_chars)
        paragraphs = [p.strip() for p in cleaned.split("\n\n") if p.strip()]
        return {"text": cleaned, "paragraphs": paragraphs}

    @router.post("/faq-summarize")
    def engine_faq_summarize(req: Request, d: dict[str, Any]):
        require_engine_auth(req)
        mode = str(d.get("mode") or "general").strip()
        need(mode in ("general", "student"), "mode 仅支持 general 或 student。")
        raw_q = d.get("questions")
        need(isinstance(raw_q, list) and len(raw_q) <= 100, "questions 须为不超过 100 项的列表。")
        weighted: list[tuple[str, int]] = []
        for item in raw_q:
            if isinstance(item, str) and item.strip():
                clean_q = redact_phones(item.strip())[:120]
                if clean_q:
                    weighted.append((clean_q, 1))
            elif isinstance(item, dict) and isinstance(item.get("question"), str):
                clean_q = redact_phones(item["question"].strip())[:120]
                if clean_q:
                    cnt = item.get("count", 1)
                    weighted.append((clean_q, int(cnt) if isinstance(cnt, int) and not isinstance(cnt, bool) and cnt > 0 else 1))
        qs, ok = summarize_weekly_faqs(mode, weighted)
        return {"questions": qs, "clustered": ok}

    return router
