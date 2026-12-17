import io
import os
import tempfile
import uuid
import zipfile
from pathlib import Path

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from PIL import Image

import advice
from extract import preview_findings, select
from rules import FLAGS, ITEMS, OPT, W4, W5, classify, validate

tmp = tempfile.TemporaryDirectory()
d = Path(tmp.name)
(d / "key").write_bytes(Fernet.generate_key())
os.environ.update(
    PROFILE_DATA=str(d),
    PROFILE_KEY_FILE=str(d / "key"),
    PROFILE_ORIGIN="https://testserver",
    PROFILE_TEACHER_VERIFY_URL="http://127.0.0.1:8166/verify",
    PROFILE_TEACHER_VERIFY_TOKEN_FILE=str(d / "key"),
)
import app  # noqa: E402 - the temporary vault must be configured before import


def answer(**kw):
    a = {
        k: OPT[k][-1]
        for k in ["hand", "schoolType", "schoolLevel", "quiz", "attention"]
    }
    a.update(
        accept=True,
        ai=False,
        scores={k: 1 for k in ITEMS},
        detail={},
        math=OPT["grades"][2],
        chinese=OPT["grades"][4],
    )
    a["scores"].update(kw)
    validate(a)
    return a


def test_rules():
    a = answer(focus=8)
    assert classify(a)["types"] == ["ADHD"]
    assert classify(a, [dict(flags=[FLAGS[0]])])["types"] == []
    a["attention"] = "明确诊断"
    assert classify(answer())["types"] == []
    assert classify(a, [dict(flags=[FLAGS[1], FLAGS[2]])])["types"] == [
        "谱系",
        "读写障碍",
    ]
    assert classify(answer(logic=9, word=9, read=9, write=8))["types"] == [
        "2E",
        "读写障碍",
    ]
    a = answer(
        focus=8, calc=8, concept=9, word=9, express=10, listen=9, forget=8, write=9
    )
    a["math"] = a["chinese"] = OPT["grades"][1]
    assert classify(a)["types"] == ["边缘智力"]
    a["detail"]["forget"] = ["遗失物品"]
    assert "边缘智力" not in classify(a)["types"]
    a = answer(talk=9, negotiate=10)
    a["math"] = a["chinese"] = OPT["grades"][3]
    assert classify(a)["types"] == ["天赋"]
    a = answer(rigid=8, school=7, topic=8, focus=10)
    assert classify(a)["types"] == ["谱系"]
    a = answer(focus=9)
    w = [dict(complexity=9, detail=8, valid=True)]
    assert classify(a, [], w)["types"] == ["ADHD"]
    a.update(artTime=32, solo="独立完成")
    assert classify(a, [], w)["types"] == ["谱系"]
    a = answer(read=8, write=8, focus=7)
    assert classify(a)["types"] == ["读写障碍"]
    a = answer(focus=8, read=None, write=None)
    assert classify(a)["types"] == ["ADHD"]
    assert "读写较轻项减听说较重项" not in classify(a)["patterns"]


@pytest.mark.parametrize(
    "v,types",
    [
        ([110, 91, 100, 101], []),
        ([110, 90, 100, 101], ["2E"]),
        ([89, 84, 90, 90], ["边缘智力"]),
        ([90, 90, 90, 90], []),
        ([100, 79, 81, 82], ["2E"]),
        ([99, 79, 81, 82], ["2E", "边缘智力"]),
        ([85, 90, 88, 92, 90], ["边缘智力"]),
    ],
)
def test_wisc(v, types):
    a = answer(logic=10, word=10)
    assert (
        classify(a, [dict(indices=dict(zip(W4 if len(v) == 4 else W5, v)))])["types"]
        == types
    )


def test_report():
    text = "韦氏第五版\n言语理解 117\n工作记忆 91\n智商:132\n诊断：ADHD\n确诊：注意力障碍\n疑似ASD\n不排除ADHD\n未排除ADHD\n排除ADHD\n诊断：书写障碍\n诊断：ASD"
    assert select(text) == dict(
        indices={"言语理解": 117, "工作记忆": 91}, flags=sorted(FLAGS)
    )
    for s in [
        "不排除ADHD",
        "未排除ADHD",
        "待排ASD",
        "ASD可能",
        "诊断：ADHD",
        "诊断：注意力障碍",
        "未达到ADHD标准",
        "疑似书写障碍",
        "排除ASD",
        "诊断：非ASD",
        "家长诊断为ASD",
    ]:
        assert select(s)["flags"] == []
    assert select("诊断：非ADHD")["flags"] == [FLAGS[0]]
    assert select("言语理解 111")["indices"] == {}
    assert select("WISC-IV\n工作记忆\n92")["indices"] == {"工作记忆": 92}


