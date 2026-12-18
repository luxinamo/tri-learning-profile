"""Pin questionnaire coverage, evidence attribution and the exact prompts used in a replay."""

import json
from pathlib import Path
from copy import deepcopy

import pytest

import advice
from rules import validate, classify, ITEMS, OPT, NAMES, E, S, B
from strategy import PROMPT, packet, render_prompt
from patterns import select
from tools.choice_probes import cases, extra_cases
from tools.runner_template import request_data, check_item
from tools.freeze_blind import freeze


def test_map_covers_each_option_in_place():
    text = (Path(__file__).resolve().parents[1] / "问卷选项与分型.md").read_text()
    rows = [
        row.split("|")
        for row in text.splitlines()
        if row.startswith("| ") and row.split("|")[1].strip().isdigit()
    ]
    from rules import CURRENT, CONTEXTS, TASKS

    assert len(ITEMS) == 25
    assert sum(len(row["choices"]) for row in ITEMS.values()) == 46
    keys = [k for k in ITEMS if k in CURRENT]
    assert len(rows) == len(keys) == 21
    choices = {k: CONTEXTS if k in TASKS else ITEMS[k]["choices"] for k in keys}
    assert sum(map(len, choices.values())) == 48
    for i, (row, k) in enumerate(zip(rows, keys, strict=True), 1):
        assert row[1].strip() == str(i)
        assert row[2].strip() == TASKS.get(k, NAMES[k])
        assert row[3].strip() == ("、".join(choices[k]) or "—")
        assert row[4].strip()
    for group in OPT.values():
        assert all(choice in text for choice in group)


def inputs(row):
    return row["answers"], row.get("verifiedReports", []), row.get("works", [])


@pytest.mark.parametrize(
    "row,want",
    list(cases()) + list(extra_cases()),
    ids=lambda x: x["key"] if isinstance(x, dict) else "".join(map(str, x)),
)
def test_local_evidence_and_retained_directions(row, want):
    args = inputs(row)
    validate(args[0])
    request = packet(*args)
    prompt = render_prompt(PROMPT, request)
    assert "\t" not in prompt
    context, example, end = prompt.split("\n", 2)
    context += end
    assert "{" not in context and "}" not in context and "@DELTA@" not in prompt
    assert json.loads(example)["delta"] == request["指数差"]
    assert row["key"] not in request
    # Only the corroborated literacy option path needs a positive model vote.
    model = {
        "delta": request["指数差"],
        "v": [0, 0, 0, 0, int(row["key"] == "成对读写"), 0],
    }
    r = classify(*args, model=model)
    assert r["steps"]["signals"] == want
    assert r["types"] == select(want)
    assert set(r["steps"]["support"]) == set(r["types"])


def test_quiz_is_a_substitute_not_a_converted_grade():
    assert OPT["quiz"] == ["大部分时候能做完", "做完一半左右", "没有小测或不清楚"]
    rows = {r["key"]: r for r, _ in cases()}
    for name, group in (("半卷懂题", E), ("半卷全面困难", B)):
        d = deepcopy(rows[name]["answers"])
        p = packet(d)
        assert p["数学小测"] == "一半" and "数学档" not in p
        assert "quiz" in classify(d)["steps"]["support"][group][0]["other"]
        for answer in (OPT["quiz"][0], OPT["quiz"][2]):
            assert group not in classify(dict(d, quiz=answer))["types"]
        actual = dict(d, math=OPT["grades"][-1], mathScore=81, mathFull=100)
        assert "数学小测" not in packet(actual)
        assert group not in classify(actual)["types"]
    with pytest.raises(ValueError):
        validate(dict(d, quiz="每次都做，能做完大半"))
    for key in ("hand", "schoolType", "schoolLevel"):
        for opt in OPT[key]:
            assert packet(dict(d, **{key: opt})) == p
            assert classify(dict(d, **{key: opt}))["types"] == classify(d)["types"]


