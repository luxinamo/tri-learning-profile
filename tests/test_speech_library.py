"""Tests for the self-contained speech library, Part 1/Part 2 generator, and voting APIs."""

import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import speech_gen
from rules import CURRENT, FORM, TASKS, TYPES
from tools.build_speech_library import validate_library


def sample_four_v2(**overrides):
    scores = {k: 1 for k in CURRENT}
    detail = {}
    scores.update(
        {
            "focus": 4,
            "start": 4,
            "write": 4,
            "calc": 3,
            "mood": 3,
            "logic": 3,
        }
    )
    detail.update(
        {
            "focus": ["学习任务", "生活任务"],
            "start": ["学习任务"],
            "write": ["写字极慢", "字迹难辨", "影响做题"],
            "calc": ["前面算得好，后面正确率大幅下降"],
            "mood": ["学习时焦虑"],
            "logic": ["找图形规律"],
        }
    )
    ans = {
        "scale": "four-v2",
        "dob": "2018-05-10",
        "sex": "男",
        "grade": "三年级",
        "hand": "右利手",
        "schoolType": "公办",
        "schoolLevel": "普通学校",
        "minutes": 120,
        "math": "70～89 分",
        "chinese": "70～89 分",
        "quiz": "大部分时候能做完",
        "goals": ["建立学好数学的信心", "提高计算能力"],
        "diagnoses": ["ADHD"],
        "attention": "明确诊断",
        "med": "隐私药物名称测试",
        "accept": True,
        "scores": scores,
        "detail": detail,
    }
    ans.update(overrides)
    return ans


def test_speech_library_integrity_and_zero_leaks():
    errors, summary = validate_library()
    assert errors == []
    assert summary["leaks"] == 0
    assert summary["tags"] >= 50
    assert summary["entries"] >= 300
    assert summary["canonicalParagraphs"] >= 500
    assert set(summary["typeScripts"]) == set(TYPES)
    for t in TYPES:
        assert set(summary["typeScripts"][t]) == {"traits", "schoolMismatch", "approach"}


def test_part1_type_scripts_and_canonical_index():
    views = speech_gen.type_script_view(["ADHD", "读写障碍", "ADHD"])
    assert [v["type"] for v in views] == ["ADHD", "读写障碍"]
    for v in views:
        assert [s["key"] for s in v["sections"]] == ["traits", "schoolMismatch", "approach"]
        for s in v["sections"]:
            for p in s["paragraphs"]:
                assert p["id"] in speech_gen.PARA_INDEX
                assert p["text"] == speech_gen.PARA_INDEX[p["id"]]["text"]
                assert (p["up"], p["down"], p["mine"]) == (0, 0, 0)


def test_match_tags_and_pii_free_profile():
    answers = sample_four_v2()
    record = {
        "answers": answers,
        "result": {"types": ["读写障碍", "ADHD"], "patterns": {"执行与理解": 2}},
        "verifiedReports": [],
        "works": [],
    }
    plan = speech_gen.match_tags(record)
    assert plan is not None
    matched = plan["matched"]
    assert "type:ADHD" in matched and matched["type:ADHD"]["highlighted"]
    assert "type:读写障碍" in matched and matched["type:读写障碍"]["highlighted"]
    assert "stage:middle" in matched
    assert "trait:attention_start" in matched and matched["trait:attention_start"]["highlighted"]
    assert "trait:writing_burden" in matched and matched["trait:writing_burden"]["highlighted"]
    assert "goal:confidence" in matched and matched["goal:confidence"]["highlighted"]
    assert "goal:capability" in matched

    # Zero-truncation check: every triggered cross entry must appear in its primaryTagId bucket
    matched_ids = set(matched)
    bucket_eids = {e["id"] for lst in plan["buckets"].values() for e in lst}
    for e in speech_gen.ENTRIES:
        if e["kind"] == "standalone" and e["primaryTagId"] in matched_ids:
            assert e["id"] in bucket_eids
        elif e["kind"] == "cross" and set(e["tagIds"]) <= matched_ids:
            assert e["id"] in bucket_eids

    # PII check: DOB, medication text, phone, nickname must never enter DeepSeek packet
    profile = speech_gen.build_student_profile(record, answers)
    dumped = str(profile)
    assert "2018-05-10" not in dumped
    assert "隐私药物名称测试" not in dumped
    assert "199000" not in dumped
    assert len(profile["家长勾选的最严重问题（4档）"]) == 3


def test_legacy_scale_returns_unsupported():
    legacy_record = {
        "answers": {"scores": {item["id"]: 5 for item in FORM["items"][:1]}},
        "result": {"types": ["ADHD"]},
    }
    res = speech_gen.evaluate_student_script(legacy_record)
    assert res["supported"] is False
    assert res["items"] == []