def client():
    return TestClient(
        app.app,
        base_url="https://testserver",
        headers={"Origin": app.ORIGIN, "X-Profile": "1", "X-Profile-View": "roles-v1"},
    )


def post(c, k, json=None, code=200):
    x = c.post(app.API + k, json=json or {})
    assert x.status_code == code, (k, x.status_code, x.text[:100])
    return x.json()


def z(name, data):
    f = io.BytesIO()
    with zipfile.ZipFile(f, "w") as doc:
        doc.writestr(name, data)
    return f.getvalue()


def test_open_old_survey_survives_release():
    c = client()
    del c.headers["X-Profile-View"]
    post(c, "history", code=401)
    post(c, "enter", {"phone": "19900000997", "nickname": "跨版测试"})
    body = {"answers": answer(focus=8), "requestId": uuid.uuid4().hex}
    saved = post(c, "submit", body)
    assert post(c, "submit", body) == saved
    for op, data in [("history", {}), ("read", saved)]:
        err = post(c, op, data, 409)
        assert set(err) == {"detail"} and "刷新" in err["detail"]
        if op == "read":
            assert "已保存" in err["detail"] and "无需重复提交" in err["detail"]
    c.headers["X-Profile-View"] = "roles-v1"
    rows = post(c, "history")["rows"]
    assert [r["id"] for r in rows] == [saved["id"]]
    assert "roles" in rows[0] and "types" not in rows[0]
    record = post(c, "read", saved)
    assert record["answers"] == body["answers"] and "result" not in record


