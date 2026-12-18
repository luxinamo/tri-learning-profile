"""Simulated replies test interface behavior only, never a model's perception."""
from datetime import date
from unittest.mock import patch

import pytest

import advice
from evidence import artwork_signals
from rules import CURRENT, ITEMS, OPT, TASKS, classify, validate


def example():
    row = {k: OPT[k][-1] for k in ("hand", "schoolType", "schoolLevel", "attention")}
    row.update(
        accept=True, scale="four-v2",
        diagnoses=[], scores=dict.fromkeys(sorted(CURRENT), 1),
        detail={"focus": ["生活任务"], "topic": ["别人换话题后仍接着讲"]},
        quiz=OPT["quiz"][1], goals=OPT["goals"][:1],
        math=OPT["grades"][3], chinese=OPT["grades"][2],
        dob=f"{date.today().year - 10}-01-01", sex="女", grade="四年级", minutes=120,
    )
    row["scores"].update(focus=4, topic=4, read=None)
    validate(row)
    return row


@pytest.mark.parametrize("motif,structure,detail,expected", [
    ("仅连接件", 7, 7, {}),
    ("手工重复图案", 8, 8, {"结构复杂": 8, "细节丰富": 8, "重复图案": None}),
    ("手工重复图案", 5, 8, {"细节丰富": 8, "重复图案": None}),
    ("手工重复图案", 3, 4, {"重复图案": None}),
    ("印花或背景", 3, 4, {}),
    ("未见", 8, 3, {"结构复杂": 8}),
    ("看不清", 4, 8, {"细节丰富": 8}),
    ("重复连接件", 5, 4, {}),
    (True, 5, 4, {}),
])
def test_separate_motif(motif, structure, detail, expected):
    # A contradictory old feature string cannot override the new field.
    obj = dict(
        valid=True, complexity=structure, detail=detail, pattern=motif,
        features=["部件连接", "局部纹理", "重复单元"],
        observation="上部圆形和下部长条的边缘相接。",
    )
    with patch.object(advice, "chat", return_value=obj) as call:
        got = advice.artwork("synthetic")
    call.assert_called_once_with(advice.ART, {"task": "作品结构与细节"}, "synthetic")
    assert dict(artwork_signals(got)) == expected
    assert "pattern" not in got
    assert not advice.parse_artwork(dict(obj, types=["未知"]))
    assert not advice.parse_artwork(dict(obj, valid=False))
    assert not advice.parse_artwork(dict(obj, detail=True))


def test_motif_needs_no_score_or_extra_feature_gate():
    obj = dict(valid=True, pattern="手工重复图案", complexity=4, detail=6, features=[],
               observation="下方一行短线组成连续的锯齿纹。")
    assert dict(artwork_signals(advice.parse_artwork(obj))) == {"重复图案": None}
    assert not advice.parse_artwork(obj, historical=True)
    old = dict(valid=True, complexity=4, detail=6, features=["反复连接的积木"])
    assert not artwork_signals(advice.parse_artwork(old))
    assert artwork_signals(advice.parse_artwork(old, historical=True))


def suggest(row, **changes):
    reply = dict(focus=["分心"], plan="把两件物品放回原处。", observe="记录中途提醒了几次。")
    reply.update(changes)
    result = classify(row)
    with patch.object(advice, "chat", return_value=reply) as call:
        advice.recommend(row, result, [], [])
    assert result["types"] == classify(row)["types"]
    assert call.call_count == 1
    return call.call_args.args[1], result


@pytest.mark.parametrize("math,quiz,send", [(3, 1, False), (4, 1, True), (4, 2, False)])
def test_task_wording(math, quiz, send):
    row = example()
    row.update(math=OPT["grades"][math], quiz=OPT["quiz"][quiz])
    validate(row)
    body, result = suggest(row)
    assert ("小测" in body) == send
    assert body["题意"]["话题转换"] == [ITEMS["topic"]["text"], "总是"]
    assert body["题意"]["分心"] == [TASKS["focus"], "严重"]
    assert body["项目"]["分心"][1] == ["生活任务"]
    assert body["题意"].keys() == body["项目"].keys()
    assert "读题" not in body["题意"]
    assert row["dob"] not in str(body) and "types" not in body
    assert result["comparison"] == ["分心 严重"]


@pytest.mark.parametrize("change", [
    dict(focus=[]), dict(focus="分心"), dict(focus=["读题"]),
    dict(focus=["分心", "读题"]), dict(focus=["分心", "分心"]),
    dict(focus=["分心", "话题转换", "情绪"]), dict(focus=[{}]),
    dict(plan="练" * 66), dict(observe="     "), dict(plan="按天赋型安排。"),
    dict(observe="记录猎人的时间。"), dict(types=[]),
])
def test_reject_bad_advice(change):
    _, result = suggest(example(), **change)
    assert result["aiState"] == "暂未生成"
    assert "plan" not in result and "comparison" not in result


def test_exact_limit_and_two_items():
    _, result = suggest(example(), focus=["分心", "话题转换"], plan="练" * 65)
    assert len(result["plan"]) == 65 and len(result["comparison"]) == 2


def test_visible_layout_does_not_replace_scoring():
    row = dict(valid=True, pattern="未见", complexity=7, detail=5,
               features=["分层构图"], observation="画面上部和下部分为多格。")
    for value in advice.LAYOUT_OPTIONS:
        parsed = advice.parse_artwork(dict(row, layout=value))
        assert parsed and parsed["complexity"] == 7
        assert not artwork_signals(parsed)
    for value in (True, "编造的布局", None):
        assert not advice.parse_artwork(dict(row, layout=value))


@pytest.mark.parametrize("finish,content", [
    ("length", "{}"), ("content_filter", "{}"), ("stop", '{"detail":8,"detail":9}'),
])
def test_reject_partial_or_duplicate_model_reply(finish, content):
    choice = dict(finish_reason=finish, message=dict(content=content))
    with patch.object(advice, "credential", return_value="synthetic"), patch.object(
        advice.httpx, "post"
    ) as post:
        post.return_value.json.return_value = dict(choices=[choice])
        with pytest.raises(ValueError):
            advice.chat(advice.ART, {"task": "作品结构与细节"}, "synthetic")
        assert post.call_count == 1
