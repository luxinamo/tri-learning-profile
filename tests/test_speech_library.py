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

    # Zero-truncation check: every eligible matched entry must appear in its primaryTagId bucket
    matched_ids = set(matched)
    bucket_eids = {e["id"] for lst in plan["buckets"].values() for e in lst}
    stage = speech_gen.GRADE_STAGE.get((answers.get("grade") or "").strip())
    math_band = speech_gen._safe_band(answers, "math")
    for e in speech_gen.ENTRIES:
        eid = e["id"]
        allowed = speech_gen.ENTRY_ALLOWED_STAGES.get(eid)
        if allowed is not None and (not stage or stage not in allowed):
            continue
        if eid in speech_gen.ENTRY_REQUIRE_HIGH_SCORE and math_band != 3:
            continue
        if eid == "C265" and not (
            "goal:strength_subject" in matched_ids or "goal:olympiad" in matched_ids or math_band == 3
        ):
            continue
        if e["kind"] == "standalone" and e["primaryTagId"] in matched_ids:
            assert eid in bucket_eids
        elif e["kind"] == "cross" and set(e["tagIds"]) <= matched_ids:
            assert eid in bucket_eids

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


def test_normalize_live_response_handles_real_model_quirks_without_fabricating():
    chunk = [
        {"id": "A006", "paragraphs": [{"index": 0}, {"index": 1}]},
        {"id": "S012", "paragraphs": [{"index": 0}, {"index": 1}]},
        {"id": "C001", "paragraphs": [{"index": 0}]},
    ]
    facts = {"F1": "计算选了“严重”", "F2": "读题选了“经常”", "F3": "书写选了“经常”", "F4": "年级为三年级"}
    raw = {
        "evaluations": [
            # Exact prod failure: unselected row carrying non-empty reason + evidenceIds + keepParagraphs
            {
                "entryId": "A006",
                "confidence": "Medium",
                "highGrade": "low",
                "keepParagraphs": [0],
                "evidenceIds": ["F1"],
                "reason": "间接相关",
            },
            # High row with extra chatter, string paragraph index, duplicate, >3 facts, case/prefix variants
            {
                "entryId": "S012",
                "confidence": "HIGH",
                "highGrade": "高·高",
                "keepParagraphs": ["1", 0, 1, 99],
                "evidenceIds": ["f1：计算选了“严重”", "F2", "F99", "F3", "F4"],
                "reason": "直接匹配",
            },
            # High row with ONLY invented fact -> safely downgraded to low (never crashes or hallucinates)
            {
                "entryId": "C001",
                "confidence": "high",
                "highGrade": "high",
                "keepParagraphs": [0],
                "evidenceIds": ["F99"],
            },
            # Unknown extra entryId -> cleanly ignored
            {"entryId": "UNKNOWN", "confidence": "high", "keepParagraphs": [0], "evidenceIds": ["F1"]},
        ]
    }
    norm = speech_gen._normalize_live_response(raw, chunk, facts)
    validated = speech_gen.validate_batch(norm, chunk, facts)
    by_id = {r["entryId"]: r for r in validated}
    assert by_id["A006"] == {"entryId": "A006", "confidence": "medium"}
    assert by_id["S012"]["confidence"] == "high"
    assert by_id["S012"]["highGrade"] == "high"
    assert by_id["S012"]["keepParagraphs"] == [0, 1]
    assert by_id["S012"]["evidenceIds"] == ["F1", "F2", "F3"]
    assert by_id["C001"] == {"entryId": "C001", "confidence": "low"}