def test_full(monkeypatch):
    c = client()
    c2 = client()
    teacher = client()
    assert c.get(app.BASE + "assets/examples.json").status_code == 404
    assert (
        c.post(
            app.API + "enter", headers={"origin": "https://evil.test"}, json={}
        ).status_code
        == 403
    )
    post(c, "history", {}, 401)
    login = {"phone": "19900000001", "nickname": "虚构样例"}
    post(c, "enter", login)
    doc = z(
        "word/document.xml",
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        "<w:p><w:r><w:t>韦氏第四版</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>言语理解：118</w:t></w:r></w:p>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>加工速度</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>84</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
        "<w:p><w:r><w:t>诊断：ADHD</w:t></w:r></w:p></w:body></w:document>",
    )
    bundle = z("附录.docx", doc)

    def upload(file, name, code=200):
        r = c.post(
            app.API + "file",
            data={"kind": "report", "guardian": "true"},
            files={"file": (name, file)},
        )
        assert r.status_code == code, r.text[:80]
        return r.json()

    upload(z("../escape.docx", doc), "bad.zip", 422)
    upload(b"wrong", "bad.png", 422)
    f = upload(bundle, "test.zip")
    assert f["parts"][0]["indices"]["加工速度"] == 84
    key = f["id"]
    body = {
        "answers": answer(focus=8),
        "verified": [key + ":0"],
        "files": [key],
        "requestId": uuid.uuid4().hex,
    }
    i = post(c, "submit", body)["id"]
    assert post(c, "submit", body)["id"] == i
    parent_result = post(c, "read", dict(id=i))
    assert set(parent_result) == {"id", "at", "name", "answers", "files", "roles"}
    summary = post(c, "history")
    assert summary["latest"] == parent_result["roles"]
    assert summary["rows"][0]["roles"] == ["驯兽师"]
    assert set(summary["latest"][0]) == {"name", "theme", "scene", "story", "practice"}
    assert "types" not in post(c, "history")["rows"][0]
    assert all("parts" not in f for f in parent_result["files"])
    post(c, "qna", {"teacher": True}, 401)
    post(c2, "enter", login)
    assert not post(c2, "history")["rows"]
    post(c2, "read", dict(id=i), 404)
    post(c2, "read", dict(id=i, file=key), 404)
    token = post(c, "transfer")["url"].split("restore=")[1]
    post(c2, "enter", dict(**login, transfer=token))
    assert len(post(c2, "history")["rows"]) == 1
    post(c2, "enter", dict(**login, transfer=token), 403)
    post(c, "exit")
    post(c, "enter", login)
    assert post(c, "history")["rows"][0]["id"] == i
    assert b"19900000001" not in (d / "vault.sqlite").read_bytes()
    post(teacher, "teacher", {"login": "test"}, 403)
    teacher.cookies.set("pie_web_browser", "registered")
    data = dict(
        stuhub_teacher_id=15,
        epoch=1,
        active=True,
        blocked=False,
        is_employed=True,
        name="模拟教师",
    )

    def bridge(*args, **kwargs):
        assert kwargs["json"]["browser"] == "registered"
        return httpx.Response(
            200,
            json={"teacher": data},
            request=httpx.Request("POST", "http://localhost"),
        )

    monkeypatch.setattr(app.httpx, "post", bridge)
    post(teacher, "teacher", {"login": "mock@example.org"})
    search = dict(teacher=True, phone=login["phone"])
    assert len(post(teacher, "history", search)["rows"]) == 1
    teacher_result = post(teacher, "read", dict(search, id=i))["result"]
    assert teacher_result["qa"]
    assert "steps" not in parent_result
    assert len(teacher_result["steps"]["checks"]) == 6
    assert list(teacher_result["steps"]["support"]) == ["2E"]
    assert teacher_result["types"] == ["2E"] and teacher_result["evidence"]
    assert post(teacher, "qna") == advice.QA
    b = teacher.post(app.API + "read", json=dict(search, id=i, file=key))
    assert b.content == bundle
    post(teacher, "read", dict(search, id=i, phone="19900000002"), 404)
    today = dict(teacher=True, today=True)
    post(c, "history", today, 401)
    post(c, "history", {"today": True}, 403)
    post(c, "read", dict(id=i, file=key, preview=True), 403)
    post(teacher, "history", dict(today, phone=login["phone"]), 422)
    at = post(teacher, "read", dict(search, id=i))["at"]
    start = (at + 28800) // 86400 * 86400 - 28800
    with monkeypatch.context() as clock:
        clock.setattr(app, "shanghai_day", lambda: (start, start + 86400))
        with app.db() as conn:
            for rid, dt in (("first", 0), ("last", 86399), ("before", -1), ("after", 86400)):
                conn.execute("INSERT INTO records SELECT ?,owner,?,payload FROM records WHERE id=?",
                             (rid, start + dt, i))
        day = post(teacher, "history", today)
        subset = [r for r in day["rows"] if r["name"] == login["nickname"]]
        assert {r["id"] for r in subset} == {"first", i, "last"}
        assert [r["at"] for r in subset] == sorted((start, at, start + 86399), reverse=True)
        assert all(set(r) == {"at", "name", "types", "id"} for r in day["rows"])
        assert day["people"] == len({r["name"] for r in day["rows"]})
        assert post(teacher, "read", dict(today, id=i))["result"] == teacher_result
        for rid in ("before", "after"):
            post(teacher, "read", dict(today, id=rid), 404)
        page = post(teacher, "read", dict(today, id=i, file=key, preview=True))[0]
        assert page["page"] is None and "言语理解" in page["excerpt"]
        assert "明确诊断 ADHD" in page["flags"] and page["indices"]["加工速度"] == 84
        assert teacher.post(app.API + "read", json=dict(today, id=i, file=key)).content == bundle
        clock.setattr(app, "shanghai_day", lambda: (start + 86400, start + 172800))
        post(teacher, "read", dict(today, id=i), 404)
        post(teacher, "read", dict(today, id=i, file=key, preview=True), 404)
        assert post(teacher, "read", dict(search, id=i))["result"] == teacher_result
        with app.db() as conn:
            conn.execute("DELETE FROM records WHERE id IN ('first','last','before','after')")
    data["blocked"] = True
    post(teacher, "qna", code=403)
    post(teacher, "history", search, 403)
    post(teacher, "history", today, 403)
    data.update(blocked=False, epoch=2)
    post(teacher, "qna", code=403)
    post(teacher, "read", dict(search, id=i), 403)
    post(c, "remove", dict(id=i))
    assert not post(c2, "history")["rows"]


