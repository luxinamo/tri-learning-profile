"""Self-contained speech library loader, Part 1 type scripts, and Part 2 real-time generator.

All tag definitions, speech entries, and 6-type three-section scripts live inside
`speech_library/` in this repository, with zero external file references.
Only PII-free structured learning indicators are sent to DeepSeek.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import hashlib
import logging
import os
import re
import time
from typing import Any, Callable

import httpx

logger = logging.getLogger(__name__)

from advice import MODEL, _http_client, credential, unique_fields
from profile_review import project_archive
from roles import ROLES, order_types_for_display
from speech_guard import EVAL_SYSTEM_PROMPT, permits_script, validate_batch
from rules import (
    A,
    B,
    CONTEXTS,
    CURRENT,
    E,
    FORM,
    G,
    ITEMS,
    NAMES,
    R,
    ROOT,
    S,
    TASKS,
    TYPES,
    grade as score_band,
    labels_for,
    quiz_level,
)

_ORIGINAL_HTTPX_POST = httpx.post
LIB_DIR = ROOT / "speech_library"
TAGS_DOC = json.loads((LIB_DIR / "tags.json").read_text(encoding="utf-8"))
ENTRIES_DOC = json.loads((LIB_DIR / "entries.json").read_text(encoding="utf-8"))
TYPE_SCRIPTS_DOC = json.loads((LIB_DIR / "type_scripts.json").read_text(encoding="utf-8"))

LIB_VERSION: str = ENTRIES_DOC["version"]
MATCH_LOGIC_VERSION = "2026.12.19.expc.1"

TAGS: list[dict[str, Any]] = TAGS_DOC["tags"]
TAG_BY_ID: dict[str, dict[str, Any]] = {t["id"]: t for t in TAGS}
ENTRIES: list[dict[str, Any]] = ENTRIES_DOC["entries"]
ENTRY_BY_ID: dict[str, dict[str, Any]] = {e["id"]: e for e in ENTRIES}
TYPE_SCRIPTS: dict[str, dict[str, list[str]]] = TYPE_SCRIPTS_DOC["types"]

SECTION_META: tuple[tuple[str, str], ...] = (
    ("traits", "这个分型的孩子的特点是什么"),
    ("schoolMismatch", "为什么说学校的教育方式不适合咱们孩子"),
    ("approach", "适合孩子的学习方式和方案是什么"),
)
SECTION_TITLE = dict(SECTION_META)
TYPE_ORDER = {t: i for i, t in enumerate((A, S, E, B, R, G))}
CATEGORY_PRIORITY = {"trait": 0, "type": 1, "goal": 2, "advice": 3, "stage": 4}
HIGH_GRADE_RANK = {"high": 0, "medium": 1, "low": 2}
HIGH_GRADE_LABEL = {"high": "高·高", "medium": "高·中", "low": "高·低"}


def _build_para_index() -> dict[str, dict[str, Any]]:
    """Build canonical paragraph index pointing back to exact original paragraphs."""
    index: dict[str, dict[str, Any]] = {}
    type_refs: dict[str, list[dict[str, str]]] = {}
    for tname, sec_map in TYPE_SCRIPTS.items():
        for sec_key, _ in SECTION_META:
            for pid in sec_map.get(sec_key, ()):
                type_refs.setdefault(pid, []).append(
                    {"type": tname, "section": sec_key, "sectionTitle": SECTION_TITLE[sec_key]}
                )

    for entry in ENTRIES:
        eid = entry["id"]
        for p in entry["paragraphs"]:
            pid = p["id"]
            is_owner = pid == f"{eid}:{p['index']}"
            rec = index.get(pid)
            if rec is None:
                index[pid] = {
                    "id": pid,
                    "text": p["text"],
                    "entryId": eid,
                    "entryTitle": entry["title"],
                    "paraIndex": p["index"],
                    "entries": [eid],
                    "tagIds": list(entry["tagIds"]),
                    "profileTypes": list(entry["profileTypes"]),
                    "inTypeScripts": list(type_refs.get(pid, ())),
                }
            else:
                if is_owner:
                    rec["entryId"] = eid
                    rec["entryTitle"] = entry["title"]
                    rec["paraIndex"] = p["index"]
                if eid not in rec["entries"]:
                    rec["entries"].append(eid)
                for tid in entry["tagIds"]:
                    if tid not in rec["tagIds"]:
                        rec["tagIds"].append(tid)
                for pt in entry["profileTypes"]:
                    if pt not in rec["profileTypes"]:
                        rec["profileTypes"].append(pt)
    return index


PARA_INDEX: dict[str, dict[str, Any]] = _build_para_index()


def _vote_info(para_id: str, votes: dict[str, dict[str, int]] | None) -> dict[str, int]:
    if not votes or para_id not in votes:
        return {"up": 0, "down": 0, "mine": 0}
    v = votes[para_id]
    return {
        "up": int(v.get("up", 0)),
        "down": int(v.get("down", 0)),
        "mine": int(v.get("mine", 0)),
    }


def _para_payload(
    pid: str,
    votes: dict[str, dict[str, int]] | None = None,
    overrides: dict[str, str] | None = None,
) -> dict[str, Any]:
    meta = PARA_INDEX[pid]
    has_override = bool(overrides and pid in overrides)
    text = overrides[pid] if has_override else meta["text"]
    return {
        "id": pid,
        "text": text,
        "edited": has_override,
        "entryId": meta["entryId"],
        "entryTitle": meta["entryTitle"],
        "paraIndex": meta["paraIndex"],
        **_vote_info(pid, votes),
    }


def type_script_view(
    types: list[str] | tuple[str, ...],
    votes: dict[str, dict[str, int]] | None = None,
    overrides: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Return Part 1 three-section scripts for the given profile types (in order)."""
    out = []
    for kind in dict.fromkeys(types):
        if kind not in TYPE_SCRIPTS:
            continue
        sec_map = TYPE_SCRIPTS[kind]
        out.append(
            {
                "type": kind,
                "sections": [
                    {
                        "key": sec_key,
                        "title": sec_title,
                        "paragraphs": [
                            _para_payload(pid, votes, overrides)
                            for pid in sec_map.get(sec_key, ())
                        ],
                    }
                    for sec_key, sec_title in SECTION_META
                ],
            }
        )
    return out


