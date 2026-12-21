"""Cohort-independent checks for the evidence / decision boundary."""

from copy import deepcopy
from itertools import product

import pytest

import advice
from profile_review import Review, choose
from rules import FLAGS, ITEMS, OPT, A, B, E, G, R, S
from tools.replay_evidence import (
    DX,
    checked,
    digest,
    report_pair,
    run,
    without_simulation,
    work,
)


def form(**ratings):
    options = {
        k: OPT[k][-1]
        for k in ("hand", "schoolType", "schoolLevel", "attention", "quiz")
    }
    return {
        **options,
        "scores": {**dict.fromkeys(ITEMS, 1), **ratings},
        "detail": {},
        "math": OPT["grades"][4],
        "chinese": OPT["grades"][4],
        "accept": True,
        "ai": True,
        "scale": "four-v1",
    }


def test_no_vote_endpoint_for_either_four_level_version(monkeypatch):
    def forbidden(*args):
        pytest.fail("unexpected request for type votes")

    monkeypatch.setattr(advice, "chat", forbidden)
    for version in ("four-v1", "four-v2"):
        assert advice.inspect_evidence(dict(form(), scale=version), [], []) is None


def test_old_audit_cannot_change_current_outcome():
    a = form(focus=3, read=3, write=4, absorb=3)
    expected = run(a)
    assert expected["types"] == [S, R]
    for raw in product((0, 1), repeat=6):
        obj = Review(a, project_v1=True, model={"v": list(raw), "delta": []})
        assert obj.soft == [0] * 6
        actual = obj.decide()
        assert actual["steps"].pop("model")["signals"] == list(raw)
        assert actual == expected


def test_rank_all_six_combinations():
    for vector in product((0, 1), repeat=6):
        a, e, b, s, r, g = vector
        tags = choose(vector)
        assert len(tags) <= 2 and len(tags) == len(set(tags))
        assert set(tags) <= {
            t for t, hit in zip((A, E, B, S, R, G), vector, strict=True) if hit
        }
        if e and b:
            assert E not in tags and B in tags
        if s and (b or e):
            assert tags == [S, B if b else E]
        if s and r and not (b or e):
            assert tags == [S, R]
        if (b or e) and r and not s:
            assert tags == [B if b else E, R]
        if a and e and not (s or r or b):
            assert tags == [E, A] and choose(vector, allow_joint=False) == [E]
        if g and not (a or e or b or s or r):
            assert tags == [G]


def table(**values):
    return {
        "column": "合成分数",
        "t": "韦氏儿童智力量表第四版",
        "indices": values,
        "flags": [],
    }


def test_same_cell_integer_and_matching_label_only():
    first = table(言语理解=113, 知觉推理=93)
    second = table(言语理解指数="言语理解指数: 113", 知觉推理指数="93")
    assert report_pair(first, second) == (
        {"indices": first["indices"], "flags": []},
        False,
    )
    for value in ("知觉推理指数:113", "113至125", "113.0", True, None, 114):
        assert not report_pair(first, table(言语理解=value, 知觉推理=93))[0]["indices"]
    assert not report_pair(first, table(言语理解=113))[0]["indices"]
    assert not report_pair(first, None)[0]["indices"]
    bad = table(知觉推理=93, 流体推理=94)
    assert not report_pair(bad, bad)[0]["indices"]


@pytest.mark.parametrize(
    "key,value",
    [
        ("column", "原始分"),
        ("column", "合成分百分等级"),
        ("column", "合成分数剖析图"),
        ("t", "韦氏幼儿智力量表"),
        ("t", "WAIS"),
        ("t", "简版韦氏"),
    ],
)
def test_wrong_scale_does_not_contribute(key, value):
    page = table(言语理解=101, 加工速度=72)
    assert not report_pair(page, {**page, key: value})[0]["indices"]