def test_art_and_zip():
    b = io.BytesIO()
    Image.new("RGB", (50, 40), "green").save(b, "PNG")
    assert app.process(b.getvalue(), "png", "art", False) == [{}]
    assert app.process(z("abc.png", b.getvalue()), "zip", "art", False) == [{}]


def test_model_input(monkeypatch):
    a = answer(read=9, write=8, focus=7)
    a.update(ai=True, med="保密", grade="保密", sex="保密", attention="明确诊断")
    r = classify(a)

    def mock(prompt, x):
        assert "保密" not in str(x) and "明确诊断" not in str(x)
        return {
            "types": r["types"],
            "qa": [x["问答"][0][0]],
            "focus": ["读题", "书写"],
            "plan": "请先口述。",
            "observe": "观察漏字次数。",
        }

    monkeypatch.setattr(advice, "chat", mock)
    advice.recommend(a, r, [], [])
    assert r.get("plan") == "请先口述。"
    r = classify(a)
    monkeypatch.setattr(advice, "chat", lambda *_: {"types": ["睡眠"]})
    advice.recommend(a, r, [], [])
    assert r["types"] == ["读写障碍"] and "plan" not in r


def test_mixed_conclusion_and_table():
    assert select("诊断：ASD、ADHD、书写障碍")["flags"] == sorted(FLAGS[1:])
    assert select("临床诊断：孤独症谱系障碍（ASD），多动症")["flags"] == [FLAGS[1]]
    assert select("诊断：未见多动症、书写障碍")["flags"] == []
    assert select("诊断：ADHD、疑似ASD")["flags"] == []
    assert select("报告结论：排除ADHD")["flags"] == [FLAGS[0]]
    assert select("诊断：注意缺陷多动障碍已排除")["flags"] == [FLAGS[0]]
    t = "WISC-IV\n指数 量表分总和 合成分数 百分等级 置信区间\n言语理解 39 118 82 109-125\n知觉推理 35 110 75 100-116\n工作记忆 20 99 49 91-105\n加工速度 16 88 24 78-97"
    assert select(t)["indices"] == dict(zip(W4, [118, 110, 99, 88]))
    assert not select(t.replace("合成分数", "未标明"))["indices"]
    assert not select("韦氏成人测验\n言语理解：132\n加工速度：89")["indices"]


def test_browser_session_replacement():
    c = client()
    old = c.post(
        app.API + "enter",
        json={"phone": "19900000007", "nickname": "测试一", "consent": True},
    )
    new = c.post(
        app.API + "enter",
        json={"phone": "19900000007", "nickname": "测试二", "consent": True},
    )
    assert old.headers["X-Profile-Context"] != new.headers["X-Profile-Context"]
    c.headers["X-Profile-Context"] = old.headers["X-Profile-Context"]
    post(c, "history", code=401)


def test_docx_header_and_score():
    rows = [
        ["指数", "量表分总和", "合成分数", "百分等级"],
        ["言语理解", "39", "118", "82"],
        ["加工速度", "15", "88", "21"],
    ]
    xml = '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p>韦氏第四版</w:p><w:tbl>'
    for row in rows:
        xml += (
            "<w:tr>"
            + "".join(
                f"<w:tc><w:p><w:r><w:t>{value}</w:t></w:r></w:p></w:tc>"
                for value in row
            )
            + "</w:tr>"
        )
    file = z("word/document.xml", xml + "</w:tbl></w:document>")
    out = app.process(file, "docx", "report", False)
    assert out[0]["indices"] == {"言语理解": 118, "加工速度": 88}


