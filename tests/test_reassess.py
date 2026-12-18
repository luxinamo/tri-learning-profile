"""Replaying a stored form must not fabricate answers or relax submission validation."""

from copy import deepcopy
import json
import sqlite3
import pytest
from cryptography.fernet import Fernet
from rules import ITEMS, OPT, W4, validate
from profile_review import project_archive, Review
from strategy import WORDS, packet
from tools import reassess as rr


def form(**ratings):
    a = {
        k: OPT[k][-1]
        for k in ("hand", "schoolType", "schoolLevel", "attention", "quiz")
    }
    a.update(
        scale="four-v1",
        scores=dict.fromkeys(ITEMS, 1),
        detail={},
        math=OPT["grades"][4],
        chinese=OPT["grades"][4],
        accept=True,
        ai=False,
    )
    a["scores"].update(ratings)
    return a


@pytest.mark.parametrize(
    "study,life,score,chosen",
    [
        (1, 2, 2, []),
        (None, 2, None, []),
        (None, 4, 4, ["生活任务"]),
        (4, 2, 4, ["学习任务"]),
        (2, 3, 3, ["生活任务"]),
        (3, 4, 4, ["学习任务", "生活任务"]),
        (None, None, None, []),
    ],
)
def test_current_projection(study, life, score, chosen):
    a = form(focus=study, focusLife=life, negotiate=4, absorb=None)
    if study in (3, 4):
        a["detail"]["focus"] = [ITEMS["focus"]["choices"][0]]
    before = deepcopy(a)
    v = project_archive(a)
    assert a == before and len(v["scores"]) == 21
    assert v["scores"]["focus"] == score and v["detail"].get("focus", []) == chosen
    assert "negotiate" not in v["scores"]
    d = packet(v)
    assert "协商玩法" not in d and "学习分心" not in d and "生活分心" not in d
    assert "兴趣专注" not in d and d.get("勾选分心", []) == chosen
    result = Review(a, project_v1=True).decide()
    assert result["steps"]["explicitAttention"] == bool(chosen)
    assert result["patterns"] == d.get("项间差", {})
    with pytest.raises(ValueError):
        validate(v)


def test_mixed_frequency_is_displayed_as_reported():
    a = form(focus=3, focusLife=4)
    assert packet(project_archive(a))["分心"] == 4
    text = Review(a, project_v1=True).describe("focus", "focusLife")
    assert "学习分心选了“经常”" in text and "生活分心选了“严重”" in text


def test_replay_database(tmp_path, monkeypatch):
    key = Fernet.generate_key()
    box = Fernet(key)
    source = form(focus=3)
    private = dict(
        answers=dict(form(), med="个人输入", dob="2016-01-21"),
        files=[],
        result=Review(form()).decide(),
        works=[],
        verifiedReports=[],
    )
    archived = dict(
        answers={k: v for k, v in source.items() if k not in ("ai", "accept")},
        verifiedReports=[dict(indices=dict(zip(W4, [100, 98, 79, 98])), flags=[])],
        works=[],
        files=[dict(teacherOnly=True)],
        simulation={"original": {}},
        result=Review(source).decide(),
    )
    cohort = {f"P{i:03}": archived for i in range(1, 171)}
    monkeypatch.setattr(rr, "ARCHIVE", rr.sha(rr.encoded(cohort)))
    db = tmp_path / "records.sqlite"
    folder = tmp_path / "offline"
    with sqlite3.connect(db) as conn:
        conn.execute(
            "CREATE TABLE records(id TEXT PRIMARY KEY,owner TEXT,at INTEGER,payload BLOB)"
        )
        conn.execute(
            "INSERT INTO records VALUES('new','family',50,?)",
            (box.encrypt(rr.encoded(private)),),
        )
        for code, raw in cohort.items():
            owner = rr.PREFIX + code
            conn.execute(
                "INSERT INTO records VALUES(?,?,42,?)",
                (owner + ":1", owner, box.encrypt(rr.encoded(raw))),
            )

    evidence = tmp_path / "extra.json"
    evidence.write_bytes(rr.encoded(dict(attentionDiagnosis=[])))
    monkeypatch.setattr(rr, "SUPPLEMENT", rr.sha(evidence.read_bytes()))

    def run(action, signature=None):
        return rr.run(db, key, folder, action, signature, evidence=evidence)

    first = run("prepare")
    assert (first["model"], first["local"]) == (170, 1)
    dest = folder / "batch-01"
    inputs = json.loads((dest / "blind.json").read_bytes())
    assert "个人输入" not in str(inputs) and "2016" not in str(inputs["items"])
    assert all(x["四档"] == 2 and x["指数差"] == [21] for x in inputs["items"])
    with pytest.raises(FileExistsError):
        run("prepare")
    sample = dict(
        http=200,
        model=rr.MODEL,
        raw_response=dict(dict.fromkeys(WORDS, 0), delta=[21]),
        response={"delta": [21], "v": [0] * 6},
    )
    result = dict(meta=first["batches"][0], predictions=[sample] * 170)
    out = dest / "predictions.json"
    out.write_bytes(rr.encoded(result))
    check = run("check")
    approval = check["approval"]
    assert check["written"] == 0 and check["verified"] == 0
    with pytest.raises(ValueError):
        run("verify", approval)
    with pytest.raises(ValueError):
        run("apply", "0" * 64)
    out.write_bytes(
        rr.encoded(dict(result, predictions=[sample] * 169 + [dict(sample, http=500)]))
    )
    with pytest.raises(ValueError):
        run("apply", approval)
    out.write_bytes(rr.encoded(result))
    assert run("check") == check
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE records SET at=100 WHERE id='new'")
    with pytest.raises(ValueError):
        run("apply", approval)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE records SET at=50 WHERE id='new'")
    assert run("apply", approval)["written"] == 171
    assert run("verify", approval)["verified"] == 171
    assert run("apply", approval)["written"] == 0
    with sqlite3.connect(db) as conn:
        rows = rr.load(conn, box)
    assert rows["new"][2]["answers"] == private["answers"]
    assert "model" not in rows["new"][2]["result"]["steps"]
    assert "ai" not in rows[rr.PREFIX + "P001:1"][2]["answers"]
    assert rows[rr.PREFIX + "P001:1"][2]["result"]["steps"]["model"]["deltaMatch"]


def test_separate_report_preserves_family_input():
    a = form(focus=1, focusLife=1, write=3)
    r = dict(
        answers={k: v for k, v in a.items() if k not in ("ai", "accept")},
        result=Review(a).decide(),
        files=[],
        simulation={"original": {}},
    )
    prior = deepcopy(r)
    fields = rr.model_input(r, True, "fileid")
    assert fields[-1]["已核注意诊断"] == 1
    assert list(fields[-1])[-1] == "指数差"
    result = rr.evaluate(r, fields, dict(delta=[], v=[1, 0, 0, 0, 0, 0]), "hash")
    assert r == prior and result["answers"] == prior["answers"]
    assert result["result"]["steps"]["attentionSourceFile"] == "fileid"
    assert result["result"]["steps"]["explicitAttention"]


def test_negative_hyperactivity_cell_is_not_a_clinical_exclusion():
    from extract import select, preview_findings
    from rules import FLAGS

    s = "注意力不集中\n多动、冲动\n评估\nADHD（轻度）\n非多动症"
    assert FLAGS[0] not in preview_findings(s)
    assert FLAGS[0] not in select(s)["flags"]
    assert FLAGS[0] in select(s + "\n诊断：明确排除ADHD")["flags"]