def test_live_mode_recovers_missing_entries_and_isolated_batch_blip(monkeypatch):
    rec = dict(answers=sample_four_v2(), result=dict(types=["ADHD"], patterns={}))
    calls = {"n": 0}
    calc_label = speech_gen.TAG_BY_ID["trait:calc_fluency"]["label"]

    def fake_deepseek(system_prompt, payload, *, temperature=0, retry_hint=""):
        calls["n"] += 1
        assert list(payload.keys()) == ["本生资料", "可引用事实", "当前评审标签", "候选话术"]
        assert "是否核心高亮" not in payload["当前评审标签"]
        cands = payload["候选话术"]
        fact_id = next(iter(payload["可引用事实"]))
        # Simulate one persistent transient upstream error on one batch only
        if any(c["primaryTag"] == calc_label for c in cands):
            raise RuntimeError("transient 502")
        # Simulate missing 1 entry in a multi-item batch + extra fields on unselected
        if len(cands) >= 3 and temperature == 0:
            rows = [
                {
                    "entryId": cands[0]["entryId"],
                    "confidence": "high",
                    "highGrade": "high",
                    "keepParagraphs": [0],
                    "evidenceIds": [fact_id],
                    "reason": "多余说明字段",
                }
            ]
            for c in cands[1:-1]:
                rows.append({"entryId": c["entryId"], "confidence": "low", "reason": "不选也附带了原因"})
            return {"evaluations": rows}
        return {
            "evaluations": [
                {"entryId": c["entryId"], "confidence": "low", "evidenceIds": [fact_id]}
                for c in cands
            ]
        }

    monkeypatch.setattr(speech_gen, "_default_call_deepseek", fake_deepseek)
    monkeypatch.setattr(speech_gen.time, "sleep", lambda _s: None)
    result = speech_gen.evaluate_student_script(rec, max_workers=2)
    assert result["supported"] is True
    assert result["evaluatedCount"] > 0
    assert result.get("partial") is True
    assert len(result["items"]) >= 1


def test_imported_p001_p170_simulation_record_supports_script():
    sim_scores = {item["id"]: 2 for item in FORM["items"]}
    sim_scores.update({"focus": 4, "focusLife": 3, "read": 4, "write": 4, "word": 3, "logic": 4})
    p170_like = {
        "answers": {
            "scale": "four-v1",
            "sex": "男",
            "grade": "四年级",
            "hand": "右利手",
            "schoolType": "公办",
            "schoolLevel": "普通学校",
            "minutes": 120,
            "math": "70～89 分",
            "chinese": "70～89 分",
            "quiz": "大部分时候能做完",
            "goals": ["建立学好数学的信心"],
            "sources": ["正式诊断"],
            "attention": "明确诊断",
            "scores": sim_scores,
            "detail": {"read": ["漏读", "猜读"], "write": ["字迹难辨", "影响做题"]},
        },
        "result": {"types": ["谱系", "2E"], "patterns": {}},
        "verifiedReports": [],
        "works": [],
        "simulation": {"scores": {}},
    }
    plan = speech_gen.match_tags(p170_like)
    assert plan is not None and "type:谱系" in plan["matched"]
    def responder(prompt, payload):
        fid = next(iter(payload["可引用事实"]))
        return {
            "evaluations": [
                {
                    "entryId": c["entryId"],
                    "confidence": "high" if i == 0 else "low",
                    **({"highGrade": "high", "keepParagraphs": [0], "evidenceIds": [fid]} if i == 0 else {}),
                }
                for i, c in enumerate(payload["候选话术"])
            ]
        }
    res = speech_gen.evaluate_student_script(p170_like, call_model=responder, max_workers=2)
    assert res["supported"] is True and res["items"]