def test_advice_questions_and_safety(monkeypatch):
    a = answer(read=9, write=9, logic=9, word=8)
    a["ai"] = True
    for value in [["14"], ["不可用"], [], [-99]]:
        r = classify(a)
        res = dict(
            types=r["types"],
            focus=["听后处理", "数学总分"],
            qa=value,
            plan="把两道相近的题分成口答和笔答。",
            observe="看看在哪里停了下来。",
        )
        monkeypatch.setattr(advice, "chat", lambda *args, res=res: res)
        advice.recommend(a, r, [], [])
        assert {advice.QA[i]["for"][0] for i in r["qa"]} == set(r["types"])
        assert r["plan"] == res["plan"] and r["comparison"] == ["听后处理 1 分"]
        for k in ("plan", "observe"):
            r = classify(a)
            monkeypatch.setattr(
                advice,
                "chat",
                lambda *args, res=res, k=k: {**res, k: "这说明可以确诊。"},
            )
            advice.recommend(a, r, [], [])
            assert "plan" not in r


def test_qna_public_boundary():
    c = client()
    for name in ("qna_sources.json", "QNA.md", "build_qna.py"):
        assert c.get(app.BASE + "assets/" + name).status_code == 404
    assert c.get(app.BASE + "tools/qna_sources.json").status_code == 404
    for path in (
        "assets/qna.json",
        "static/qna.json",
        "qna.json",
        "assets/logo.svg",
        "QNA.md",
    ):
        assert c.get(app.BASE + path).status_code == 404
    post(c, "qna", code=401)
    assert not (app.ROOT / "static/qna.json").exists()


def test_entry_brand_and_motion():
    c = client()
    for route in ("", "teacher/"):
        markup = c.get(app.BASE + route).text
        assert "学习问题分型评测" in markup
        assert not any(
            text in markup for text in ("铁三角", "<footer", "logo.svg", "教学参考")
        )
    assert c.get(app.BASE + "assets/motion.js").status_code == 200
    assert c.get(app.BASE + "assets/map.svg").status_code == 200
    post(c, "enter", {"phone": "19900000009", "nickname": " "}, code=422)
    post(c, "enter", {"phone": "19900000009", "nickname": "样例"})
    post(c, "qna", code=401)
    with pytest.raises(ValueError):
        validate(dict(answer(), accept=False))


def test_teacher_login_help(monkeypatch):
    c = client()
    payload = {"login": "test@example.org"}
    assert post(c, "teacher", payload, 403)["detail"] == app.BROWSER_HELP
    c.cookies.set("pie_web_browser", "registered")
    cases = [
        (403, "browser_unregistered", 403, "学生库"),
        (403, "teacher_forbidden", 403, "核对姓名"),
        (409, "teacher_login_ambiguous", 409, "同名"),
        (409, "teacher_email_ambiguous", 409, "多个账号"),
        (401, "invalid_token", 503, "暂时不可用"),
        (404, "not_found", 503, "暂时不可用"),
        (503, "teacher_access_unavailable", 503, "暂时不可用"),
        (403, "unknown_denial", 503, "暂时不可用"),
    ]
    for http_code, error, public_code, message in cases:

        def denied(*args, **kwargs):
            return httpx.Response(http_code, json={"error": error})

        monkeypatch.setattr(app.httpx, "post", denied)
        result = post(c, "teacher", payload, public_code)
        assert message in result["detail"]
        assert error not in result["detail"]
        assert not c.cookies.get("lp_teacher")


def test_verified_local_teacher_and_revocation(monkeypatch):
    c = client()
    login = {"login": "lux"}
    local = dict(
        identity_source="pie_local",
        pie_teacher_id=str(uuid.uuid4()),
        name="lux",
        epoch=0,
        active=True,
        blocked=False,
        local_approved=True,
    )
    response = {"teacher": local}

    def verify(*args, **kwargs):
        assert kwargs["json"]["login"] == "lux"
        return httpx.Response(200, json=response)

    monkeypatch.setattr(app.httpx, "post", verify)
    assert post(c, "teacher", login, 403)["detail"] == app.LOCAL_BROWSER_HELP
    c.cookies.set("pie_web_browser", "approved-browser")
    login_reply = post(c, "teacher", login)
    assert login_reply["name"] == "lux" and login_reply["roleNames"]["2E"] == "驯兽师"
    assert app.teacher_subject("lux", local) == "local:pie:" + local["pie_teacher_id"]
    assert post(c, "qna") == advice.QA
    search = dict(teacher=True, phone="19900009998")
    assert not post(c, "history", search)["rows"]
    for change in [
        dict(active=False),
        dict(blocked=True),
        dict(local_approved=False),
        dict(epoch=1),
        dict(pie_teacher_id=str(uuid.uuid4())),
        dict(identity_source="other"),
        dict(name="another"),
    ]:
        response["teacher"] = {**local, **change}
        post(c, "qna", code=403)
        post(c, "history", search, 403)
    response["teacher"] = local
    c.cookies.set("pie_web_browser", "changed-browser")
    post(c, "history", search, 403)
    post(c, "exit", {"teacher": True})
    post(c, "qna", code=401)