def test_evaluate_student_script_verbatim_high_only_dedup_no_cap():
    answers = sample_four_v2()
    record = {
        "answers": answers,
        "result": {"types": ["ADHD"], "patterns": {}},
        "verifiedReports": [],
        "works": [],
    }
    part1_paras = {
        pid
        for sec in speech_gen.TYPE_SCRIPTS["ADHD"].values()
        for pid in sec
    }
    seen_payloads = []

    def fake_model(system_prompt, payload):
        seen_payloads.append(payload)
        assert "2018-05-10" not in str(payload)
        assert "隐私药物名称测试" not in str(payload)
        evals = []
        for idx, cand in enumerate(payload["候选话术"]):
            # Mark first two high (one with paragraph slicing, one full) and rest medium/low
            if idx < 2:
                indices = [x["index"] for x in cand["paragraphs"]]
                evals.append(dict(
                    entryId=cand["entryId"],
                    confidence="high",
                    highGrade="high" if idx == 0 else "medium",
                    keepParagraphs=indices[:1] if idx == 0 else indices,
                    evidenceIds=[next(iter(payload["可引用事实"]))],
                ))
            else:
                evals.append(dict(entryId=cand["entryId"], confidence="medium"))
        return {"evaluations": evals}

    script = speech_gen.evaluate_student_script(record, call_model=fake_model, max_workers=4)
    assert script["supported"] is True
    assert len(seen_payloads) > 0
    # Verify NO artificial cap (many matched tags produce > 10 high items cleanly)
    assert len(script["items"]) > 10

    seen_eids = set()
    seen_pids = set()
    grades = [speech_gen.HIGH_GRADE_RANK[it["highGrade"]] for it in script["items"]]
    assert grades == sorted(grades)
    for item in script["items"]:
        assert item["confidence"] == "high"
        assert item["entryId"] not in seen_eids
        seen_eids.add(item["entryId"])
        assert item["evidence"]
        assert item["paragraphs"]
        for p in item["paragraphs"]:
            # Never duplicates Part 1 paragraphs already shown right above on the page
            assert p["id"] not in part1_paras
            # Global canonical paragraph dedup
            assert p["id"] not in seen_pids
            seen_pids.add(p["id"])
            # 100% verbatim original paragraph
            assert p["text"] == speech_gen.PARA_INDEX[p["id"]]["text"]


def test_evaluate_student_script_fails_closed_on_model_error():
    answers = sample_four_v2()
    record = {
        "answers": answers,
        "result": {"types": ["ADHD"], "patterns": {}},
        "verifiedReports": [],
        "works": [],
    }

    def broken_model(system_prompt, payload):
        raise RuntimeError("upstream down")

    try:
        speech_gen.evaluate_student_script(record, call_model=broken_model, max_workers=2)
    except RuntimeError as exc:
        assert "话术" in str(exc)
    else:
        raise AssertionError("Expected RuntimeError when model fails")


def test_explicit_diagnoses_do_not_add_unretained_type_scripts():
    for labels, flags in [
        (["发育迟缓"], []), (["冲动多动"], []), (["对立违抗"], []),
        ([], ["明确 2E"]), ([], ["确诊边缘智力"]),
    ]:
        a = sample_four_v2(diagnoses=labels)
        record = dict(answers=a, result={"types": [], "patterns": {"差": -1}},
                      verifiedReports=[dict(flags=flags)])
        assert not any(t.startswith("type:") for t in speech_gen.match_tags(record)["matched"])
        profile = speech_gen.build_student_profile(record, a)
        assert profile["分型结果"]["项目反差"] == {"差": -1}
        assert "课堂小测" not in str(profile)
        assert "隐私药物名称测试" not in str(profile)


def test_old_questionnaire_no_permission_no_external_request():
    def never(*args):
        raise AssertionError("no request expected")
    answer = sample_four_v2(scale="four-v1", ai=False)
    result = speech_gen.evaluate_student_script(dict(answers=answer), call_model=never)
    assert result["supported"] is False


def test_missing_or_invented_responses_must_not_be_cached():
    import pytest
    rec = dict(answers=sample_four_v2(), result=dict(types=[], patterns={}))
    for bad in ("empty", "index", "evidence", "duplicate"):
        def mock(prompt, payload):
            proposals = [
                {"entryId": v["entryId"], "confidence": "high", "highGrade": "high",
                 "keepParagraphs": [0], "evidenceIds": ["F1"]}
                for v in payload["候选话术"]
            ]
            if bad == "empty":
                proposals = []
            elif bad == "index":
                proposals[0]["keepParagraphs"] = [999]
            elif bad == "evidence":
                proposals[0]["evidenceIds"] = ["not-in-this-form"]
            else:
                proposals.append(proposals[0])
            return {"evaluations": proposals}
        with pytest.raises(RuntimeError):
            speech_gen.evaluate_student_script(rec, call_model=mock)


def test_all_low_is_a_complete_valid_review():
    rec = dict(answers=sample_four_v2(), result=dict(types=[], patterns={}))
    seen = []
    def respond(prompt, payload):
        ids = [x["entryId"] for x in payload["候选话术"]]
        seen.extend(ids)
        assert not any("没有" in s for s in payload["可引用事实"].values() if "对话回应" not in s)
        return {"evaluations": [dict(entryId=i, confidence="low") for i in ids]}
    result = speech_gen.evaluate_student_script(rec, call_model=respond, max_workers=1)
    assert len(set(seen)) == result["evaluatedCount"] == len(seen) > 0
    assert result["items"] == []
