import json
from copy import deepcopy
import pytest

import advice
from rules import ITEMS, OPT, FLAGS, W4, A, E, B, S, R, G, classify, validate
from strategy import WORDS, packet, normalize, PROMPT
from patterns import select, shape, differences, joint, ORDER, MEMORY
from tools.assess_profiles import blind, sha, replay
from tools.evidence_usage import measure, credited


def form(**scores):
    d = {
        k: OPT[k][-1]
        for k in ("hand", "schoolType", "schoolLevel", "quiz", "attention")
    }
    d.update(
        scores=dict.fromkeys(ITEMS, None),
        detail={},
        math=OPT["grades"][2],
        chinese=OPT["grades"][4],
        accept=True,
        ai=False,
    )
    d["scores"].update(scores)
    validate(d)
    return d


def report(*nums):
    return {"indices": dict(zip(W4, nums))}


def test_zero_is_not_missing():
    assert classify(form())["types"] == []
    d = form(focus=0, focusLife=0)
    assert classify(d)["types"] == []
    assert packet(d)["学习分心"] == 0
    assert classify(form(focus=9), [dict(flags=FLAGS[:1])])["types"] == []
    d = form(focus=9)
    d["attention"] = "明确诊断"
    assert "明确诊断" not in str(packet(d))
    assert classify(d, [report(90, 90)])["steps"]["delta"] == [0]


@pytest.mark.parametrize(
    "values,tags",
    [
        ((119, 100), [A]),
        ((120, 100), [E]),
        ((95, 70, 85, 90), [E, B]),
        ((88, 89, 89, 90), [B]),
        ((90, 90, 90, 90), [A]),
        ((89, 89, 89), [A]),
        ((100, 83, 84, 82), [A]),
        ((80,), [A]),
    ],
)
def test_indices_override_proxy(values, tags):
    d = form(logic=9, word=9, focus=8)
    assert classify(d, [report(*values)])["types"] == tags


def test_conflict_and_manual():
    d = form(focus=9)
    d.update(lowName="WMI", low=85, highName="VCI", high=110)
    assert classify(d)["types"] == [E]
    assert classify(d, [report(90, 89), report(112, 100)])["types"] == [A]
    assert packet(d, [report(90, 89), report(112, 100)])["指数差"] == [1, 12]
    assert packet(d, [report(90, 89)] * 2)["指数差"] == [1]
    d.update(lowName="PRI", highName="VSI")
    assert "韦氏" not in packet(d)


def test_shape_and_context():
    pair, quad = shape([0, 1, 2, 3, 4, 5, 6, 7, 8])
    assert (len(pair), len(quad), pair[0], quad[0]) == (36, 756, -1, -3)
    s = form(focus=9, forget=7, express=3, listen=4)["scores"]
    assert differences(s) == {MEMORY: 3}
    assert joint(s, differences(s))["distraction"]
    assert select([1, 1, 1, 1, 1, 1]) == [S, R]
    assert select([1, 0, 0, 0, 1, 0]) == [R]
    assert select([1, 0, 0, 0, 0, 0]) == [A]
    assert select([0, 0, 0, 0, 0, 1]) == [G]


def test_combined_evidence_only():
    d = form(focus=8, topic=8, negotiate=3, rigid=8, repeat=7, write=9, read=9)
    r = classify(d, [report(110, 80)])
    assert [x["name"] for x in r["steps"]["checks"]] == list(ORDER)
    assert list(credited(r)) == [S, R]
    assert ("focus", None) not in set.union(*credited(r).values())
    assert ("negotiate", None) in credited(r)[S]
    assert credited(r)[R] == {("read", None), ("write", None)}


@pytest.mark.parametrize(
    "complexity,detail,matched",
    [(8, 2, True), (4, 8, True), (7, 7, False), (9, 9, True)],
)
def test_artwork_either_signal(complexity, detail, matched):
    d = form(focus=8)
    art = [dict(valid=True, complexity=complexity, detail=detail)]
    for previous in [
        {},
        dict(artTime=1, solo="有人帮助"),
        dict(artTime=90, solo="独立完成"),
    ]:
        result = classify(dict(d, **previous), [], art)
        assert result["types"] == ([S] if matched else [A])
        assert "分钟" not in str(result["steps"]) and "solo" not in str(result["steps"])
        blind = packet(dict(d, **previous), [], art)
        assert "独立" not in blind and "分钟" not in blind