def test_local_name_or_malformed_proof_insufficient():
    local = dict(
        identity_source="pie_local",
        pie_teacher_id=str(uuid.uuid4()),
        name="lux",
        epoch=0,
        active=True,
        blocked=False,
        local_approved=True,
    )
    for field in local:
        incomplete = local.copy()
        del incomplete[field]
        with pytest.raises(app.HTTPException):
            app.teacher_subject("lux", incomplete)
    for delta in [
        dict(epoch=-1),
        dict(epoch=True),
        dict(epoch="0"),
        dict(pie_teacher_id=4),
        dict(pie_teacher_id="lux"),
        dict(pie_teacher_id=str(uuid.UUID(int=0))),
        dict(pie_teacher_id="AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA"),
        dict(local_approved=1),
        dict(is_employed=True),
        dict(stuhub_teacher_id=100),
        dict(stuhub_teacher_id=100, is_employed=True, identity_source="other"),
    ]:
        with pytest.raises(app.HTTPException):
            app.teacher_subject("lux", {**local, **delta})
    with pytest.raises(app.HTTPException):
        app.teacher_subject("other", local)


@pytest.fixture
def demo_pack(tmp_path, monkeypatch):
    """Synthetic only. Never read the credential-bearing release file here."""
    import base64
    import json

    rows = []
    path = tmp_path / "profiles.json"
    for i in range(12):
        a = answer(**{k: None for k in ITEMS if k not in app.LEGACY_ITEMS})
        if i:
            a["scores"].update(focus=5 if i % 2 else 0, read=8, write=8)
        legacy = {k: a["scores"][k] for k in app.LEGACY_ITEMS}
        computed = classify(a)
        label = (computed["types"] or ["待补充观察"])[0]
        files = [
            dict(id=f"{i}-{kind}", name=kind+".png", kind=kind, size=2)
            for kind in ("report", "art")
        ]
        files[0].update(parts=[], teacherOnly=True)
        if i == 0:
            files.pop(0)
        rows.append(
            dict(
                phone=str(10000000001 + i),
                nickname=f"测试{i}-abcdefghijkl",
                teacherOriginal=dict(registered="2016-01-19", original="2016-02-09"),
                group=label,
                record=dict(
                    id=f"record-{i}",
                    name=f"测试{i}",
                    at=1,
                    answers=a,
                    result=dict(**computed, qa=[1]),
                    origin=dict(legacy=legacy, fields=["math"]),
                    verifiedReports=[],
                    works=[],
                    files=files,
                ),
                attachments={
                    f["id"]: base64.b64encode(bytes([i, j])).decode()
                    for j, f in enumerate(files)
                },
            )
        )
    path.write_text(json.dumps(rows))
    monkeypatch.setenv("PROFILE_EXAMPLES", str(path))

    # Separate buckets from other tests without disabling per-client limits.
    def fresh():
        c = client()
        c.headers["x-profile-ip"] = str(uuid.uuid4())
        return c

    return rows, fresh, path


