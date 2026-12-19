"""New submissions and historic questionnaires keep distinct scales and presentation."""

import pytest
from rules import (
    ITEMS,
    OPT,
    FLAGS,
    W4,
    W5,
    A,
    E,
    B,
    S,
    R,
    G,
    COMPULSION,
    classify,
    validate,
)
from roles import ROLES, cards, names
from strategy import packet, render_prompt, PROMPT
from profile_review import choose


def form(**values):
    a = {
        k: OPT[k][-1]
        for k in ("hand", "schoolType", "schoolLevel", "attention", "quiz")
    }
    a.update(
        scale="four-v1",
        scores={**dict.fromkeys(ITEMS, None), **values},
        detail={},
        math=OPT["grades"][4],
        chinese=OPT["grades"][4],
        accept=True,
        ai=False,
    )
    return a


def test_roles():
    assert names([A, S, E, B, R, G]) == [
        "猎人",
        "祭司",
        "驯兽师",
        "工匠",
        "探路者",
        "战略家",
    ]
    assert len(set(r[1] for r in ROLES.values())) == 6
    assert cards([]) == [] and names([E, R]) == ["驯兽师", "探路者"]
    for row in cards(ROLES):
        assert set(row) == {"name", "scene", "theme", "story", "practice"}
        assert not any(k in str(row) for k in ROLES)


@pytest.mark.parametrize("grade", [0, 5, 10, -1, True, 2.2, "3"])
def test_distinct_versions(grade):
    d = form(write=grade)
    with pytest.raises(ValueError):
        validate(d)
    if type(grade) is int and 0 <= grade <= 10:
        del d["scale"]
        validate(d)


@pytest.mark.parametrize("value", [1, 2])
def test_known_absence(value):
    assert classify(form(focus=3, write=value))["types"] == [S]
    assert classify(form(focus=3))["types"] == [A]
    assert classify(form(focus=3, write=value), [{"flags": [FLAGS[2]], "indices": {}}])[
        "types"
    ] == [R]
    assert not classify(form(focus=value, focusLife=value))["types"]
    assert not classify(form(focus=value))["types"]
    assert not classify(form())["types"]
    d = form(rigid=value)
    d["detail"] = {"rigid": [COMPULSION]}
    with pytest.raises(ValueError):
        validate(d)


@pytest.mark.parametrize("value", [3, 4])
def test_independent_evidence(value):
    d = form(rigid=value, focusLife=value)
    assert classify(d)["types"] == [A]
    d["detail"] = {"rigid": [COMPULSION]}
    assert classify(d)["types"] == [S]
    d = form(absorb=value)
    d["attention"] = "明确诊断"
    assert classify(d)["types"] == [S]
    d["attention"] = "明确排除"
    assert not classify(d)["types"]
    assert classify(form(refuse=value, school=value))["types"] == [S]
    assert not classify(form(refuse=value))["types"]
    assert classify(form(logic=value, word=value, focus=3))["types"] == [E, A]


@pytest.mark.parametrize("keys", [W4, W5])
def test_gift_and_gap(keys):
    def check(first, other):
        return classify(
            form(focus=4),
            [{"indices": dict(zip(keys, [first] + [other] * (len(keys) - 1)))}],
        )["types"]

    assert check(131, 131) == [G]
    assert check(130, 130) == [A]
    assert check(150, 130) == [E, A]
    assert check(149, 130) == [G]
    assert check(95, 75) == [B]
    assert check(100, 75) == [E, A]


@pytest.mark.parametrize(
    "raw,expected",
    [
        ([S, A, B, E, R], [S, B]),
        ([S, A, E, R], [S, E]),
        ([S, A, B, E], [S, B]),
        ([S, A, E], [S, E]),
        ([A, B, E, R], [B, R]),
        ([A, E, R], [E, R]),
        ([E, A], [E, A]),
        ([B, A], [B]),
        ([A, R], [R]),
        ([A, S, R], [S, R]),
        ([A, G], [G]),
        ([S, G], [S]),
        ([R, G], [R]),
    ],
)
def test_order(raw, expected):
    assert choose([k in raw for k in [A, E, B, S, R, G]]) == expected


def test_prompt_unknown_distinct():
    a = form(focus=4, write=2, rigid=3, topic=1)
    item = packet(a, [], [])
    prompt = render_prompt(PROMPT, item)
    assert "学习分心" in prompt and "无(1、2)=书写、话题转换" in prompt
    assert "生活分心" not in item
    assert "[]" in prompt


def test_replay_uses_four_level_priority_for_model_votes():
    from tools.assess_profiles import blind, replay, sha

    rows = [dict(key="one", answers=form(focus=4)), dict(key="two", answers=form())]
    preds = dict(meta=dict(n=2, input=sha(blind(rows)), prompt=sha(PROMPT.encode())),
                 predictions=[dict(http=200, response=dict(delta=[], v=v))
                              for v in ([1,1,0,0,0,0], [0,1,1,1,1,0])])
    assert [r["modelOnly"] for r in replay(rows, preds)] == [[E,A],[S,B]]