def test_only_corroborated_pair_and_matching_delta():
    d = form(focus=9, read=5, write=5, express=3)
    d["detail"] = {"read": ["漏读"], "write": ["影响做题"]}
    m = dict(v=[1, 1, 1, 1, 1, 1], delta=[0])
    rx = [report(90, 90)]
    assert classify(d, rx, model=m)["types"] == [R]
    assert classify(d, rx, model={**m, "delta": []})["types"] == [A]
    d["detail"].pop("write")
    assert classify(d, rx, model=m)["types"] == [A]


def test_model_data_scope_and_order(monkeypatch):
    d = form(focus=8, read=6)
    d.update(
        detail={"read": ["猜读"]}, med="私密", sex="私密", iq=115, attention="明确诊断"
    )
    rx = [dict(**report(103, 83), flags=[FLAGS[1], "明确诊断"], text="私密")]
    assert advice.inspect_evidence(d, rx, []) is None
    d["ai"] = True

    def respond(instruction, body):
        assert instruction == PROMPT
        assert "私密" not in str(body) and "明确诊断" not in str(body)
        assert body["勾选读题"] == ["猜读"] and body[FLAGS[1]] == 1
        return dict(delta=[20], **dict.fromkeys(WORDS, 0))

    monkeypatch.setattr(advice, "chat", respond)
    assert advice.inspect_evidence(d, rx, []) == dict(delta=[20], v=[0] * 6)
    with pytest.raises(ValueError):
        normalize(dict.fromkeys(WORDS, 1))
    with pytest.raises(ValueError):
        normalize(dict(delta=[True], **dict.fromkeys(WORDS, 1)))
    with pytest.raises(ValueError):
        json.loads('{"a":1,"a":2}', object_pairs_hook=advice.unique_fields)


def test_counts_omit_dropped_candidates_and_count_choices_separately():
    old = [dict(key="k", answers=form(focus=8, read=9))]
    new = deepcopy(old)
    new[0]["answers"]["detail"] = {"read": ["漏读", "猜读"]}
    snapshot = deepcopy(new)
    fields = measure(new, old)["fields"]
    assert len(fields) == 71 and new == snapshot
    f = {(r["item"], r["choice"]): r for r in fields}
    assert f["read", None]["originalSource"] == 1
    assert f["read", "猜读"]["proxySource"] == 1
    assert f["read", "猜读"]["lost"] == 1
    assert f["focus", None]["people"] == 0
    assert f["focus", None]["before"] == 1
    new[0]["answers"]["scores"]["focus"] = 6
    with pytest.raises(ValueError):
        measure(new, old)


def test_replay_binding_and_wrong_delta():
    rows = [
        dict(key="masked", answers=form(focus=8), verifiedReports=[report(110, 80)])
    ]
    meta = dict(n=1, input=sha(blind(rows)), prompt=sha(PROMPT.encode()))
    output = dict(
        meta=meta, predictions=[dict(http=200, response=dict(v=[1] * 6, delta=[0]))]
    )
    assert b"masked" not in blind(rows)
    result = replay(rows, output)[0]
    assert result["modelOnly"] is None and result["result"]["types"] == [E]
    rows[0]["answers"]["scores"]["logic"] = 5
    with pytest.raises(ValueError):
        replay(rows, output)


def test_report_retains_zero_rows_and_only_counts_final_evidence(tmp_path):
    from tools.render_usage import render
    import csv

    a = form(focus=8, read=9, write=9)
    a["med"] = "不应进入统计的内容"
    students = [dict(key="never-export-keys", answers=a)]
    counts = measure(students, students)
    render(counts, tmp_path / "table")
    html = (tmp_path / "table.html").read_text()
    assert "@@" not in html and "never-export-keys" not in html and a["med"] not in html
    assert html.count('<tr class="sub">') == 46
    with (tmp_path / "table.csv").open(encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 71 and sum(int(r["贡献"]) for r in rows) == 2
    assert all(r["贡献"] == "0" for r in rows if r["子选项"])
    assert counts["coverage"]["contributed"] == 1
    assert counts["coverage"]["proxy"] == 0
    assert counts["coverage"]["changedTypes"] == 0
    with pytest.raises(FileExistsError):
        render(counts, tmp_path / "table")


def test_five_score_gaps_do_not_replace_empty_report():
    d = form(
        focus=7,
        calc=5,
        write=7,
        read=7,
        forget=8,
        express=3,
        listen=4,
        mood=5,
        resist=7,
    )
    pkt = packet(d)
    assert next(reversed(pkt)) == "指数差"
    assert pkt["指数差"] == [] and len(pkt["项间差"]) == 5
    assert packet(d, [report(80, 80)])["指数差"] == [0]
    assert packet(d, [report(94, 70), report(100, 75)])["指数差"] == [24, 25]