def test_demonstration_logins_and_material_isolation(demo_pack):
    rows, fresh, _ = demo_pack

    def counts():
        with app.db() as c:
            return [
                c.execute(f"SELECT count(*) FROM {k}").fetchone()[0]
                for k in ("owners", "devices", "transfers", "records", "docs")
            ]

    before = counts()
    for i, r in enumerate(rows):
        c = fresh()
        no = r["phone"]
        d = dict(demo=True, id=r["record"]["id"])
        post(c, "enter", dict(phone=no, nickname="错误"), 403)
        post(c, "history", dict(demo=True), 401)
        for k in ("examples", "qna"):
            post(c, k, code=401)
        login = dict(phone=no, nickname=r["nickname"])
        post(c, "enter", dict(login, transfer="unused"), 403)
        assert post(c, "enter", login)["demo"]
        assert c.cookies.get("lp_parent") is None
        assert len(post(c, "history", dict(demo=True))["rows"]) == 1
        del c.headers["X-Profile-View"]
        assert "刷新" in post(c, "history", dict(demo=True), 409)["detail"]
        assert "刷新" in post(c, "read", d, 409)["detail"]
        c.headers["X-Profile-View"] = "roles-v1"
        unlocked = post(c, "read", d)
        assert set(unlocked) == {
            "id",
            "at",
            "name",
            "answers",
            "files",
            "origin",
            "demo",
            "roles",
        }
        assert "types" not in post(c, "history", dict(demo=True))["rows"][0]
        assert not any("parts" in f for f in unlocked["files"])
        assert len(unlocked["answers"]["scores"]) == 25
        assert post(c, "history", dict(demo=True))["latest"] == unlocked["roles"]
        assert [f["kind"] for f in unlocked["files"]] == ["art"]
        for j, f in enumerate(r["record"]["files"]):
            if f.get("teacherOnly"):
                post(c, "read", dict(d, file=f["id"]), 404)
                continue
            response = c.post(app.API + "read", json=dict(d, file=f["id"]))
            assert response.status_code == 200 and response.content == bytes([i, j])
            assert "no-store" in response.headers["cache-control"]
        other = rows[(i + 1) % 12]
        post(c, "read", dict(d, id=other["record"]["id"], phone=other["phone"]), 404)
        post(c, "read", dict(d, file=other["record"]["files"][0]["id"]), 404)
        post(c, "read", dict(d, teacher=True, phone=no), 401)
        for op in ("remove", "submit", "transfer", "discard", "examples", "qna"):
            post(c, op, d, 401)
        other_browser = fresh()
        post(other_browser, "enter", login)
        assert post(other_browser, "read", d) == unlocked
        post(c, "exit", dict(demo=True))
        post(c, "read", d, 401)
    assert counts() == before


def test_demo_teacher_verification_and_projection(demo_pack, monkeypatch):
    rows, fresh, _ = demo_pack
    t = fresh()
    t.cookies.set("pie_web_browser", "registered")
    data = dict(
        stuhub_teacher_id=8,
        epoch=1,
        active=True,
        blocked=False,
        is_employed=True,
        name="老师",
    )
    monkeypatch.setattr(
        app.httpx,
        "post",
        lambda *args, **kw: httpx.Response(200, json={"teacher": data}),
    )
    post(t, "teacher", dict(login="老师"))
    directory = post(t, "examples")
    assert len(directory) == 12 and all(
        set(r) == {"name", "phone", "nickname", "id", "count", "group", "types"}
        for r in directory
    )
    for i, r in enumerate(directory):
        q = dict(teacher=True, phone=r["phone"])
        assert post(t, "history", q)["rows"][0]["id"] == r["id"]
        assert (
            post(t, "read", dict(q, id=r["id"]))["teacherOriginal"]
            == rows[i]["teacherOriginal"]
        )
        assert (
            post(t, "read", dict(q, id=r["id"]))["answers"]
            == rows[i]["record"]["answers"]
        )
        post(t, "read", dict(q, id=directory[i - 1]["id"]), 404)
    data["epoch"] = 2
    post(t, "examples", code=403)
    post(t, "history", q, 403)
    post(t, "read", dict(q, id=r["id"], file="11-art"), 403)
    for path in (
        "assets/profiles.json",
        "assets/examples.json",
        "data/demos/profiles.json",
        "profiles.json",
    ):
        assert t.get(app.BASE + path).status_code == 404


def test_demo_account_switch_and_invalid_pack(demo_pack):
    rows, fresh, path = demo_pack
    c = fresh()
    post(c, "enter", dict(phone="10000000013", nickname="test"), 422)
    post(c, "enter", dict(phone="19900000009", nickname="真实流程测试"))
    family = c.cookies["lp_parent"]
    for i in range(2):
        login = {k: rows[i][k] for k in ("phone", "nickname")}
        resp = c.post(app.API + "enter", json=login)
        assert resp.status_code == 200
        if i == 0:
            old = resp.headers["x-profile-context"]
    c.headers["x-profile-context"] = old
    post(c, "read", dict(id="record-0", demo=True), 401)
    post(c, "exit", dict(demo=True), 401)
    del c.headers["x-profile-context"]
    assert post(c, "read", dict(id="record-1", demo=True))["demo"]
    assert family == c.cookies["lp_parent"]
    assert not post(c, "history")["rows"]
    path.write_text('[{"group":"legacy"}]')
    post(c, "enter", login, 503)
    post(c, "read", dict(id="record-1", demo=True), 503)
    assert not post(c, "history")["rows"]