def test_refusal_witness_independent_and_retained():
    d = next(r["answers"] for r, _ in cases() if r["key"] == "拒玩加校规")
    d["scores"].update(refuse=7, school=None)
    d["detail"].pop("school")
    assert S not in classify(d)["types"]
    for other in (
        {"rigid": 7},
        {"topic": 7},
        {"school": 7},
        {"absorb": 8, "repeat": 8},
    ):
        x = dict(d, scores={**d["scores"], **other})
        assert set(classify(x)["steps"]["support"][S][0]["items"]) == {"refuse", *other}
        x["scores"]["refuse"] = 6
        assert S not in classify(x)["types"]


def test_online_and_blind_messages_are_identical(tmp_path, monkeypatch):
    rows = [r for r, _ in (*cases(), *extra_cases())]
    dest = tmp_path / "inputs"
    freeze(rows, dest)
    env = {"__name__": "frozen"}
    exec((dest / "run_blind.py").read_text(), env)
    monkeypatch.setattr(advice, "credential", lambda *args: "dummy")
    monkeypatch.setattr(advice, "MODEL", env["MODEL"])
    sent = []

    def fakepost(*args, **kwargs):
        sent.append(kwargs["json"])
        return advice.httpx.Response(
            200,
            request=advice.httpx.Request("POST", "https://example.invalid"),
            json={"choices": [{"message": {"content": "{}"}}]},
        )

    monkeypatch.setattr(advice.httpx, "post", fakepost)
    for r in rows:
        data = packet(*inputs(r))
        advice.chat(PROMPT, data)
        assert (
            sent[-1]
            == json.loads(request_data(PROMPT, data))
            == json.loads(env["request_data"](PROMPT, data))
        )
        if "数学小测" in data:
            for addition in ({"数学档": 1}, {"数学小测": "其他文本"}):
                with pytest.raises(ValueError):
                    check_item(
                        {k: v for k, v in {**data, **addition}.items() if k != "指数差"}
                        | {"指数差": data["指数差"]},
                        env["SEAL"],
                    )


def test_artwork_rejects_unsupported_extreme_scores(monkeypatch):
    result = {"valid": True, "complexity": 8, "detail": 8}
    monkeypatch.setattr(advice, "chat", lambda *args: result)
    for bad in (
        None,
        [],
        "分层构图",
        ["重复单元"],
        ["细小变化"],
        ["部件连接"],
        ["无关字段"],
    ):
        result["features"] = bad
        assert advice.artwork("mock") == {}
    result["features"] = ["部件连接", "细小变化"]
    assert advice.artwork("mock") == result
    result["分钟"] = 60
    assert advice.artwork("mock") == {}


def test_report_image_checker_requires_composite_column():
    from tools.check_vision import read_result

    row = {"column": "主指数合成分", "indices": {"知觉推理": 100}, "flags": []}
    assert read_result(json.dumps(row)) == row
    for replacement in (
        {"column": ""},
        {"column": "原始分合计"},
        {"column": "合成分百分等级"},
        {"indices": {"总智商": 110}},
        {"flags": ["ADHD"]},
        {"indices": {"知觉推理": 100, "视觉空间": 96}},
    ):
        with pytest.raises(ValueError):
            read_result(json.dumps({**row, **replacement}))
    empty = {"column": "", "indices": {}, "flags": ["确诊书写障碍"]}
    assert read_result(json.dumps(empty)) == empty


def test_artwork_observation_punctuation_and_restricted_details(monkeypatch):
    scores = dict(valid=True, complexity=5, detail=4, features=["重复单元"])
    raw = dict(scores, observation="窗格成行排列；门窗边框需要对齐。")
    monkeypatch.setattr(advice, "chat", lambda *_: raw)
    assert advice.artwork("mock") == dict(scores, observation="窗格成行排列，门窗边框需要对齐。")
    for line in ("足以排除多动症的诊断", "已经独立绘制两小时", "文字" * 33, "<script>"):
        raw["observation"] = line
        assert advice.artwork("mock") == scores