def test_stage_and_score_gating_respects_below_90_low_and_relative_strength_peiyou():
    # 1. 70-89 is strictly below 90 (成绩低下), NOT "中高段"; S149 blocked, relative-strength C244/A028 preserved
    ans_79 = sample_four_v2(
        grade="四年级",
        math="70～89 分",
        chinese="70～89 分",
        goals=["让数学成为优势学科", "建立学好数学的信心"],
    )
    ans_79["scores"].update({"mood": 3, "word": 4, "read": 4, "logic": 4})
    ans_79["detail"].update({"mood": ["学习时焦虑"], "word": ["应用题"], "read": ["漏读"], "logic": ["找图形规律"]})
    rec_79 = {"answers": ans_79, "result": {"types": ["2E", "读写障碍"], "patterns": {}}}
    plan_79 = speech_gen.match_tags(rec_79)
    cand_ids_79 = {e["id"] for b in plan_79["buckets"].values() for e in b}
    assert "S149" not in cand_ids_79
    assert "C357" not in cand_ids_79
    assert "A028" in cand_ids_79  # relative-strength 扬长培优 stays eligible for <90 students
    assert "C244" in cand_ids_79  # relative-strength algebra focus stays eligible
    assert "中高段" not in str(plan_79["matched"].get("advice:beyond_scores", ""))
    prof_79 = speech_gen.build_student_profile(rec_79, ans_79)
    assert "低于90分" in prof_79["基本信息"]["数学学习水平"]
    assert prof_79["基本信息"]["当前学段"] == "小学中年级（三、四年级）"

    # 2. Custom score 75/100 (<80) explicitly classified as 学习障碍级低下水平
    ans_75 = sample_four_v2(grade="五年级", math="填写得分和满分", mathScore=75, mathFull=100)
    prof_75 = speech_gen.build_student_profile({"answers": ans_75, "result": {"types": ["ADHD"], "patterns": {}}}, ans_75)
    assert "低于80分" in prof_75["基本信息"]["数学学习水平"]
    assert any("低于80分" in v for v in prof_75["可引用事实"].values())

    # 3. Preschool (大班) excludes primary-exam/fraction/high-grade entries and suppresses 课堂小测
    ans_pre = sample_four_v2(grade="大班", math="暂无稳定成绩", chinese="暂无稳定成绩")
    ans_pre["scores"].update({"mood": 3, "calc": 3, "word": 3, "read": 3, "write": 3})
    ans_pre["detail"].update({"mood": ["学习时焦虑"], "calc": ["经常算错"], "word": ["应用题"], "read": ["漏读"], "write": ["字迹难辨"]})
    rec_pre = {"answers": ans_pre, "result": {"types": ["谱系", "2E"], "patterns": {}}}
    plan_pre = speech_gen.match_tags(rec_pre)
    cand_ids_pre = {e["id"] for b in plan_pre["buckets"].values() for e in b}
    for bad in ("S149", "C249", "C240", "S064", "S070", "S091", "C151", "C117", "C118", "C244", "P003", "S102", "S150"):
        assert bad not in cand_ids_pre, f"Preschool should not receive {bad}"
    prof_pre = speech_gen.build_student_profile(rec_pre, ans_pre)
    assert prof_pre["基本信息"]["当前学段"] == "学前/幼儿园"
    assert not any("课堂小测" in v for v in prof_pre["可引用事实"].values())

    # 4. Junior high (初二) excludes 1st-grade 凑十法 / primary word problems / 11岁前
    ans_jr = sample_four_v2(grade="初二", math="40～69 分", chinese="40～69 分")
    ans_jr["scores"].update({"mood": 3, "calc": 3, "word": 3, "read": 3, "write": 3})
    ans_jr["detail"].update({"mood": ["学习时焦虑"], "calc": ["经常算错"], "word": ["应用题"], "read": ["漏读"], "write": ["字迹难辨"]})
    rec_jr = {"answers": ans_jr, "result": {"types": ["ADHD"], "patterns": {}}}
    plan_jr = speech_gen.match_tags(rec_jr)
    cand_ids_jr = {e["id"] for b in plan_jr["buckets"].values() for e in b}
    for bad in ("S149", "C151", "S070", "S091", "C240", "C214", "A030"):
        assert bad not in cand_ids_jr, f"Junior high should not receive {bad}"

    # 5. >=90 primary students CAN receive S149 (and beyond_scores signal)
    ans_95 = sample_four_v2(grade="四年级", math="90 分及以上", chinese="90 分及以上")
    ans_95["scores"].update({"mood": 3})
    ans_95["detail"].update({"mood": ["学习时焦虑"]})
    rec_95 = {"answers": ans_95, "result": {"types": ["2E"], "patterns": {}}}
    plan_95 = speech_gen.match_tags(rec_95)
    cand_ids_95 = {e["id"] for b in plan_95["buckets"].values() for e in b}
    assert "S149" in cand_ids_95
    assert "90 分及以上" in str(plan_95["matched"]["advice:beyond_scores"]["signals"])

    # 6. Junior high uses its own 4-tier scale: >=90 优秀, 80-89 中等, 60-79 偏下, <60 学习障碍
    for score, full, expect_label, expect_s149 in (
        (110, 120, "优秀", True),     # ~92%
        (102, 120, "中等", True),     # 85%
        (84, 120, "偏下", False),     # 70%
        (66, 120, "学习障碍", False), # 55% (<60%)
    ):
        ans_j = sample_four_v2(
            grade="初二", math="填写得分和满分", mathScore=score, mathFull=full, chinese="70～89 分"
        )
        ans_j["scores"].update({"mood": 3})
        ans_j["detail"].update({"mood": ["学习时焦虑"]})
        rec_j = {"answers": ans_j, "result": {"types": ["ADHD"], "patterns": {}}}
        prof_j = speech_gen.build_student_profile(rec_j, ans_j)
        assert expect_label in prof_j["基本信息"]["数学学习水平"]
        plan_j = speech_gen.match_tags(rec_j)
        cids_j = {e["id"] for b in plan_j["buckets"].values() for e in b}
        assert ("S149" in cids_j) is expect_s149