@pytest.mark.parametrize(
    "change", ["score", "new", "target", "legacy", "detail", "report"]
)
def test_demo_replay_rejects_altered_records(demo_pack, change):
    import copy

    rec = copy.deepcopy(demo_pack[0][1]["record"])
    assert app.check_replay(rec) == ["读写障碍"]
    if change == "score":
        rec["answers"]["scores"]["mood"] = 2
    elif change == "new":
        rec["answers"]["scores"]["logic"] = 9
    elif change == "target":
        rec["result"]["types"] = ["天赋"]
    elif change == "legacy":
        rec["origin"]["legacy"]["focus"] = 0
    elif change == "detail":
        rec["result"]["patterns"] = {}
    else:
        rec["verifiedReports"] = [{"indices": {"加工速度": 70}}]
    with pytest.raises(ValueError):
        app.check_replay(rec)


def test_offline_replay():
    from tools.assess_profiles import replay

    row = {"key": "blind", "answers": answer(focus=6)}
    assert replay([row])[0]["result"] == classify(row["answers"])
    for bad in [[row, row], [dict(row, target=["ADHD"])], []]:
        with pytest.raises(ValueError):
            replay(bad)


def test_unconfirmed_report_never_reaches_evidence_or_model(monkeypatch):
    # A 90 misread as a 70 could manufacture a twenty-point difference.
    c = client()
    post(c, "enter", {"phone": "19900000071", "nickname": "合成报告复核"})
    doc = z(
        "word/document.xml",
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        "<w:p><w:r><w:t>WISC-IV</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>言语理解：90</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>加工速度：70</w:t></w:r></w:p>"
        "</w:body></w:document>",
    )
    upload = c.post(
        app.API + "file",
        data={"kind": "report", "guardian": "true"},
        files={"file": ("test.docx", doc)},
    )
    assert upload.status_code == 200
    f = upload.json()
    assert f["parts"][0]["indices"] == {"言语理解": 90, "加工速度": 70}
    calls = []

    def fake_chat(prompt, data):
        calls.append(data)
        if prompt == advice.EVIDENCE:
            return {
                "delta": [],
                "注意": 1,
                "边缘": 0,
                "谱系": 0,
                "读写": 0,
                "天赋": 0,
                "2E": 0,
            }
        return {}

    monkeypatch.setattr(advice, "chat", fake_chat)
    body = {
        "answers": {**answer(focus=8), "ai": True},
        "files": [f["id"]],
        "verified": [],
        "requestId": uuid.uuid4().hex,
    }
    entry = post(c, "submit", body)
    record = post(c, "read", {"id": entry["id"]})
    assert "result" not in record and "verifiedReports" not in record
    with app.db() as con:
        saved = app.unseal(
            con.execute(
                "SELECT payload FROM records WHERE id=?", (entry["id"],)
            ).fetchone()[0]
        )
    assert saved["verifiedReports"] == []
    assert saved["result"]["types"] == ["ADHD"]
    assert any("未确认" in message for message in saved["result"]["flags"])
    assert len(calls) == 2 and calls[0]["指数差"] == []
    assert all("韦氏" not in data for data in calls)
    post(c, "remove", {"id": entry["id"]})

def test_teacher_report_findings_separate_from_classification():
    assert set(preview_findings("临床诊断：ASD、ADHD")) == {FLAGS[1], "明确诊断 ADHD"}
    assert preview_findings("临床诊断：排除ADHD") == [FLAGS[0]]
    assert preview_findings("诊断：1、注意缺陷与多动障碍") == ["明确诊断 ADHD"]
    for text in ("诊断：疑似ASD", "家长转述：ADHD", "诊断：ADHD待查", "家族史：ADHD"):
        assert not preview_findings(text)
    assert not select("诊断：ADHD")["flags"]