def test_observation_is_not_a_type_and_art_pages_are_independent():
    page = {**table(), "flags": [DX], "types": [R, B], "delta": [60], "v": [1] * 6}
    rx, dx = report_pair(page, page)
    assert dx and run(form(write=4), [rx], dx=dx)["types"] == [A]
    for other in ({}, {"flags": [FLAGS[0]]}, {"flags": [DX], "e": "疑似"}):
        assert report_pair(page, other) == ({"indices": {}, "flags": []}, False)
    a = form(write=4)
    a.update(artTime=30, solo="独立完成")
    w1 = work({"a": 10, "b": 7}, "第一页")
    w2 = work({"a": 7, "b": 10}, "第二页")
    result = run(a, works=[w1, w2])
    assert result["art"]
    assert result["steps"]["artPages"] == [
        {"location": "第一页", "scores": {"结构复杂": 10}},
        {"location": "第二页", "scores": {"细节丰富": 10}},
    ]
    assert run(a, works=[w1, work({"a": 8, "b": 8}, "第二页")])["art"]
    a.pop("artTime")
    assert run(a, works=[work({"a": 8, "b": 8}, "第一页")])["art"]
    assert run(dict(a, solo="有人帮助"), works=[w1])["art"]
    assert not run(a, works=[dict(w1, valid=False)])["art"]
    assert not run(a, works=[dict(w1, complexity=11)])["art"]
    assert not run(a, works=[dict(w1, complexity=True)])["art"]


def test_repeated_motifs_are_detail_without_requiring_complex_structure():
    photo = advice.parse_artwork(
        {"valid": True, "complexity": 2, "detail": 8, "features": ["重复单元"]}
    )
    assert photo and run(form(), works=[photo])["types"] == [S]
    assert run(form(), works=[dict(photo, detail=7)])["art"] is True
    assert not run(form(), works=[dict(photo, detail=7, features=["简单轮廓"])])["art"]
    assert (
        "重复单元"
        not in advice.parse_artwork(
            dict(photo, detail=5, features=["简单轮廓", "背景印花重复图案"])
        )["features"]
    )
    assert not advice.parse_artwork(dict(photo, types=[E]))
    assert not advice.parse_artwork(dict(photo, valid=False))


def test_guess_removal_does_not_change_source_or_create_absence():
    a = form(focus=4, write=4, absorb=3)
    a["detail"]["write"] = ["字迹难辨", "影响做题"]
    before = deepcopy(a)
    source = {
        "scores": {**dict.fromkeys(ITEMS, "原九题"), "absorb": "模拟"},
        "options": {"write": {"字迹难辨": "模拟", "影响做题": "既有直录"}},
    }
    r = without_simulation(a, source)
    assert r["scores"]["absorb"] is None
    assert r["detail"]["write"] == ["影响做题"]
    assert S in run(a)["types"] and S not in run(r)["types"]
    assert before == a


def test_mismatched_receipts_fail_closed(tmp_path):
    (tmp_path / "a").write_bytes(b"altered")
    with pytest.raises(ValueError, match="摘要不符"):
        checked(tmp_path, "a", {"a": digest(b"old")})


def test_contributions_only_count_selected_task_contexts_once():
    from tools.replay_evidence import contributions
    from profile_review import project_archive

    a = form(focus=1, focusLife=3, absorb=3, read=4, write=4)
    result = run(a)
    assert result["types"] == [S, R]
    usage = contributions(project_archive(a), result)
    assert usage["focus", ""] == {S}
    assert usage["focus", "生活任务"] == {S}
    assert ("focus", "学习任务") not in usage
    assert usage["read", ""] == {R}
    assert all(A not in labels for labels in usage.values())


def test_repeated_pattern_contributes_only_when_direction_is_kept():
    art = dict(valid=True, complexity=4, detail=6, features=["重复单元"])
    result = run(
        form(write=3, read=3),
        reports=[dict(indices={"言语理解": 119, "工作记忆": 98}, flags=[])],
        works=[art],
    )
    assert result["art"] and result["steps"]["signals"][3]
    # 谱系 & 2E outrank 读写障碍: S and E are kept, R is dropped so R contributes nothing
    assert result["types"] == [S, E]
    assert any(
        "art" in w["other"]
        for w in result["steps"]["support"].get(S, [])
    )
    assert R not in result["steps"]["support"]


def test_local_page_review_is_bound_to_complete_source_and_has_no_type_labels():
    from tools.replay_evidence import page_indices

    scores = dict(言语理解=105, 知觉推理=102, 工作记忆=90, 加工速度=93)
    checked_page = dict(original="a", indices=scores, note="查看转换表")
    assert page_indices("a", checked_page) == scores
    assert not page_indices("a", dict(checked_page, indices={}))
    for bad in [
        dict(checked_page, original="b"),
        dict(checked_page, indices={"知觉推理": 102}),
        dict(checked_page, indices=dict(scores, 知觉推理=False)),
        dict(checked_page, types=["2E"]),
    ]:
        with pytest.raises(ValueError):
            page_indices("a", bad)