def test_p0_live_broken_json_never_returns_empty_and_fast_fails_401_or_missing_key(monkeypatch, tmp_path):
    import httpx
    import pytest

    rec = dict(answers=sample_four_v2(), result=dict(types=["ADHD"], patterns={}))

    # 1. Broken JSON across all batches MUST raise RuntimeError (never silent empty result)
    monkeypatch.setattr(speech_gen, "_default_call_deepseek", lambda *a, **kw: {"broken": True})
    monkeypatch.setattr(speech_gen.time, "sleep", lambda _s: None)
    with pytest.raises(RuntimeError):
        speech_gen.evaluate_student_script(rec, max_workers=2)

    # 2. HTTP 401 fails fast on batch 0 without retrying or fanning out
    calls_401 = {"n": 0}

    def auth_fail(*a, **kw):
        calls_401["n"] += 1
        req = httpx.Request("POST", "https://api.deepseek.com/chat/completions")
        resp = httpx.Response(401, request=req)
        raise httpx.HTTPStatusError("401", request=req, response=resp)

    monkeypatch.setattr(speech_gen, "_default_call_deepseek", auth_fail)
    with pytest.raises(RuntimeError):
        speech_gen.evaluate_student_script(rec, max_workers=4)
    assert calls_401["n"] == 1

    # 3. Missing/empty API key file fast-fails before any network call
    empty_key = tmp_path / "empty-key"
    empty_key.write_text("", encoding="utf-8")
    monkeypatch.setenv("DEEPSEEK_API_KEY_FILE", str(empty_key))
    monkeypatch.setattr(speech_gen, "_default_call_deepseek", speech_gen._REAL_DEFAULT_CALL_DEEPSEEK)
    with pytest.raises(RuntimeError):
        speech_gen.evaluate_student_script(rec, max_workers=4)


