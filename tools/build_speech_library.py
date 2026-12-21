#!/usr/bin/env python3
"""Self-contained validator for tri-learning-profile speech_library artifacts.

All speech library data lives inside speech_library/ within this repository,
with zero external file references. Run with `--check` to verify integrity,
canonical paragraph indexing, zero single-case/SKU/red-line leaks, and static
boundary hygiene.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB_DIR = ROOT / "speech_library"
STATIC_DIR = ROOT / "static"

EXPECTED_TYPES = ("ADHD", "谱系", "2E", "边缘智力", "读写障碍", "天赋")
EXPECTED_SECTIONS = ("traits", "schoolMismatch", "approach")
EXPECTED_CATEGORIES = ("type", "stage", "trait", "goal", "advice")

# Forbidden terms that must never appear in teacher-facing speech library text
# (internal SKU/course names, speaker/brand/ops jargon, single-case anchors,
# and clinical/medication red lines).
FORBIDDEN_PATTERNS: tuple[tuple[str, str], ...] = (
    # Course / SKU / tier names
    ("sku", r"逻辑格|概念升华|计算闯关|孙爸飞轮|小众数学|门萨课|门萨班|尺规绘图|小奥专题|计算专项|直播主计划|录播主计划|数学主课|铁三角"),
    # Speaker / brand / internal ops terms
    ("internal", r"卢叔|韩老师|大V|二访|一访|教研提示|话术库|中控台|StuHub|LUX\d{3,}|Q\d{2,3}"),
    # Single-case / named child / specific family anchors
    ("single_case", r"这位孩子|这孩子叫|有个孩子叫|有个叫|我们之前带过|上次那个学生|班里倒数第|考了[0-9]{1,2}\.[0-9]分|住在北京|住在上海|在深圳|在杭州|(?<!国内)外公|姥爷|姑姑|舅舅"),
    # Clinical / diagnostic / medication red lines
    ("redline", r"阿斯伯格|自闭症|孤独症|吃药|停药|加药|减药|专注达|择思达|托莫西汀|哌甲酯|确诊[为是]|焦虑症|抑郁症|双相情感|抽动症|对立违抗障碍|情绪障碍|精神科"),
    # Unexplained numbered frameworks / internal lists the reader cannot infer
    ("unexplained_framework", r"11\s*项执行功能|五大能力"),
    # Off-scope / emotionally hurtful / non-learning psychotherapy or social-harm topics
    ("off_scope_harm", r"小动物死了|没有感情|这些事他并不关心|自我攻击|自伤|带伤回家|霸凌|精神分析|感统失调|过敏性鼻炎|买菜、算账|情感偏钝|个人卫生|母女之间的冲突"),
    # Unintended markdown / code artifacts or external paths
    ("format", r"/Users/|file://|https?://|```|\*\*"),
)


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def validate_library() -> tuple[list[str], dict]:
    errors: list[str] = []

    tags_path = LIB_DIR / "tags.json"
    entries_path = LIB_DIR / "entries.json"
    types_path = LIB_DIR / "type_scripts.json"
    for p in (tags_path, entries_path, types_path):
        if not p.is_file():
            return [f"Missing required library file: {p.relative_to(ROOT)}"], {}

    tags_doc = json.loads(tags_path.read_text(encoding="utf-8"))
    entries_doc = json.loads(entries_path.read_text(encoding="utf-8"))
    types_doc = json.loads(types_path.read_text(encoding="utf-8"))

    version = tags_doc.get("version")
    if not isinstance(version, str) or not version.strip():
        errors.append("tags.json missing non-empty version")
    for name, doc in (("entries.json", entries_doc), ("type_scripts.json", types_doc)):
        if doc.get("version") != version:
            errors.append(f"{name} version {doc.get('version')!r} != tags.json version {version!r}")

    # 1. Validate tags
    tags = tags_doc.get("tags")
    if not isinstance(tags, list) or not tags:
        errors.append("tags.json must contain a non-empty tags list")
        tags = []
    tag_ids: set[str] = set()
    for idx, t in enumerate(tags):
        tid = t.get("id")
        cat = t.get("category")
        label = t.get("label")
        desc = t.get("desc")
        if not isinstance(tid, str) or not tid.strip():
            errors.append(f"tags[{idx}] missing valid id")
            continue
        if tid in tag_ids:
            errors.append(f"Duplicate tag id: {tid}")
        tag_ids.add(tid)
        if cat not in EXPECTED_CATEGORIES:
            errors.append(f"Tag {tid} has invalid category {cat!r}")
        if not isinstance(label, str) or not label.strip():
            errors.append(f"Tag {tid} missing label")
        if not isinstance(desc, str) or not desc.strip():
            errors.append(f"Tag {tid} missing desc")

    for tname in EXPECTED_TYPES:
        if f"type:{tname}" not in tag_ids:
            errors.append(f"Missing profile type tag type:{tname}")

    # 2. Validate entries and canonical paragraph index
    entries = entries_doc.get("entries")
    if not isinstance(entries, list) or not entries:
        errors.append("entries.json must contain a non-empty entries list")
        entries = []

    entry_ids: set[str] = set()
    canonical_text_by_id: dict[str, str] = {}
    canonical_id_by_hash: dict[str, str] = {}
    leak_count = 0

    for idx, e in enumerate(entries):
        eid = e.get("id")
        if not isinstance(eid, str) or not re.fullmatch(r"[A-Z][0-9]{3}", eid):
            errors.append(f"entries[{idx}] invalid id: {eid!r}")
            continue
        if eid in entry_ids:
            errors.append(f"Duplicate entry id: {eid}")
        entry_ids.add(eid)

        if e.get("kind") not in ("standalone", "cross"):
            errors.append(f"Entry {eid} invalid kind: {e.get('kind')!r}")
        primary = e.get("primaryTagId")
        etags = e.get("tagIds")
        if primary not in tag_ids:
            errors.append(f"Entry {eid} primaryTagId {primary!r} not in tags.json")
        if not isinstance(etags, list) or not etags or primary not in etags:
            errors.append(f"Entry {eid} tagIds must be non-empty list containing primaryTagId")
        elif len(etags) != len(set(etags)):
            errors.append(f"Entry {eid} has duplicate tagIds")
        else:
            for tid in etags:
                if tid not in tag_ids:
                    errors.append(f"Entry {eid} references unknown tag {tid!r}")

        ptypes = e.get("profileTypes")
        if not isinstance(ptypes, list) or not all(p in EXPECTED_TYPES for p in ptypes):
            errors.append(f"Entry {eid} has invalid profileTypes: {ptypes!r}")

        title = e.get("title")
        text = e.get("text")
        paras = e.get("paragraphs")
        if not isinstance(title, str) or not title.strip():
            errors.append(f"Entry {eid} missing title")
        if not isinstance(text, str) or not text.strip():
            errors.append(f"Entry {eid} missing text")
        if not isinstance(paras, list) or not paras:
            errors.append(f"Entry {eid} missing paragraphs")
            continue

        joined = "\n\n".join(p.get("text", "") for p in paras)
        if joined != text:
            errors.append(f"Entry {eid} paragraphs do not join identically to entry.text")

        for pidx, p in enumerate(paras):
            pid = p.get("id")
            ptxt = p.get("text")
            if p.get("index") != pidx:
                errors.append(f"Entry {eid} paragraph {pidx} has mismatched index {p.get('index')!r}")
            if not isinstance(pid, str) or not re.fullmatch(r"[A-Z][0-9]{3}:[0-9]+", pid):
                errors.append(f"Entry {eid} paragraph {pidx} has invalid canonical id {pid!r}")
                continue
            if not isinstance(ptxt, str) or len(ptxt.strip()) < 15:
                errors.append(f"Entry {eid} paragraph {pid} text is empty or too short")
                continue

            norm = normalize_text(ptxt)
            h = hashlib.sha256(norm.encode("utf-8")).hexdigest()
            if pid in canonical_text_by_id:
                if canonical_text_by_id[pid] != norm:
                    errors.append(f"Canonical paraId {pid} maps to two different texts")
            else:
                canonical_text_by_id[pid] = norm
            if h in canonical_id_by_hash:
                if canonical_id_by_hash[h] != pid:
                    errors.append(
                        f"Identical paragraph text has split canonical IDs: {canonical_id_by_hash[h]} vs {pid}"
                    )
            else:
                canonical_id_by_hash[h] = pid

            for label, pat in FORBIDDEN_PATTERNS:
                m = re.search(pat, ptxt)
                if m:
                    leak_count += 1
                    errors.append(f"Forbidden [{label}] in {eid}/{pid}: matched {m.group(0)!r}")

        for label, pat in FORBIDDEN_PATTERNS:
            m = re.search(pat, title or "")
            if m:
                leak_count += 1
                errors.append(f"Forbidden [{label}] in title of {eid}: matched {m.group(0)!r}")

    # 3. Validate Part 1 type_scripts.json
    tmap = types_doc.get("types")
    if not isinstance(tmap, dict) or set(tmap) != set(EXPECTED_TYPES):
        errors.append(f"type_scripts.json must contain exactly {EXPECTED_TYPES}")
        tmap = {}
    type_para_counts: dict[str, dict[str, int]] = {}
    for tname in EXPECTED_TYPES:
        sec_map = tmap.get(tname, {})
        if not isinstance(sec_map, dict) or set(sec_map) != set(EXPECTED_SECTIONS):
            errors.append(f"type_scripts.json[{tname}] must contain exactly {EXPECTED_SECTIONS}")
            continue
        type_para_counts[tname] = {}
        seen_in_type: set[str] = set()
        for sec in EXPECTED_SECTIONS:
            pids = sec_map.get(sec)
            if not isinstance(pids, list) or not (1 <= len(pids) <= 2):
                errors.append(f"type_scripts.json[{tname}][{sec}] must have 1 to 2 canonical paraIds")
                continue
            type_para_counts[tname][sec] = len(pids)
            for pid in pids:
                if pid not in canonical_text_by_id:
                    errors.append(f"type_scripts.json[{tname}][{sec}] references unknown paraId {pid!r}")
                elif len(canonical_text_by_id[pid]) > 150:
                    errors.append(
                        f"type_scripts.json[{tname}][{sec}] paraId {pid!r} exceeds 150 chars ({len(canonical_text_by_id[pid])})"
                    )
                if pid in seen_in_type:
                    errors.append(f"type_scripts.json[{tname}] repeats paraId {pid!r}")
                seen_in_type.add(pid)

    # 4. Ensure static/ never exposes speech library artifacts
    if STATIC_DIR.is_dir():
        for leaked in STATIC_DIR.rglob("*"):
            if leaked.is_file() and any(
                k in leaked.name.lower() for k in ("speech", "qna", "library", "type_script")
            ):
                errors.append(f"Speech artifact leaked into public static/: {leaked.relative_to(ROOT)}")

    summary = {
        "version": version,
        "tags": len(tag_ids),
        "entries": len(entry_ids),
        "canonicalParagraphs": len(canonical_text_by_id),
        "leaks": leak_count,
        "typeScripts": type_para_counts,
    }
    return errors, summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate self-contained speech library artifacts.")
    parser.add_argument("--check", action="store_true", help="Run all integrity and leak checks.")
    args = parser.parse_args()
    errors, summary = validate_library()
    if errors:
        print(f"FAILED ({len(errors)} issues):", file=sys.stderr)
        for err in errors[:50]:
            print(f"  - {err}", file=sys.stderr)
        if len(errors) > 50:
            print(f"  ... and {len(errors) - 50} more", file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, **summary}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