def catalog_view(
    votes: dict[str, dict[str, int]] | None = None,
    overrides: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Return complete self-contained cross-index catalog for the teacher 话术清单 page."""
    entries_out = []
    for entry in ENTRIES:
        core_types = sorted(
            {
                ref["type"]
                for p in entry["paragraphs"]
                for ref in PARA_INDEX[p["id"]]["inTypeScripts"]
            },
            key=lambda x: TYPE_ORDER.get(x, 99),
        )
        entries_out.append(
            {
                "id": entry["id"],
                "kind": entry["kind"],
                "primaryTagId": entry["primaryTagId"],
                "tagIds": list(entry["tagIds"]),
                "profileTypes": list(entry["profileTypes"]),
                "title": entry["title"],
                "coreTypes": core_types,
                "paragraphs": [
                    {
                        "id": p["id"],
                        "index": p["index"],
                        "text": overrides[p["id"]] if (overrides and p["id"] in overrides) else p["text"],
                        "edited": bool(overrides and p["id"] in overrides),
                        "ownerEntryId": PARA_INDEX[p["id"]]["entryId"],
                        "ownerEntryTitle": PARA_INDEX[p["id"]]["entryTitle"],
                        "ownerParaIndex": PARA_INDEX[p["id"]]["paraIndex"],
                        "coreRefs": PARA_INDEX[p["id"]]["inTypeScripts"],
                        **_vote_info(p["id"], votes),
                    }
                    for p in entry["paragraphs"]
                ],
            }
        )
    return {
        "version": LIB_VERSION,
        "tags": TAGS,
        "types": [A, S, E, B, R, G],
        "sections": [{"key": k, "title": t} for k, t in SECTION_META],
        "canonicalCount": len(PARA_INDEX),
        "entries": entries_out,
    }


def hydrate_script(
    script: dict[str, Any],
    votes: dict[str, dict[str, int]] | None = None,
    overrides: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Attach live vote counts and canonical (or admin-edited) text onto a cached Part 2 script."""
    if not script or not script.get("supported"):
        return dict(script or {"supported": False, "version": SCRIPT_VERSION, "items": []})
    items = []
    for item in script.get("items", ()):
        paras = []
        for p in item.get("paragraphs", ()):
            pid = p.get("id")
            if pid in PARA_INDEX:
                paras.append(_para_payload(pid, votes, overrides))
            else:
                paras.append({**p, **_vote_info(str(pid or ""), votes)})
        items.append({**item, "paragraphs": paras})
    return {**script, "items": items}


# ---------------------------------------------------------------------------
# Questionnaire normalization & tag matching (four-v2 / four-v1 only)
# ---------------------------------------------------------------------------

GRADE_STAGE = {
    **{g: "stage:preschool" for g in FORM["identity"]["grade"]["幼儿园"]},
    "幼儿园": "stage:preschool",
    "幼儿园托班": "stage:preschool",
    "幼儿园小班": "stage:preschool",
    "幼儿园中班": "stage:preschool",
    "幼儿园大班": "stage:preschool",
    "一年级": "stage:lower",
    "二年级": "stage:lower",
    "三年级": "stage:middle",
    "四年级": "stage:middle",
    "五年级": "stage:upper",
    "六年级": "stage:upper",
    **{g: "stage:junior" for g in FORM["identity"]["grade"]["初中"]},
    "七年级": "stage:junior",
    "八年级": "stage:junior",
    "九年级": "stage:junior",
    "初中": "stage:junior",
    "Year7": "stage:junior",
}

STAGE_LABELS = {
    "stage:preschool": "学前/幼儿园",
    "stage:lower": "小学低年级（一、二年级）",
    "stage:middle": "小学中年级（三、四年级）",
    "stage:upper": "小学高年级（五、六年级）",
    "stage:junior": "初中阶段（初一至初三）",
}

_PRIMARY_STAGES = frozenset({"stage:lower", "stage:middle", "stage:upper"})
_SCHOOL_STAGES = frozenset({"stage:lower", "stage:middle", "stage:upper", "stage:junior"})

# Stage-bound entries that do not carry a `stage:*` tag in `tagIds`
ENTRY_ALLOWED_STAGES: dict[str, frozenset[str]] = {
    "C249": frozenset({"stage:upper"}),
    "C240": frozenset({"stage:lower", "stage:middle"}),
    "S064": frozenset({"stage:middle", "stage:upper", "stage:junior"}),
    "S068": _PRIMARY_STAGES,
    "S069": _PRIMARY_STAGES,
    "S070": _PRIMARY_STAGES,
    "S081": _PRIMARY_STAGES,
    "S091": _PRIMARY_STAGES,
    "C005": _PRIMARY_STAGES,
    "C008": _PRIMARY_STAGES,
    "C010": _PRIMARY_STAGES,
    "C103": _PRIMARY_STAGES,
    "C116": _PRIMARY_STAGES,
    "C122": _PRIMARY_STAGES,
    "C151": frozenset({"stage:lower", "stage:middle"}),
    "C171": _PRIMARY_STAGES,
    "C177": _PRIMARY_STAGES,
    "C205": _PRIMARY_STAGES,
    "C210": _PRIMARY_STAGES,
    "C214": frozenset({"stage:middle", "stage:upper"}),
    "C244": _PRIMARY_STAGES,
    "C290": _PRIMARY_STAGES,
    "A011": _PRIMARY_STAGES,
    "A025": _PRIMARY_STAGES,
    "A026": _PRIMARY_STAGES,
    "A027": _PRIMARY_STAGES,
    "A029": _PRIMARY_STAGES,
    "A030": frozenset({"stage:middle", "stage:upper"}),
    "P002": _PRIMARY_STAGES,
    "P003": _PRIMARY_STAGES,
    "A028": _SCHOOL_STAGES,
    "S032": _SCHOOL_STAGES,
    "S053": _SCHOOL_STAGES,
    "S058": _SCHOOL_STAGES,
    "S063": _SCHOOL_STAGES,
    "S098": _SCHOOL_STAGES,
    "S102": _SCHOOL_STAGES,
    "S150": _SCHOOL_STAGES,
    "S152": _SCHOOL_STAGES,
    "C063": _SCHOOL_STAGES,
    "C068": _SCHOOL_STAGES,
    "C069": _SCHOOL_STAGES,
    "C081": _SCHOOL_STAGES,
    "C114": _SCHOOL_STAGES,
    "C117": _SCHOOL_STAGES,
    "C118": _SCHOOL_STAGES,
    "C128": _SCHOOL_STAGES,
    "C153": _SCHOOL_STAGES,
    "C155": _SCHOOL_STAGES,
    "C172": _SCHOOL_STAGES,
    "C178": _SCHOOL_STAGES,
    "C265": _SCHOOL_STAGES,
    "C273": _SCHOOL_STAGES,
    "C319": _SCHOOL_STAGES,
    "P004": _SCHOOL_STAGES,
    "P006": _SCHOOL_STAGES,
    "P007": _SCHOOL_STAGES,
}

# Entries whose text explicitly presupposes existing >=90 high exam scores.
# Relative-strength cultivation ("扬长培优", e.g. A028/C244) stays eligible for low-score students.
ENTRY_REQUIRE_HIGH_SCORE: frozenset[str] = frozenset({"S149", "C357", "P002"})

GOAL_TAGS = {
    "建立学好数学的信心": ("goal:confidence", "advice:small_wins", "advice:beyond_scores"),
    "跟上学校进度": ("goal:school_exam", "advice:prereq_preview", "advice:dual_goals"),
    "提高计算能力": ("goal:capability", "trait:calc_fluency", "advice:fluency_shortcuts"),
    "提高思维能力": ("goal:capability", "advice:visual_concrete"),
    "让数学成为优势学科": ("goal:strength_subject", "advice:beyond_scores"),
    "为初中做好准备": ("goal:junior_high", "goal:long_term_ahead"),
    "参加奥数竞赛": ("goal:olympiad", "goal:strength_subject"),
}

# Include evidence contract, library, prompts, and matching/gating tables in cache keys.
_DEPENDENCIES = json.dumps(
    [
        LIB_VERSION,
        MATCH_LOGIC_VERSION,
        TAGS_DOC,
        ENTRIES_DOC,
        TYPE_SCRIPTS_DOC,
        EVAL_SYSTEM_PROMPT,
        MODEL,
        {k: sorted(v) for k, v in ENTRY_ALLOWED_STAGES.items()},
        sorted(ENTRY_REQUIRE_HIGH_SCORE),
        GRADE_STAGE,
        GOAL_TAGS,
    ],
    ensure_ascii=False,
    sort_keys=True,
    separators=(",", ":"),
).encode()
SCRIPT_VERSION = "script-v2:" + hashlib.sha256(_DEPENDENCIES).hexdigest()
del _DEPENDENCIES

DIFFICULTY_KEYS = (
    "calc",
    "concept",
    "word",
    "read",
    "write",
    "listen",
    "express",
    "forget",
    "mood",
    "resist",
    "school",
    "rigid",
    "start",
    "focus",
    "finish",
    "topic",
)


def _normalize_four(answers: dict[str, Any]) -> dict[str, Any] | None:
    """Project four-v1 into four-v2 shape without mutating the source record."""
    scale = answers.get("scale")
    if scale not in ("four-v1", "four-v2"):
        return None
    if scale == "four-v2":
        return answers
    try:
        return project_archive(answers)
    except Exception:
        # Fallback for older archived four-v1 snapshots missing newer identity fields.
        old = answers.get("scores", {})
        scores = {k: old.get(k) for k in CURRENT}
        detail = {
            k: list(v)
            for k, v in answers.get("detail", {}).items()
            if k in CURRENT and k not in TASKS
        }
        for k in TASKS:
            pair = [old.get(k), old.get(k + "Life")]
            high = [label for label, n in zip(CONTEXTS, pair) if n in (3, 4)]
            if high:
                detail[k] = high
            scores[k] = (
                max(n for n in pair if n is not None)
                if high or None not in pair
                else None
            )
        return dict(answers, scale="four-v2", scores=scores, detail=detail)


def _item_label(key: str, val: int | None) -> str:
    if val is None or not (1 <= val <= 4):
        return "不清楚"
    return labels_for(key)[val - 1]


def _item_display_name(key: str) -> str:
    return NAMES[key].removeprefix("学习") if key in TASKS else NAMES[key]


def _format_signal(key: str, scores: dict[str, Any], detail: dict[str, list[str]]) -> str:
    val = scores.get(key)
    lbl = _item_label(key, val)
    name = _item_display_name(key)
    dets = detail.get(key) or []
    suffix = f"（{'、'.join(dets)}）" if dets else ""
    return f"{name}选了“{lbl}”{suffix}"


def _safe_band(answers: dict[str, Any], subject: str) -> int:
    try:
        return score_band(answers, subject)
    except Exception:
        return -1


def match_tags(record: dict[str, Any]) -> dict[str, Any] | None:
    """Map a four-level student record to matched library tags and zero-truncation candidate entries."""
    raw_answers = record.get("answers", {})
    answers = _normalize_four(raw_answers)
    if answers is None:
        return None

    scores = answers.get("scores", {})
    detail = answers.get("detail", {})
    result = record.get("result", {})
    types = [t for t in order_types_for_display(result, record) if t in TYPE_SCRIPTS]

    # tag_id -> {"highlighted": bool, "signals": list[str]}
    matched: dict[str, dict[str, Any]] = {}

    def add(tid: str, signal: str = "", *, highlight: bool = False) -> None:
        if tid not in TAG_BY_ID:
            return
        slot = matched.setdefault(tid, {"highlighted": False, "signals": []})
        if highlight:
            slot["highlighted"] = True
        if signal and signal not in slot["signals"]:
            slot["signals"].append(signal)

    # 1. Profile types (primary & secondary)
    for idx, t in enumerate(types):
        t_name = ROLES[t][0] if t in ROLES else t
        add(f"type:{t}", f"评测分型第 {idx + 1} 方向：{t_name}", highlight=True)
    if any(t in (B, S, E) for t in types):
        add("goal:change_path", f"分型为 {' / '.join(ROLES[x][0] if x in ROLES else x for x in types)}")

    # A diagnosis is not itself a retained teaching direction.
    # Only the local, ordered types above can activate a type-specific bucket.
    # 2. Grade & school route
    grade_str = (answers.get("grade") or "").strip()
    student_stage = GRADE_STAGE.get(grade_str)
    if student_stage:
        add(student_stage, f"当前年级：{grade_str}")
    if answers.get("schoolType") == "国际":
        add("bg:international", "学校类型：国际", highlight=True)

    # 3. Four-level questionnaire items (3 = 经常/喜欢, 4 = 严重/总是/很喜欢)
    math_band = _safe_band(answers, "math")
    chinese_band = _safe_band(answers, "chinese")

    def is_high(k: str) -> bool:
        return scores.get(k) in (3, 4)

    def is_sev(k: str) -> bool:
        return scores.get(k) == 4

    high_diff_count = sum(1 for k in DIFFICULTY_KEYS if is_high(k))
    sev_diff_count = sum(1 for k in DIFFICULTY_KEYS if is_sev(k))

    if is_high("calc"):
        sig = _format_signal("calc", scores, detail)
        math_pct = _score_pct(answers, "math")
        if student_stage == "stage:preschool":
            low_math = False
        elif student_stage == "stage:junior":
            low_math = math_band in (0, 1) or (math_pct is not None and math_pct < 80)
        else:
            low_math = 0 <= math_band <= 2
        sev = is_sev("calc") or low_math
        add("trait:calc_fluency", sig, highlight=sev)
        add("advice:fluency_shortcuts", sig, highlight=is_sev("calc"))

    if is_high("concept"):
        sig = _format_signal("concept", scores, detail)
        add("trait:concept_weak", sig, highlight=is_sev("concept"))
        add("advice:visual_concrete", sig)
        add("advice:split_burden", sig)
        add("advice:prereq_preview", sig)

    if is_high("word"):
        sig = _format_signal("word", scores, detail)
        add("trait:reading_semantics", sig, highlight=is_sev("word"))
        add("advice:reading_structure", sig, highlight=is_sev("word"))
        add("advice:visual_concrete", sig)

    if is_high("read"):
        sig = _format_signal("read", scores, detail)
        add("trait:reading_semantics", sig, highlight=is_sev("read"))
        add("advice:reading_structure", sig, highlight=is_sev("read"))

    if is_high("write"):
        sig = _format_signal("write", scores, detail)
        add("trait:writing_burden", sig, highlight=is_sev("write"))
        add("advice:writing_relief", sig, highlight=is_sev("write"))
        add("advice:split_burden", sig)

    if is_high("listen"):
        sig = _format_signal("listen", scores, detail)
        add("trait:sensory_pace", sig, highlight=is_sev("listen"))
        add("advice:short_instructions", sig)

    if is_high("express"):
        sig = _format_signal("express", scores, detail)
        add("trait:reading_semantics", sig)
        add("advice:short_instructions", sig)

    if is_high("forget"):
        forget_dets = detail.get("forget") or []
        forget_material_only = bool(forget_dets) and "常忘记所学" not in forget_dets
        if not forget_material_only:
            sig = _format_signal("forget", scores, detail)
            add("trait:memory_wm", sig, highlight=is_sev("forget"))
            add("advice:chunk_routine", sig)

    if is_high("mood"):
        sig = _format_signal("mood", scores, detail)
        math_pct = _score_pct(answers, "math")
        chinese_pct = _score_pct(answers, "chinese")
        if student_stage == "stage:preschool":
            strong_math = strong_chi = False
            band_note = ""
        elif student_stage == "stage:junior":
            strong_math = math_band == 3 or (math_pct is not None and math_pct >= 80)
            strong_chi = chinese_band == 3 or (chinese_pct is not None and chinese_pct >= 80)
            band_note = "且初中成绩在中等及以上（80分及以上）"
        else:
            strong_math = math_band == 3
            strong_chi = chinese_band == 3
            band_note = "且学科成绩在 90 分及以上"
        add("trait:anxiety_avoidance", sig, highlight=is_sev("mood") or strong_math)
        add("advice:emotion_coop", sig, highlight=is_sev("mood"))
        add("advice:small_wins", sig)
        add("family:parent_load", sig)
        if strong_math or strong_chi:
            add("advice:beyond_scores", f"{sig}，{band_note}")

    if is_high("resist"):
        sig = _format_signal("resist", scores, detail)
        add("trait:rules_rigid", sig, highlight=is_sev("resist"))
        if is_sev("resist"):
            add("trait:school_refusal", sig, highlight=True)
        add("advice:parent_rules", sig, highlight=is_sev("resist"))
        add("advice:home_division", sig)
        add("family:parent_load", sig)

    if is_high("school"):
        sig = _format_signal("school", scores, detail)
        add("trait:rules_rigid", sig, highlight=is_sev("school"))
        add("advice:home_school", sig)

    if is_high("rigid"):
        sig = _format_signal("rigid", scores, detail)
        add("trait:rules_rigid", sig, highlight=is_sev("rigid"))
        add("advice:chunk_routine", sig)
        add("advice:short_instructions", sig)

    exec_highs = [k for k in ("start", "focus", "finish") if is_high(k)]
    if exec_highs:
        study_exec = [
            k
            for k in exec_highs
            if not (detail.get(k) or []) or "学习任务" in (detail.get(k) or [])
        ]
        life_only_exec = [k for k in exec_highs if k not in study_exec]
        if study_exec:
            sev = any(is_sev(k) for k in study_exec)
            for k in study_exec:
                sig = _format_signal(k, scores, detail)
                add("trait:attention_start", sig, highlight=sev)
                add("advice:chunk_routine", sig, highlight=sev)
                add("advice:accompany_focus", sig)
                add("advice:one_two_goals", sig)
                add("advice:small_wins", sig)
        if life_only_exec:
            sev = any(is_sev(k) for k in life_only_exec)
            for k in life_only_exec:
                sig = _format_signal(k, scores, detail)
                add("trait:attention_start", sig, highlight=sev)
                add("advice:small_wins", sig)

    if is_high("absorb") or is_high("repeat"):
        for k in ("absorb", "repeat"):
            if is_high(k):
                add("advice:interest_entry", _format_signal(k, scores, detail))

    if is_high("logic"):
        sig = _format_signal("logic", scores, detail)
        add("trait:logic_strength", sig, highlight=is_sev("logic"))
        add("advice:beyond_scores", sig)
        add("advice:interest_entry", sig)

    social_sigs = []
    if scores.get("talk") in (1, 2):
        social_sigs.append(_format_signal("talk", scores, detail))
    if is_high("topic"):
        social_sigs.append(_format_signal("topic", scores, detail))
    if is_high("refuse"):
        social_sigs.append(_format_signal("refuse", scores, detail))
    if social_sigs:
        sev = scores.get("talk") == 1 or is_sev("topic") or is_sev("refuse")
        for sig in social_sigs:
            add("trait:social_peer", sig, highlight=sev)
            add("advice:social_scripts", sig, highlight=sev)

    # Multi-difficulty / coordination advice (avoid fabricating unasked caregiver conflict)
    if high_diff_count >= 4 or sev_diff_count >= 2:
        add("advice:one_two_goals", f"量表中有 {high_diff_count} 项明显困难（3～4 档）")
    if high_diff_count >= 3 or E in types:
        sig = (
            f"量表中有 {high_diff_count} 项明显困难（3～4 档）"
            if high_diff_count >= 3
            else "分型提示能力表现不均衡，需先定位真实水位"
        )
        add("advice:assess_level", sig)
    if student_stage != "stage:preschool" and (
        high_diff_count >= 4
        or (high_diff_count >= 3 and len(answers.get("goals", ())) >= 2)
    ):
        sig = f"量表中有 {high_diff_count} 项明显困难（3～4 档）"
        add("advice:dual_goals", sig)
        add("family:goal_alignment", sig)

    # 4. Family goals (explicit parent selection)
    for goal in answers.get("goals", ()):
        mapped = GOAL_TAGS.get(goal)
        if not mapped:
            continue
        sig = f"家庭期望：{goal}"
        for idx, tid in enumerate(mapped):
            add(tid, sig, highlight=(idx == 0))

    # 5. Collect 100% of standalone entries + 100% of triggered cross entries
    # grouped by primaryTagId (every triggered cross entry's primaryTagId is
    # guaranteed to be in matched_ids, ensuring 100% lossless coverage with
    # zero duplicate evaluation across buckets).
    matched_ids = set(matched)
    math_pct = _score_pct(answers, "math")
    junior_mid_or_above = student_stage == "stage:junior" and (
        math_band == 3 or (math_pct is not None and math_pct >= 80)
    )
    buckets: dict[str, list[dict[str, Any]]] = {}
    for entry in ENTRIES:
        eid = entry["id"]
        if entry["kind"] == "standalone":
            if entry["primaryTagId"] not in matched_ids:
                continue
        else:
            if not (set(entry["tagIds"]) <= matched_ids):
                continue
        allowed_stages = ENTRY_ALLOWED_STAGES.get(eid)
        if allowed_stages is not None and (not student_stage or student_stage not in allowed_stages):
            continue
        if eid in ENTRY_REQUIRE_HIGH_SCORE:
            if eid == "S149":
                if not (math_band == 3 or junior_mid_or_above):
                    continue
            elif math_band != 3:
                continue
        if eid == "C265" and not (
            "goal:strength_subject" in matched_ids
            or "goal:olympiad" in matched_ids
            or math_band == 3
            or junior_mid_or_above
        ):
            continue
        buckets.setdefault(entry["primaryTagId"], []).append(entry)

    # Order tags deterministically: highlighted first, then category priority, then catalog order
    tag_order = {t["id"]: i for i, t in enumerate(TAGS)}
    ordered_tags = sorted(
        matched,
        key=lambda tid: (
            0 if matched[tid]["highlighted"] else 1,
            CATEGORY_PRIORITY.get(TAG_BY_ID[tid]["category"], 9),
            tag_order.get(tid, 999),
        ),
    )

    return {
        "answers": answers,
        "types": types,
        "matched": matched,
        "orderedTags": ordered_tags,
        "buckets": buckets,
    }


def _score_pct(answers: dict[str, Any], subject: str) -> float | None:
    if answers.get(subject) == "填写得分和满分":
        s, full = answers.get(subject + "Score"), answers.get(subject + "Full")
        if s is not None and full:
            return s * 100.0 / full
    return None


def _score_display(answers: dict[str, Any], subject: str) -> str:
    val = answers.get(subject, "")
    if val == "填写得分和满分":
        s, full = answers.get(subject + "Score"), answers.get(subject + "Full")
        if s is not None and full:
            pct = round(s * 100 / full)
            return f"{s:g}/{full:g}（约 {pct}%）"
    return str(val or "未填")


def _academic_level(
    answers: dict[str, Any], subject: str, stage: str | None = None
) -> str:
    if stage == "stage:preschool":
        return "学前阶段（不以小学卷面分数标准定级）"
    band = _safe_band(answers, subject)
    if band < 0:
        return "没有考试或暂无稳定成绩"
    pct = _score_pct(answers, subject)
    if stage == "stage:junior":
        if band == 3:
            return "优秀（初中90分及以上）"
        if pct is not None:
            if pct >= 80:
                return "中等（初中80～89分）"
            if pct >= 60:
                return "偏下（初中60～79分）"
            return "显著低下（低于60分，属初中学习障碍级水平）"
        if band == 2:
            return "中等至偏下（初中70～89分档；初中80～89为中等，60～79为偏下）"
        if band == 1:
            return "偏下至学习障碍区间（初中40～69分档；初中60～79为偏下，60以下为学习障碍）"
        return "显著低下（低于60分，属初中学习障碍级水平）"
    if band == 3:
        return "正常（90分及以上）"
    if band in (0, 1) or (pct is not None and pct < 80):
        return "显著低下（低于80分，属学习障碍级水平）"
    return "成绩低下（低于90分，常规班级中处于落后区间；若低于80分属学习障碍级水平）"


def _score_fact_suffix(
    answers: dict[str, Any], subject: str, stage: str | None = None
) -> str:
    if stage == "stage:preschool":
        return "（学前阶段，不以小学卷面分数定级）"
    band = _safe_band(answers, subject)
    pct = _score_pct(answers, subject)
    if stage == "stage:junior":
        if band == 3:
            return "（初中90分及以上，属优秀）"
        if pct is not None:
            if pct >= 80:
                return "（初中80～89分，属中等）"
            if pct >= 60:
                return "（初中60～79分，属偏下）"
            return "（低于60分，属初中学习障碍级低下水平）"
        if band == 2:
            return "（初中70～89分档，属中等至偏下）"
        if band == 1:
            return "（初中40～69分档，属偏下至学习障碍区间）"
        return "（低于60分，属初中学习障碍级低下水平）"
    if band == 3:
        return "（90分及以上）"
    if band in (0, 1) or (pct is not None and pct < 80):
        return "（低于80分，属学习障碍级低下水平）"
    return "（低于90分，属成绩低下）"


def build_student_profile(record: dict[str, Any], answers: dict[str, Any]) -> dict[str, Any]:
    """Build a strictly PII-free structured profile packet for DeepSeek evaluation."""
    scores = answers.get("scores", {})
    detail = answers.get("detail", {})
    result = record.get("result", {})

    severe_issues = []
    frequent_issues = []
    mild_or_absent = []
    for key in DIFFICULTY_KEYS:
        val = scores.get(key)
        if val == 4:
            severe_issues.append(
                {
                    "item": _item_display_name(key),
                    "level": _item_label(key, val),
                    "details": list(detail.get(key, ())),
                }
            )
        elif val == 3:
            frequent_issues.append(
                {
                    "item": _item_display_name(key),
                    "level": _item_label(key, val),
                    "details": list(detail.get(key, ())),
                }
            )
        elif val in (1, 2):
            mild_or_absent.append(f"{_item_display_name(key)}（{_item_label(key, val)}）")

    social_and_strengths = []
    for key in ("talk", "refuse", "absorb", "repeat", "logic"):
        val = scores.get(key)
        if val is None:
            continue
        social_and_strengths.append(
            {
                "item": _item_display_name(key),
                "question": ITEMS[key]["text"],
                "level": _item_label(key, val),
                "details": list(detail.get(key, ())),
            }
        )

    minutes = answers.get("minutes")
    study_hours = f"{minutes // 60} 小时" if isinstance(minutes, int) and minutes > 0 else "未填"

    # Direct citations are built here. Separate absent difficulties and unknown
    # answers from the evidence the model may cite. No medical or free-text records.
    raw_grade = (answers.get("grade") or "").strip()
    grade = raw_grade if raw_grade in GRADE_STAGE else "未填"
    student_stage = GRADE_STAGE.get(grade)
    stage_label = STAGE_LABELS.get(student_stage, "未填")
    levels = [f"年级为{grade}（{stage_label}）"] if grade != "未填" else []
    for subject, label in (("math", "数学"), ("chinese", "语文")):
        if _safe_band(answers, subject) >= 0:
            levels.append(
                label
                + "成绩"
                + _score_display(answers, subject)
                + _score_fact_suffix(answers, subject, student_stage)
            )
    if answers.get("schoolType") in ("公办", "民办", "国际"):
        levels.append("学校类型为" + answers["schoolType"])
    if answers.get("minutes") and study_hours != "未填":
        levels.append("工作日课后学习时长" + study_hours)
    if student_stage != "stage:preschool" and "math" in answers and quiz_level(answers):
        levels.append("课堂小测" + answers["quiz"])
    levels.extend("期望" + goal for goal in answers.get("goals", ()))
    ordered_types = order_types_for_display(result, record)
    levels.extend(
        f"第{i}方向为{ROLES[v][0] if v in ROLES else v}"
        for i, v in enumerate(ordered_types, 1)
        if v in TYPE_SCRIPTS
    )
    for key in sorted(CURRENT):
        if scores.get(key) in (3, 4) or (key == "talk" and scores.get(key) in (1, 2)):
            levels.append(_format_signal(key, scores, detail))
    return {
        "可引用事实": {f"F{i}": text for i, text in enumerate(levels, 1)},
        "基本信息": {
            "年级": grade,
            "当前学段": stage_label,
            "学校类型": answers.get("schoolType") or "未填",
            "学校层次": answers.get("schoolLevel") or "未填",
            "工作日课后学习时长": study_hours,
            "利手": answers.get("hand") or "未填",
            "数学成绩": _score_display(answers, "math"),
            "数学学习水平": _academic_level(answers, "math", student_stage),
            "语文成绩": _score_display(answers, "chinese"),
            "语文学习水平": _academic_level(answers, "chinese", student_stage),
            "家庭期望": list(answers.get("goals", ())),
        },
        "分型结果": {
            "匹配分型（主到次）": [
                ROLES[v][0] if v in ROLES else v for v in ordered_types
            ],
            "项目反差": dict(result.get("patterns") or {}),
        },
        "家长勾选的最严重问题（4档）": severe_issues,
        "家长勾选的明确问题（3档）": frequent_issues,
        "同伴互动与兴趣优势表现": social_and_strengths,
        "明确没有或偶尔的项目（请勿强行匹配这些困难）": mild_or_absent,
    }


_CONF_MAP: dict[str, str] = {
    "high": "high",
    "medium": "medium",
    "low": "low",
    "高": "high",
    "中": "medium",
    "低": "low",
    "高·高": "high",
    "高·中": "medium",
    "高·低": "low",
}
_FACT_ID_RE = re.compile(r"^\s*(F\d+)\b", re.IGNORECASE)
_INT_STR_RE = re.compile(r"^\s*(\d+)\s*$")


def _parse_level(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    return _CONF_MAP.get(value.strip().lower())


def _normalize_live_response(
    raw: Any,
    chunk: list[dict[str, Any]] | None = None,
    facts: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Sanitize live LLM schema quirks without ever fabricating content or citations.

    - Unselected (`medium`/`low`) rows are never rendered, so any extraneous keys
      (`reason`, `evidenceIds`, `keepParagraphs`, `highGrade`, etc.) are stripped
      cleanly down to `{"entryId", "confidence"}`.
    - Selected (`high`) rows keep only the 5 canonical fields, normalize case,
      string indices, duplicates, and fact IDs against local `facts` (capped at 3),
      and safely downgrade to `low` if no valid paragraph index or verified fact
      remains.
    - Unknown or duplicate `entryId`s are dropped when `chunk` is supplied.
    """
    if isinstance(raw, list):
        rows: Any = raw
    elif isinstance(raw, dict):
        rows = raw.get("evaluations")
        if not isinstance(rows, list):
            for alt in ("items", "results", "data"):
                if isinstance(raw.get(alt), list):
                    rows = raw[alt]
                    break
        if not isinstance(rows, list):
            return {"evaluations": []}
    else:
        return {"evaluations": []}

    entry_map = {e["id"]: e for e in chunk} if chunk is not None else None
    fact_text_to_id = (
        {v.strip(): k for k, v in facts.items() if isinstance(v, str) and v.strip()}
        if facts is not None
        else {}
    )
    seen_ids: set[str] = set()
    cleaned: list[dict[str, Any]] = []

    for row in rows:
        if not isinstance(row, dict):
            continue
        raw_eid = row.get("entryId")
        if not isinstance(raw_eid, str):
            continue
        eid = raw_eid.strip()
        if entry_map is not None and eid not in entry_map:
            continue
        if eid in seen_ids:
            continue

        conf = _parse_level(row.get("confidence"))
        if conf is None:
            continue
        seen_ids.add(eid)

        if conf in ("medium", "low"):
            cleaned.append({"entryId": eid, "confidence": conf})
            continue

        hg = _parse_level(row.get("highGrade")) or "medium"

        raw_keep = row.get("keepParagraphs")
        if type(raw_keep) is int:
            raw_keep = [raw_keep]
        elif isinstance(raw_keep, str) and _INT_STR_RE.match(raw_keep):
            raw_keep = [int(raw_keep.strip())]
        elif not isinstance(raw_keep, list):
            raw_keep = []

        valid_para_count = len(entry_map[eid]["paragraphs"]) if entry_map is not None else None
        keep: list[int] = []
        for k in raw_keep:
            idx: int | None = None
            if type(k) is int:
                idx = k
            elif isinstance(k, str):
                m = _INT_STR_RE.match(k)
                if m:
                    idx = int(m.group(1))
            if idx is None or idx < 0:
                continue
            if valid_para_count is not None and idx >= valid_para_count:
                continue
            if idx not in keep:
                keep.append(idx)

        def _extract_refs(source: Any) -> list[str]:
            if isinstance(source, str):
                seq = [source]
            elif isinstance(source, list):
                seq = source
            else:
                return []
            found: list[str] = []
            for r in seq:
                if not isinstance(r, str):
                    continue
                s = r.strip()
                fid: str | None = None
                if facts is None:
                    fid = s or None
                elif s in facts:
                    fid = s
                else:
                    m = _FACT_ID_RE.match(s)
                    if m:
                        cand = m.group(1).upper()
                        if cand in facts:
                            fid = cand
                    if fid is None and s in fact_text_to_id:
                        fid = fact_text_to_id[s]
                if fid and fid not in found:
                    found.append(fid)
                if len(found) == 3:
                    break
            return found

        refs = _extract_refs(row.get("evidenceIds"))
        if not refs and facts is not None:
            refs = _extract_refs(row.get("evidence"))

        if not keep or not refs:
            logger.info(
                "本生话术单条安全降级 entry=%s keep=%d refs=%d",
                eid, len(keep), len(refs),
            )
            cleaned.append({"entryId": eid, "confidence": "low"})
            continue

        cleaned.append(
            {
                "entryId": eid,
                "confidence": "high",
                "highGrade": hg,
                "keepParagraphs": keep,
                "evidenceIds": refs,
            }
        )

    return {"evaluations": cleaned}


def _default_call_deepseek(
    system_prompt: str,
    user_payload: dict[str, Any],
    *,
    temperature: float = 0,
    retry_hint: str = "",
) -> dict[str, Any]:
    key = credential("DEEPSEEK_API_KEY_FILE", "deepseek-api-key")
    if not key:
        raise RuntimeError("未配置模型密钥")
    user_content = json.dumps(user_payload, ensure_ascii=False, separators=(",", ":"))
    if retry_hint:
        user_content = user_content + "\n\n【格式纠偏】" + retry_hint
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]
    url = (
        os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
        + "/chat/completions"
    )
    body = {
        "model": MODEL,
        "messages": messages,
        "response_format": {"type": "json_object"},
        "max_tokens": 2600,
        "temperature": temperature,
        "thinking": {"type": "disabled"},
        "stream": False,
    }
    if httpx.post is not _ORIGINAL_HTTPX_POST:
        response = httpx.post(
            url,
            headers={"Authorization": "Bearer " + key},
            json=body,
            timeout=60,
            trust_env=False,
        )
    else:
        response = _http_client().post(
            url,
            headers={"Authorization": "Bearer " + key},
            json=body,
            timeout=60,
        )
    response.raise_for_status()
    obj = response.json()
    if obj["choices"][0].get("finish_reason") not in (None, "stop"):
        raise ValueError("话术返回不完整")
    content = obj["choices"][0]["message"]["content"]
    return json.loads(content, object_pairs_hook=unique_fields)


_REAL_DEFAULT_CALL_DEEPSEEK = _default_call_deepseek


def _balanced_chunks(items: list[Any], max_size: int = 10) -> list[list[Any]]:
    if len(items) <= max_size:
        return [items]
    n = (len(items) + max_size - 1) // max_size
    base, extra = divmod(len(items), n)
    out = []
    pos = 0
    for i in range(n):
        step = base + (1 if i < extra else 0)
        out.append(items[pos : pos + step])
        pos += step
    return out


def _pack_batches(
    ordered_tags: list[str],
    buckets: dict[str, list[dict[str, Any]]],
    part1_paras: set[str],
    *,
    target_size: int = 10,
    max_size: int = 12,
) -> list[tuple[str, list[dict[str, Any]]]]:
    """Cohesively pack matched tag buckets (target 10, max 12) to reduce API calls and warm KV cache."""
    batches: list[tuple[str, list[dict[str, Any]]]] = []
    cur_tags: list[str] = []
    cur_entries: list[dict[str, Any]] = []

    def flush() -> None:
        nonlocal cur_tags, cur_entries
        if cur_entries:
            label = cur_tags[0] if len(cur_tags) == 1 else f"{cur_tags[0]}+{len(cur_tags) - 1}"
            batches.append((label, cur_entries))
            cur_tags = []
            cur_entries = []

    for tid in ordered_tags:
        entries = [
            e
            for e in buckets.get(tid, [])
            if any(p["id"] not in part1_paras for p in e["paragraphs"])
        ]
        if not entries:
            continue
        if len(entries) > max_size:
            flush()
            for chunk in _balanced_chunks(entries, target_size):
                batches.append((tid, chunk))
            continue
        if cur_entries and len(cur_entries) + len(entries) > max_size:
            flush()
        cur_tags.append(tid)
        cur_entries.extend(entries)
        if len(cur_entries) >= target_size:
            flush()
    flush()
    return batches


def evaluate_student_script(
    record: dict[str, Any],
    *,
    call_model: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    max_workers: int = 8,
) -> dict[str, Any]:
    """Run lossless DeepSeek evaluation with KV-prefix-friendly batching and 100% verbatim mounting."""
    plan = match_tags(record) if permits_script(record) else None
    if plan is None:
        return {
            "supported": False,
            "version": SCRIPT_VERSION,
            "generatedAt": int(time.time()),
            "items": [],
        }

    answers = plan["answers"]
    types = plan["types"]
    matched = plan["matched"]
    ordered_tags = plan["orderedTags"]
    buckets = plan["buckets"]
    profile = build_student_profile(record, answers)
    facts = profile.pop("可引用事实")

    # Paragraphs already rendered in Part 1 right above on the same page
    part1_paras: set[str] = {
        pid
        for kind in types
        if kind in TYPE_SCRIPTS
        for sec_key, _ in SECTION_META
        for pid in TYPE_SCRIPTS[kind].get(sec_key, ())
    }

    batches = _pack_batches(ordered_tags, buckets, part1_paras)

    if not batches:
        return {
            "supported": True,
            "version": SCRIPT_VERSION,
            "generatedAt": int(time.time()),
            "model": MODEL,
            "matchedTags": [
                {
                    "id": tid,
                    "label": TAG_BY_ID[tid]["label"],
                    "category": TAG_BY_ID[tid]["category"],
                    "highlighted": matched[tid]["highlighted"],
                    "signals": matched[tid]["signals"][:4],
                }
                for tid in ordered_tags
            ],
            "evaluatedCount": 0,
            "items": [],
        }

    # Fast-fail before spawning worker threads if the live API key is missing/empty.
    if call_model is None and _default_call_deepseek is _REAL_DEFAULT_CALL_DEEPSEEK:
        try:
            if not credential("DEEPSEEK_API_KEY_FILE", "deepseek-api-key"):
                raise RuntimeError("未配置模型密钥")
        except Exception as exc:
            raise RuntimeError("本生话术生成服务暂时不可用，请稍后重试。") from exc

    def _build_payload(batch_label: str, chunk: list[dict[str, Any]]) -> dict[str, Any]:
        # Static student prefix comes first so every batch shares the exact leading
        # JSON prefix for DeepSeek KV Prefix Caching, while keeping the neutral
        # 4-key envelope expected by release-runner tools without confirmation-bias flags.
        batch_tag_ids = list(dict.fromkeys(e["primaryTagId"] for e in chunk))
        return {
            "本生资料": profile,
            "可引用事实": facts,
            "当前评审标签": {
                "id": batch_label,
                "labels": [
                    TAG_BY_ID[t]["label"] if t in TAG_BY_ID else t for t in batch_tag_ids
                ],
            },
            "候选话术": [
                {
                    "entryId": e["id"],
                    "kind": e["kind"],
                    "primaryTag": TAG_BY_ID[e["primaryTagId"]]["label"]
                    if e["primaryTagId"] in TAG_BY_ID
                    else e["primaryTagId"],
                    "tags": [TAG_BY_ID[t]["label"] for t in e["tagIds"] if t in TAG_BY_ID],
                    "title": e["title"],
                    "paragraphs": [
                        {"index": p["index"], "text": p["text"]} for p in e["paragraphs"]
                    ],
                }
                for e in chunk
            ],
        }

    def eval_chunk(
        batch_label: str, chunk: list[dict[str, Any]], depth: int = 0
    ) -> tuple[list[dict[str, Any]], int]:
        payload = _build_payload(batch_label, chunk)
        last_err: Exception | None = None
        attempts = 3 if call_model is None else 2
        retry_hint = ""
        for attempt in range(attempts):
            try:
                if call_model is not None:
                    res = call_model(EVAL_SYSTEM_PROMPT, payload)
                    return validate_batch(res, chunk, facts), 0
                temp = 0 if attempt == 0 else (0.2 if attempt == 1 else 0.4)
                raw = _default_call_deepseek(
                    EVAL_SYSTEM_PROMPT, payload, temperature=temp, retry_hint=retry_hint
                )
                res = _normalize_live_response(raw, chunk, facts)
                rows = res["evaluations"]
                present_ids = {r["entryId"] for r in rows}
                if 0 < len(present_ids) < len(chunk):
                    present_chunk = [e for e in chunk if e["id"] in present_ids]
                    missing_chunk = [e for e in chunk if e["id"] not in present_ids]
                    present_ok = validate_batch(res, present_chunk, facts)
                    logger.info(
                        "本生话术补查漏项 batch=%s got=%d missing=%d",
                        batch_label, len(present_ok), len(missing_chunk),
                    )
                    missing_ok, missing_skip = eval_chunk(batch_label, missing_chunk, depth + 1)
                    by_id = {r["entryId"]: r for r in present_ok + missing_ok}
                    ordered_ok = [by_id[e["id"]] for e in chunk if e["id"] in by_id]
                    return ordered_ok, missing_skip
                return validate_batch(res, chunk, facts), 0
            except ValueError as exc:
                last_err = exc
                logger.warning(
                    "本生话术批次校验未通过 batch=%s size=%d attempt=%d err=%s",
                    batch_label, len(chunk), attempt + 1, exc,
                )
                retry_hint = (
                    f"上次返回格式未通过校验（{exc}）。请严格输出 JSON 对象 {{\"evaluations\":[...]}}："
                    "每个候选 entryId 必须原样出现且仅出现一次；medium/low 只需 entryId 和 confidence；"
                    "high 需包含 entryId、confidence、highGrade、keepParagraphs（非空且不重复的有效段号，从 0 开始）、"
                    "evidenceIds（1至3个不同的可引用事实编号）。"
                )
                # Retry whole batch once with explicit retry_hint before splitting.
                if call_model is None and attempt >= 1 and len(chunk) > 1 and depth < 3:
                    mid = len(chunk) // 2
                    left_ok, left_skip = eval_chunk(batch_label, chunk[:mid], depth + 1)
                    right_ok, right_skip = eval_chunk(batch_label, chunk[mid:], depth + 1)
                    return left_ok + right_ok, left_skip + right_skip
                if call_model is None and attempt + 1 == attempts:
                    logger.warning(
                        "本生话术格式持续异常，记为跳过且不入缓存 batch=%s size=%d err=%s",
                        batch_label, len(chunk), exc,
                    )
                    return [], len(chunk)
                if call_model is None and attempt + 1 < attempts:
                    time.sleep(0.4)
            except httpx.HTTPStatusError as exc:
                last_err = exc
                status = exc.response.status_code
                logger.warning(
                    "本生话术批次HTTP失败 batch=%s size=%d status=%d attempt=%d",
                    batch_label, len(chunk), status, attempt + 1,
                )
                if 400 <= status < 500 and status != 429:
                    raise RuntimeError(f"批次 {batch_label} 鉴权或请求失败: HTTP {status}") from exc
                if call_model is None and attempt + 1 < attempts:
                    time.sleep(0.6 * (attempt + 1))
            except Exception as exc:
                last_err = exc
                logger.warning(
                    "本生话术批次请求失败 batch=%s size=%d attempt=%d err=%s: %s",
                    batch_label, len(chunk), attempt + 1, type(exc).__name__, exc,
                )
                if call_model is None and attempt + 1 < attempts:
                    time.sleep(0.6 * (attempt + 1))
        raise RuntimeError(f"批次 {batch_label} 评估失败: {last_err}")

    raw_results: dict[str, list[dict[str, Any]]] = {}
    failed_batches = 0
    failed_batch_entries = 0
    skipped_entries = 0
    evaluated_count = 0
    total_entries = sum(len(chunk) for _, chunk in batches)

    def _record_ok(evals: list[dict[str, Any]], skipped: int) -> None:
        nonlocal evaluated_count, skipped_entries
        skipped_entries += skipped
        for ev in evals:
            primary_tid = ENTRY_BY_ID[ev["entryId"]]["primaryTagId"]
            raw_results.setdefault(primary_tid, []).append(ev)
        evaluated_count += len(evals)

    # Warm DeepSeek KV Prefix Cache on batch 0 before fanning out remaining batches.
    pending_batches = batches
    if call_model is None and len(batches) > 2:
        first_label, first_chunk = batches[0]
        try:
            evals0, skip0 = eval_chunk(first_label, first_chunk)
            _record_ok(evals0, skip0)
        except Exception as exc:
            logger.warning("本生话术预热批次失败 batch=%s err=%s", first_label, exc)
            if "鉴权或请求失败" in str(exc):
                raise RuntimeError("本生话术生成服务暂时不可用，请稍后重试。") from exc
            failed_batches += 1
            failed_batch_entries += len(first_chunk)
        pending_batches = batches[1:]

    if pending_batches:
        worker_count = max(1, min(max_workers, len(pending_batches)))
        with ThreadPoolExecutor(max_workers=worker_count) as pool:
            future_map = {
                pool.submit(eval_chunk, label, chunk): (label, chunk)
                for label, chunk in pending_batches
            }
            for fut in as_completed(future_map):
                label, chunk = future_map[fut]
                try:
                    evals, skipped = fut.result()
                    _record_ok(evals, skipped)
                except Exception as exc:
                    logger.warning("本生话术批次最终失败 batch=%s err=%s", label, exc)
                    failed_batches += 1
                    failed_batch_entries += len(chunk)

    # Fail closed on injected-model errors, total failure, or >20% missing/skipped entries.
    # Never cache partial or empty-fallback results in vault.sqlite.
    succeeded_batches = len(batches) - failed_batches
    failed_entries = skipped_entries + failed_batch_entries
    if failed_batches > 0 or skipped_entries > 0:
        max_tolerable = max(1, total_entries * 20 // 100)
        if (
            call_model is not None
            or succeeded_batches == 0
            or evaluated_count == 0
            or failed_entries > max_tolerable
            or failed_batches > len(batches) // 2
        ):
            raise RuntimeError("本生话术生成服务暂时不可用，请稍后重试。")
        logger.warning(
            "本生话术部分条目跳过，已保留其余解读且不写入缓存 failed_batches=%d skipped=%d total=%d",
            failed_batches, skipped_entries, total_entries,
        )

    # Collect high-confidence candidates strictly
    tag_rank = {tid: idx for idx, tid in enumerate(ordered_tags)}
    entry_rank = {e["id"]: idx for idx, e in enumerate(ENTRIES)}
    candidates: list[dict[str, Any]] = []

    for tid in ordered_tags:
        tag = TAG_BY_ID[tid]
        for ev in raw_results.get(tid, ()):
            if ev["confidence"] != "high":
                continue
            eid = ev["entryId"]
            hg = ev["highGrade"]
            entry = ENTRY_BY_ID[eid]
            valid_indices = ev["keepParagraphs"]
            ev_list = ev["evidence"]
            short_title = entry["title"]
            reason = ""
            candidates.append(
                {
                    "entryId": eid,
                    "tagId": tid,
                    "tagLabel": tag["label"],
                    "tagCategory": tag["category"],
                    "highlighted": matched[tid]["highlighted"],
                    "highGrade": hg,
                    "gradeLabel": HIGH_GRADE_LABEL[hg],
                    "shortTitle": short_title,
                    "entryTitle": entry["title"],
                    "kind": entry["kind"],
                    "evidence": ev_list,
                    "evidenceIds": ev["evidenceIds"],
                    "reason": reason,
                    "keepIndices": valid_indices,
                    "sortKey": (
                        HIGH_GRADE_RANK[hg],
                        0 if matched[tid]["highlighted"] else 1,
                        CATEGORY_PRIORITY.get(tag["category"], 9),
                        tag_rank.get(tid, 999),
                        entry_rank.get(eid, 9999),
                    ),
                }
            )

    candidates.sort(key=lambda c: c["sortKey"])

    # Global deduplication across entries and canonical paragraphs (excluding
    # paragraphs already displayed right above in Part 1), with NO global cap.
    claimed_entries: set[str] = set()
    claimed_paras: set[str] = set(part1_paras)
    final_items: list[dict[str, Any]] = []

    for cand in candidates:
        eid = cand["entryId"]
        if eid in claimed_entries:
            continue
        entry = ENTRY_BY_ID[eid]
        mounted_paras = []
        for idx in cand["keepIndices"]:
            p = entry["paragraphs"][idx]
            pid = p["id"]
            if pid in claimed_paras:
                continue
            mounted_paras.append(_para_payload(pid))
        if not mounted_paras:
            continue
        claimed_entries.add(eid)
        for mp in mounted_paras:
            claimed_paras.add(mp["id"])
        final_items.append(
            {
                "entryId": eid,
                "tagId": cand["tagId"],
                "tagLabel": cand["tagLabel"],
                "tagCategory": cand["tagCategory"],
                "shortTitle": cand["shortTitle"],
                "entryTitle": cand["entryTitle"],
                "kind": cand["kind"],
                "confidence": "high",
                "highGrade": cand["highGrade"],
                "gradeLabel": cand["gradeLabel"],
                "evidence": cand["evidence"],
                "evidenceIds": cand["evidenceIds"],
                "reason": cand["reason"],
                "paragraphs": mounted_paras,
            }
        )

    out: dict[str, Any] = {
        "supported": True,
        "version": SCRIPT_VERSION,
        "generatedAt": int(time.time()),
        "model": MODEL,
        "matchedTags": [
            {
                "id": tid,
                "label": TAG_BY_ID[tid]["label"],
                "category": TAG_BY_ID[tid]["category"],
                "highlighted": matched[tid]["highlighted"],
                "signals": matched[tid]["signals"][:4],
            }
            for tid in ordered_tags
        ],
        "evaluatedCount": evaluated_count,
        "items": final_items,
    }
    if failed_batches > 0 or skipped_entries > 0:
        out["partial"] = True
    return out