def test_expc_precision_preschool_unknown_grade_forget_life_and_part1_neutrality():
    import json

    # 1. Preschool never gets primary <90 / <80 exam-score labels even if score filled
    ans_pre = sample_four_v2(grade="幼儿园大班", math="70～89 分", chinese="40～69 分")
    prof_pre = speech_gen.build_student_profile({"answers": ans_pre, "result": {"types": ["2E"], "patterns": {}}}, ans_pre)
    assert prof_pre["基本信息"]["当前学段"] == "学前/幼儿园"
    assert "学前阶段" in prof_pre["基本信息"]["数学学习水平"]
    assert "低于90" not in str(prof_pre) and "学习障碍" not in str(prof_pre)

    # 2. Unknown grade fails closed on stage-bound entries; 七年级 maps to stage:junior
    ans_unk = sample_four_v2(grade="外籍预科")
    plan_unk = speech_gen.match_tags({"answers": ans_unk, "result": {"types": ["ADHD"], "patterns": {}}})
    unk_eids = {e["id"] for b in plan_unk["buckets"].values() for e in b}
    for stage_bound in ("C249", "C151", "S070", "A028", "P003"):
        assert stage_bound not in unk_eids
    assert speech_gen.GRADE_STAGE["七年级"] == "stage:junior"

    # 3. forget with ONLY lost items never triggers trait:memory_wm
    ans_lost = sample_four_v2(grade="四年级")
    for k in CURRENT:
        ans_lost["scores"][k] = 1
    ans_lost["detail"] = {}
    ans_lost["scores"]["forget"] = 4
    ans_lost["detail"]["forget"] = ["丢三落四", "遗失物品"]
    plan_lost = speech_gen.match_tags({"answers": ans_lost, "result": {"types": [], "patterns": {}}})
    assert "trait:memory_wm" not in plan_lost["matched"]

    # 4. Pure life-task execution never triggers study-specific chunk/accompany advice
    ans_life = sample_four_v2(grade="四年级")
    for k in CURRENT:
        ans_life["scores"][k] = 1
    ans_life["detail"] = {}
    ans_life["scores"].update({"start": 4, "focus": 4, "finish": 3, "resist": 3})
    ans_life["detail"].update({
        "start": ["生活任务"], "focus": ["生活任务"], "finish": ["生活任务"], "resist": ["主动反抗"],
    })
    plan_life = speech_gen.match_tags({"answers": ans_life, "result": {"types": [], "patterns": {}}})
    assert "advice:chunk_routine" not in plan_life["matched"]
    assert "advice:accompany_focus" not in plan_life["matched"]
    assert "family:parent_alignment" not in plan_life["matched"]
    assert "trait:school_refusal" not in plan_life["matched"]

    # 5. Static KV prefix is 100% byte-for-byte identical across every batch for the same student
    prefixes = set()

    def spy_model(_prompt, payload):
        s = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        prefixes.add(s.split('"当前评审标签":{')[0])
        return {"evaluations": [{"entryId": c["entryId"], "confidence": "low"} for c in payload["候选话术"]]}

    speech_gen.evaluate_student_script(
        {"answers": sample_four_v2(), "result": {"types": ["ADHD"], "patterns": {}}},
        call_model=spy_model,
        max_workers=2,
    )
    assert len(prefixes) == 1

    # 6. Part 1 type_scripts: strictly 1-2 answers per section, each <= 150 chars, zero mismatch paragraphs
    for tname in TYPES:
        for sec, pids in speech_gen.TYPE_SCRIPTS[tname].items():
            assert 1 <= len(pids) <= 2, (tname, sec, len(pids))
            for pid in pids:
                txt = speech_gen.PARA_INDEX[pid]["text"]
                assert len(txt) <= 150, (tname, sec, pid, len(txt))
    for tname, forbidden in (
        ("2E", {"S149:0", "S149:1"}),
        ("ADHD", {"C151:0"}),
        ("读写障碍", {"S070:1", "C177:0"}),
    ):
        all_pids = {pid for lst in speech_gen.TYPE_SCRIPTS[tname].values() for pid in lst}
        assert not (all_pids & forbidden)
