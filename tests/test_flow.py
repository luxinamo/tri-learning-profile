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
    PROFILE_TEACHER_LOGIN_URL="",
    PROFILE_TEACHER_VERIFY_URL="http://127.0.0.1:8166/verify",
    PROFILE_TEACHER_VERIFY_TOKEN_FILE=str(d / "key"),
)
import app  # noqa: E402 - the temporary vault must be configured before import


app.initialize()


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
    assert classify(a, [], w)["types"] == ["谱系"]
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
        client=("127.0.0.1", 50000),
        headers={"Origin": app.ORIGIN, "X-Profile": "1", "X-Profile-View": "roles-v1"},
    )


def teacher_reply(t):
    local = "pie_teacher_id" in t
    return dict(
        schema_version=1, teacher=t,
        principal=dict(
            source="pie_local" if local else "stuhub",
            subject="local:pie:" + t["pie_teacher_id"] if local else f"stuhub:{t['stuhub_teacher_id']}",
            name=t["name"], epoch=t["epoch"], eligible=True, browser_verified=True,
        ),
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
    assert set(parent_result) == {"id", "at", "name", "answers", "files", "roles", "parentCta"}
    summary = post(c, "history")
    assert summary["latest"] == parent_result["roles"]
    assert summary["parentCta"] == parent_result["parentCta"]
    assert summary["rows"][0]["roles"] == ["2E（双重特殊）"]
    assert set(summary["latest"][0]) == {"name", "theme", "scene", "story", "practice"}
    assert "types" not in post(c, "history")["rows"][0]
    assert all("parts" not in f for f in parent_result["files"])
    post(c, "speeches", {"teacher": True}, 401)
    post(c, "qna", {"teacher": True}, 404)
    post(c2, "enter", login)
    assert post(c2, "history") == summary
    remote = post(c2, "read", dict(id=i))
    assert remote["scaleOnly"] and remote["roles"] == summary["latest"]
    assert remote["answers"]["scores"] == body["answers"]["scores"]
    assert set(remote["answers"]) <= {"scores", "detail", "scale"}
    assert not remote["files"] and "result" not in remote
    post(c2, "remove", dict(id=i), 404)
    post(c2, "read", dict(id=i, file=key), 404)
    post(c, "transfer", {}, 404)
    post(c2, "enter", dict(login, nickname="另一个孩子"))
    assert not post(c2, "history")["rows"]
    post(c2, "read", dict(id=i), 404)
    post(c2, "enter", login)
    post(c, "exit")
    post(c, "enter", login)
    assert post(c, "history")["rows"][0]["id"] == i
    with app.db() as con:
        number = login["phone"]
        assert app.unseal(con.execute("SELECT number FROM contacts WHERE lookup=?", (app.phone(number),)).fetchone()[0]) == number
        for table in ("owners", "records", "events", "sessions", "limits", "devices"):
            assert all(number not in str(tuple(r)) for r in con.execute(f"SELECT * FROM {table}"))
    post(teacher, "teacher", {"login": "test"}, 403)
    teacher.cookies.set("pie_web_browser", "a" * 43)
    data = dict(
        stuhub_teacher_id=15,
        epoch=1,
        active=True,
        blocked=False,
        is_employed=True,
        name="模拟教师",
    )

    def bridge(*args, **kwargs):
        assert kwargs["json"]["browser"] == "a" * 43
        return httpx.Response(
            200,
            json=teacher_reply(data),
            request=httpx.Request("POST", "http://localhost"),
        )

    monkeypatch.setattr(app.httpx, "post", bridge)
    post(teacher, "teacher", {"login": "mock@example.org"})
    search = dict(teacher=True, phone=login["phone"])
    assert [r["phone"] for r in post(teacher, "history", search)["rows"]] == [login["phone"]]
    teacher_result = post(teacher, "read", dict(search, id=i))["result"]
    family = dict(search, id=i, familyPreview=True)
    assert post(teacher, "read", family) == dict(parent_result, familyPreview=True)
    assert teacher.post(app.API + "read", json=dict(family, file=key)).content == bundle
    post(teacher, "read", dict(family, phone="19900000002"), 404)
    post(c, "read", dict(id=i, familyPreview=True), 403)
    post(c, "read", family, 401)
    assert "qa" not in teacher_result and "qaVersion" not in teacher_result
    assert "steps" not in parent_result
    assert len(teacher_result["steps"]["checks"]) == 6
    assert list(teacher_result["steps"]["support"]) == ["2E"]
    assert teacher_result["types"] == ["2E"] and teacher_result["evidence"]
    catalog = post(teacher, "speeches")
    assert catalog["entries"] and catalog["canonicalCount"] >= 500
    assert post(teacher, "qna", code=404) or True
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
        assert all(r["phone"] == login["phone"] for r in subset)
        assert all(set(r) == {"at", "name", "phone", "types", "id", "dob", "grade", "schoolType", "diagnosis", "iq", "diagnoses", "hasReports"} for r in day["rows"])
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
    post(teacher, "speeches", code=403)
    post(teacher, "history", search, 403)
    post(teacher, "history", today, 403)
    data.update(blocked=False, epoch=2)
    post(teacher, "speeches", code=403)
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
        assert "问答" not in x and "qa" not in prompt
        return {
            "types": r["types"],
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
        assert "qa" not in r and "qaVersion" not in r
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


def test_speech_library_public_boundary():
    c = client()
    for name in ("qna_sources.json", "QNA.md", "build_qna.py", "entries.json", "tags.json", "type_scripts.json", "speech_audit.json"):
        assert c.get(app.BASE + "assets/" + name).status_code == 404
    assert c.get(app.BASE + "tools/speech_audit.json").status_code == 404
    assert c.get(app.BASE + "tools/build_speech_library.py").status_code == 404
    for path in (
        "assets/qna.json",
        "static/qna.json",
        "qna.json",
        "assets/logo.svg",
        "QNA.md",
        "speech_library/entries.json",
        "speech_library/tags.json",
        "speech_library/type_scripts.json",
    ):
        assert c.get(app.BASE + path).status_code == 404
    post(c, "qna", code=404)
    post(c, "speeches", code=401)
    post(c, "speech-vote", {"paraId": "C002:0", "vote": 1}, code=401)
    post(c, "script", {"teacher": True, "id": "missing"}, code=401)
    assert not (app.ROOT / "static/qna.json").exists()
    assert not (app.ROOT / "qna.json").exists()
    assert not (app.ROOT / "QNA.md").exists()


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
    post(c, "speeches", code=401)
    post(c, "speech-vote", {"paraId": "C002:0", "vote": 1}, code=401)
    with pytest.raises(ValueError):
        validate(dict(answer(), accept=False))


@pytest.fixture
def teacher_service(monkeypatch, tmp_path):
    login_url = "http://127.0.0.1:8121/v1/teacher-login"
    verify_url = os.environ["PROFILE_TEACHER_VERIFY_URL"]
    (tmp_path / "teacher-login").write_text("synthetic-login")
    monkeypatch.setenv("PROFILE_TEACHER_LOGIN_URL", login_url)
    monkeypatch.delenv("PROFILE_TEACHER_LOGIN_TOKEN_FILE", raising=False)
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    reply = teacher_reply(dict(
        stuhub_teacher_id=15, name="合成教师", epoch=1, active=True,
        blocked=False, is_employed=True,
    ))
    calls = []

    def bridge(url, **kwargs):
        assert url in (login_url, verify_url)
        enrolling = url == login_url
        secret = "synthetic-login" if enrolling else (d / "key").read_text()
        assert kwargs["headers"]["Authorization"] == "Bearer " + secret
        assert kwargs["trust_env"] is False
        calls.append(("login" if enrolling else "verify", kwargs["json"]))
        return httpx.Response(200, json=reply)

    monkeypatch.setattr(app.httpx, "post", bridge)
    c = client()
    c.headers["X-Profile-IP"] = "192.0.2.123"
    return c, calls, reply


def test_teacher_can_start_at_assessment_site(teacher_service):
    c, calls, reply = teacher_service
    c.get(app.BASE)
    assert not c.cookies.get(app.BROWSER_COOKIE)
    entry = c.get(app.BASE + "teacher/")
    cookie = entry.headers["set-cookie"]
    assert all(v in cookie for v in ("HttpOnly", "Secure", "SameSite=strict", "Path=/;"))
    browser = c.cookies[app.BROWSER_COOKIE]
    assert len(browser) == 43
    assert "set-cookie" not in c.get(app.BASE + "teacher/").headers
    post(c, "guide", code=401)
    assert not calls
    name = "Teacher+1@example.test"
    request = {"login": name, "browser": browser}
    result = post(c, "teacher", {"login": "  " + name + " ", "browser": "fake", "role": "admin"})
    assert result["name"] == "合成教师" and browser not in str(result)
    post(c, "guide")
    post(c, "history", {"teacher": True, "recent": True})
    assert calls == [("login", request), ("verify", request), ("verify", request)]
    reply["teacher"]["epoch"] = reply["principal"]["epoch"] = 2
    post(c, "speeches", code=403)
    reply["teacher"]["epoch"] = reply["principal"]["epoch"] = 1
    reply["teacher"]["stuhub_teacher_id"] = 16
    reply["principal"]["subject"] = "stuhub:16"
    post(c, "guide", code=403)
    assert all(k == "verify" for k, _ in calls[1:])


def test_teacher_login_waits_for_browser_cookie(teacher_service):
    c, calls, _ = teacher_service
    c.get(app.BASE + "teacher/", headers={"Sec-Fetch-Site": "cross-site"})
    assert not c.cookies.get(app.BROWSER_COOKIE)
    data = {"login": "合成教师"}
    assert c.post(app.API + "teacher", json=data, headers={"Origin":"https://example.net"}).status_code == 403
    assert not calls and not c.cookies.get(app.BROWSER_COOKIE)
    for _ in range(2):
        c.cookies.clear()
        r = post(c, "teacher", data, 428)
        assert "Cookie" in r["detail"] and not c.cookies.get("lp_teacher")
    assert not calls
    post(c, "teacher", data)
    assert len(calls) == 1
    assert calls[0] == ("login", dict(data, browser=c.cookies[app.BROWSER_COOKIE]))
    c.cookies.delete(app.BROWSER_COOKIE)
    post(c, "guide", code=403)
    assert len(calls) == 1


@pytest.mark.parametrize("change", [
    {"subject": "stuhub:16"}, {"source": "pie_local"}, {"browser_verified": False},
    {"eligible": 1}, {"name": "另一位"}, {"epoch": True}, {"epoch": 2},
])
def test_login_rejects_unverified_or_mismatched_principal(teacher_service, change):
    c, calls, reply = teacher_service
    reply["principal"].update(change)
    c.get(app.BASE + "teacher/")
    post(c, "teacher", {"login": "合成教师"}, 503)
    assert not c.cookies.get("lp_teacher") and len(calls) == 1


def test_teacher_login_service_outage_no_fallback(teacher_service, monkeypatch):
    c, _, _ = teacher_service
    c.get(app.BASE + "teacher/")
    requests = []

    def unavailable(url, **kwargs):
        requests.append(url)
        raise httpx.TimeoutException("connect")

    monkeypatch.setattr(app.httpx, "post", unavailable)
    post(c, "teacher", {"login": "合成教师"}, 503)
    assert requests == [os.environ["PROFILE_TEACHER_LOGIN_URL"]]
    assert not c.cookies.get("lp_teacher")


def test_teacher_login_uses_service_decision_only(teacher_service, monkeypatch):
    c, _, _ = teacher_service
    c.get(app.BASE + "teacher/")
    url = os.environ["PROFILE_TEACHER_LOGIN_URL"]
    seen = []
    for name, status, error, text in (
        ("合成教师", 409, "teacher_login_ambiguous", "登记邮箱"),
        ("local@example.test", 403, "teacher_forbidden", "核对姓名"),
        ("lux", 403, "browser_unregistered", "原来登录过"),
        ("合成教师", 403, "browser_limit", "上限"),
    ):
        def denial(endpoint, **kwargs):
            seen.append(endpoint)
            return httpx.Response(status, json={"error": error})

        monkeypatch.setattr(app.httpx, "post", denial)
        detail = post(c, "teacher", {"login": name}, status)["detail"]
        assert text in detail and "学生库" not in detail
        assert not c.cookies.get("lp_teacher")
    assert seen == [url] * 4


def test_teacher_login_help(monkeypatch):
    c = client()
    payload = {"login": "test@example.org"}
    assert post(c, "teacher", payload, 403)["detail"] == app.BROWSER_HELP
    c.cookies.set("pie_web_browser", "b" * 43)
    cases = [
        (403, "browser_unregistered", 403, "浏览器未通过验证"),
        (403, "browser_limit", 403, "浏览器数量已达上限"),
        (403, "teacher_login_inactive", 403, "评测权限"),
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
        assert "学生库" not in result["detail"]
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
    response = teacher_reply(local)

    def verify(*args, **kwargs):
        assert kwargs["json"]["login"] == "lux"
        return httpx.Response(200, json=response)

    monkeypatch.setattr(app.httpx, "post", verify)
    assert post(c, "teacher", login, 403)["detail"] == app.LOCAL_BROWSER_HELP
    c.cookies.set("pie_web_browser", "c" * 43)
    login_reply = post(c, "teacher", login)
    assert login_reply["name"] == "lux" and login_reply["roleNames"]["2E"] == "2E（双重特殊）"
    assert login_reply["roleNames"] == {
        "ADHD": "注意力障碍",
        "谱系": "规则依赖",
        "2E": "2E（双重特殊）",
        "边缘智力": "迁移性障碍",
        "读写障碍": "语言性学习障碍",
        "天赋": "早慧",
    }
    assert app.teacher_subject("lux", local) == "local:pie:" + local["pie_teacher_id"]
    assert post(c, "speeches")["entries"]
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
        response = teacher_reply({**local, **change})
        post(c, "speeches", code=403)
        post(c, "history", search, 403)
    response = teacher_reply(local)
    c.cookies.set("pie_web_browser", "d" * 43)
    post(c, "history", search, 403)
    post(c, "exit", {"teacher": True})
    post(c, "speeches", code=401)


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


def test_retired_demo_numbers_and_directory(monkeypatch):
    c = client()
    c.headers["X-Profile-IP"] = "retired-accounts"
    post(c, "examples", code=404)
    for route in ("assets/examples.json", "data/demos/profiles.json", "examples.json"):
        assert c.get(app.BASE + route).status_code == 404
    monkeypatch.setattr(
        app,
        "verify_teacher",
        lambda req, login: ("test", dict(name=login, login=login, browser="test", epoch=1)),
    )
    post(c, "teacher", {"login": "老师"})
    post(c, "examples", code=404)
    with app.db() as db:
        before = db.execute("SELECT COUNT(*) FROM owners").fetchone()[0]
    numbers = [f"100000000{i:02}" for i in range(1, 13)]
    for phone in [*numbers, "100-0000 0001"]:
        post(c, "enter", dict(phone=phone, nickname="孩子"), 422)
        post(c, "history", dict(phone=phone, teacher=True), 422)
    assert not c.cookies.get("lp_parent") and not c.cookies.get("lp_demo")
    with app.db() as db:
        assert db.execute("SELECT COUNT(*) FROM owners").fetchone()[0] == before
    assert "rows" in post(c, "history", dict(teacher=True, today=True))
    assert post(c, "speeches")["entries"]


def test_retired_tabs_cannot_use_or_logout_family_session():
    c = client()
    post(c, "enter", dict(phone="19900000985", nickname="测试孩子"))
    saved = post(c, "submit", dict(answers=answer(), requestId=uuid.uuid4().hex))
    c.cookies.set("lp_demo", "obsolete", domain="testserver.local", path=app.BASE)
    for op in ("history", "read", "exit"):
        post(c, op, dict(demo=True, id=saved["id"]), 410)
    assert not c.cookies.get("lp_demo")
    assert post(c, "history", dict(demo=False))["rows"][0]["id"] == saved["id"]
    assert post(c, "read", dict(saved, demo=False))["answers"] == answer()
    post(c, "remove", saved)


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
        assert prompt == advice.PROMPT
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
    assert calls == []
    assert all("韦氏" not in data for data in calls)
    post(c, "remove", {"id": entry["id"]})

def test_teacher_report_findings_separate_from_classification():
    assert set(preview_findings("临床诊断：ASD、ADHD")) == {FLAGS[1], "明确诊断 ADHD"}
    assert preview_findings("临床诊断：排除ADHD") == [FLAGS[0]]
    assert preview_findings("诊断：1、注意缺陷与多动障碍") == ["明确诊断 ADHD"]
    for text in ("诊断：疑似ASD", "家长转述：ADHD", "诊断：ADHD待查", "家族史：ADHD"):
        assert not preview_findings(text)
    assert not select("诊断：ADHD")["flags"]


def test_device_scope_for_current_and_legacy_records():
    a, b = client(), client()
    account = dict(phone="19900000772", nickname="小新Ａ")
    post(a, "enter", account)
    post(b, "enter", dict(account, nickname=" 小新a "))
    body = dict(answers=answer(focus=7), requestId=uuid.uuid4().hex)
    first = post(a, "submit", body)
    with app.db() as db:
        row = db.execute("SELECT owner,payload FROM records WHERE id=?", (first["id"],)).fetchone()
        payload = app.unseal(row["payload"])
        payload.pop("_origin")
        db.execute("UPDATE records SET payload=? WHERE id=?", (app.seal(payload), first["id"]))
        assert db.execute("SELECT COUNT(*) FROM owners WHERE phone=?",
                          (app.phone(account["phone"]),)).fetchone()[0] == 1
    second = post(b, "submit", dict(body, requestId=uuid.uuid4().hex))
    for local, foreign, record in [(a,b,first), (b,a,second)]:
        assert len(post(local,"history")["rows"]) == 2
        assert post(local,"read",record)["answers"] == body["answers"]
        assert post(foreign,"read",record)["scaleOnly"]
        post(foreign,"remove",record,404)
    post(a,"remove",first)
    post(b,"remove",second)
    post(b,"exit")
    post(b,"history",{},401)


def test_rate_by_phone_across_addresses():
    c = client()
    for i in range(13):
        c.headers["X-Profile-IP"] = f"192.0.2.{i+1}"
        post(c,"enter",dict(phone="19900000774",nickname="模拟"+str(i)),429 if i==12 else 200)


def test_no_obsolete_home_panel():
    script = (app.ROOT / "static/app.js").read_text()
    for word in ("退出并移除此设备", "更换设备", "一次性链接", "演示用户", "restore=", "api('transfer')"):
        assert word not in script


def current_form():
    from rules import CURRENT

    a = answer()
    a.pop("ai")
    a.update(
        scale="four-v2",
        scores=dict.fromkeys(CURRENT, 1),
        goals=OPT["goals"][:1],
        sources=[OPT["sources"][-1]],
        dob=f"{app.date.today().year - 10}-01-01",
        sex="女",
        grade="四年级",
        minutes=120,
    )
    return a


def test_current_choices_and_evidence():
    from rules import analysis_fields
    from strategy import packet, render_prompt, PROMPT

    a = current_form()
    assert len(a["scores"]) == 21
    for key in ["sex", "grade", "dob", "minutes", "goals", "sources", "accept"]:
        with pytest.raises(ValueError):
            validate({k: v for k, v in a.items() if k != key})
    for bad in [
        dict(goals=OPT["goals"][:3]),
        dict(sources=OPT["sources"]),
        dict(goals=[]),
        dict(ai=True),
    ]:
        with pytest.raises(ValueError):
            validate(dict(a, **bad))
    for bad in [
        dict(sex="888"),
        dict(grade="55555"),
        dict(grade="高一"),
        dict(minutes=33333),
        dict(minutes=90),
        dict(hours=1),
        dict(dob=f"{app.date.today().year}-01-01"),
    ]:
        with pytest.raises(ValueError):
            app.check_identity(dict(a, **bad))
    for h in range(1, 7):
        app.check_identity(dict(a, minutes=h * 60))
    for k in ["start", "focus", "finish", "logic"]:
        a["scores"][k] = 4
        with pytest.raises(ValueError):
            validate(a)
        a["detail"][k] = ["生活任务"] if k != "logic" else ["数独"]
    a["goals"] = OPT["goals"][:2]
    a["detail"]["finish"].append("学习任务")
    validate(a)
    fields = analysis_fields(a)
    assert fields["scores"]["focus"] is None and fields["scores"]["focusLife"] == 4
    assert fields["scores"]["finish"] == fields["scores"]["finishLife"] == 4
    assert len(a["scores"]) == 21
    result = classify(a)
    assert not any("减生活" in k for k in result["patterns"])
    assert result["steps"]["explicitAttention"]
    m = packet(a)
    assert m["分心"] == 4 and m["勾选分心"] == ["生活任务"]
    assert not {"学习分心", "生活分心", "协商玩法"} & set(m)
    assert m["勾选收尾"] == ["学习任务", "生活任务"]
    assert "协商" not in render_prompt(PROMPT, m)
    a["scores"]["negotiate"] = 3
    with pytest.raises(ValueError):
        validate(a)


def test_recent_list_and_same_scope(monkeypatch, tmp_path):
    with app.db() as src, app.sqlite3.connect(tmp_path / "vault.sqlite") as dest:
        src.backup(dest)
    monkeypatch.setattr(app, "HOME", tmp_path)
    monkeypatch.setattr(
        app,
        "verify_teacher",
        lambda req, login: (
            "staff",
            dict(login=login, name=login, epoch=1, browser="test"),
        ),
    )
    day, end = app.shanghai_day()
    with app.db() as c:
        c.execute("delete from records")
        c.execute(
            "insert into owners values(?,?,?,?)",
            ("survey-v5:P001", "a", "b", app.seal("P001")),
        )
    t = client()
    post(t, "teacher", dict(login="测试教师"))
    q = dict(teacher=True, recent=True)
    assert post(t, "history", q)["rows"] == []
    post(client(), "history", q, 401)
    post(t, "history", dict(q, phone="19900000001"), 422)
    pay = app.seal(dict(result={"types": ["2E"]}, simulation={"example": 1}))
    for count in (0, 170, 199, 200, 201, 350):
        with app.db() as c:
            c.execute("delete from records")
            c.executemany(
                "insert into records values (?,?,?,?)",
                [
                    (str(i), "survey-v5:P001", day - 1 if i < 0 else day, pay)
                    for i in range(-240, count)
                ],
            )
        r = post(t, "history", q)["rows"]
        expected = list(range(count - 1, -241, -1))[: max(count, 200)]
        assert [int(z["id"]) for z in r] == expected
        assert all("simulated" not in z and z["phone"] is None for z in r)
        details = post(t, "read", dict(q, id=str(expected[-1])))
        assert "simulation" not in details and details["materialGallery"] is True
        post(t, "read", dict(q, id=str(expected[-1] - 1)), 404)
        assert len(post(t, "history", dict(teacher=True, today=True))["rows"]) == count
    assert post(t, "read", dict(teacher=True, code="P001", id="-1"))["name"] == "P001"
    post(t, "read", dict(teacher=True, code="P002", id="-1"), 404)


def test_multipage_art_submission(monkeypatch, teacher_service):
    from base64 import b64decode

    parent = client()
    post(parent, "enter", dict(phone="19900000875", nickname="画画"))
    a = current_form()
    pages = [
        Image.new("RGB", (110, 100), color) for color in ("white", "black", "gray")
    ]
    fp = io.BytesIO()
    pages[0].save(fp, "PDF", save_all=True, append_images=pages[1:])
    calls = []

    def fake(pic):
        r = Image.open(io.BytesIO(b64decode(pic))).getpixel((20, 20))[0]
        calls.append(r)
        if r > 225:
            return {}
        return dict(valid=True, complexity=8 if r > 25 else 2, detail=9, features=[])

    monkeypatch.setattr(app, "artwork", fake)
    inp = dict(guardian="true", kind="art", scale="four-v2")
    ref = parent.post(
        app.API + "file", data=inp, files={"file": ("test.pdf", fp.getvalue())}
    )
    assert ref.status_code == 200 and len(calls) == 3
    assert "complexity" not in ref.text
    saved = []

    def model(prompt, data):
        assert prompt == advice.PROMPT
        saved.append(data)
        raise ValueError

    monkeypatch.setattr(advice, "chat", model)
    body = dict(requestId=uuid.uuid4().hex, answers=a, files=[ref.json()["id"]])
    record = post(parent, "submit", body)
    assert post(parent, "submit", body) == record
    assert saved == []
    r = post(parent, "read", record)
    assert r["answers"] == a and "works" not in r and "result" not in r
    with app.db() as c:
        y = app.unseal(
            c.execute(
                "select payload from records where id=?", (record["id"],)
            ).fetchone()[0]
        )
    assert not {"qa", "qaVersion"} & y["result"].keys()
    page = dict(id=record["id"], file=ref.json()["id"], workPage=1)
    thumb = parent.post(app.API+"read", json=dict(page, thumbnail=True))
    assert thumb.status_code == 200 and max(Image.open(io.BytesIO(thumb.content)).size) <= 320
    post(parent, "read", dict(page, workPage=4), 422)
    other = client()
    post(other, "enter", dict(phone="19900000875", nickname="画画"))
    post(other, "read", page, 404)
    teacher, calls, reply = teacher_service
    teacher.get(app.BASE+"teacher/")
    post(teacher, "teacher", dict(login="合成教师"))
    original_process = app.process
    from contextlib import contextmanager

    connections = []
    original_db = app.db

    @contextmanager
    def tracked_db(*args, **kwargs):
        with original_db(*args, **kwargs) as conn:
            connections.append(conn)
            try:
                yield conn
            finally:
                connections.pop()

    def render(*args, **kwargs):
        assert not connections
        return original_process(*args, **kwargs)

    monkeypatch.setattr(app, "db", tracked_db)
    monkeypatch.setattr(app, "process", render)
    for family_view in (True, False):
        view = dict(page, teacher=True, recent=True, familyPreview=family_view, workPage=2)
        full = teacher.post(app.API+"read", json=view)
        assert full.status_code == 200 and Image.open(io.BytesIO(full.content)).getpixel((20, 20))[0] < 25
    assert [op for op, _ in calls[-2:]] == ["verify", "verify"]
    assert y["result"]["steps"]["art"]
    assert [p["location"] for p in y["works"]] == ["第 2 页", "第 3 页"]
    assert "model" not in y["result"]["steps"]
    assert [[w["complexity"], w["detail"]] for w in y["works"]] == [[2, 9], [8, 9]]
    for page in y["works"]:
        page.update(detail=3, complexity=4)
    assert not classify(a, works=y["works"])["art"]
    post(parent, "remove", record)


def test_art_word_and_archive_order(monkeypatch):
    doc = io.BytesIO()
    with zipfile.ZipFile(doc, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<doc xmlns:r="urn:r"><blip r:embed="two"/><blip r:embed="one"/></doc>',
        )
        zf.writestr(
            "word/_rels/document.xml.rels",
            '<rels><r Id="one" Type="a/image" Target="media/1.png"/><r Id="two" Type="a/image" Target="media/2.png"/></rels>',
        )
        for i in (1, 2, 3):
            pic = io.BytesIO()
            Image.new("RGB", (15 * i, 12)).save(pic, "PNG")
            zf.writestr(f"word/media/{i}.png", pic.getvalue())
    from base64 import b64decode

    def inspect(pic):
        return {"width": Image.open(io.BytesIO(b64decode(pic))).width}

    monkeypatch.setattr(app, "artwork", inspect)
    result = app.process(z("两图.docx", doc.getvalue()), "zip", "art", True)
    assert [x["width"] for x in result] == [30, 15]
    assert [x["location"] for x in result] == ["文件 1 · 图片 1", "文件 1 · 图片 2"]


def test_guide_and_report_inventory(monkeypatch):
    from roles import ROLES
    from rules import TYPES

    parent, teacher = client(), client()
    post(parent, "enter", {"phone": "19900000813", "nickname": "材料测试"})
    post(parent, "guide", {}, 401)
    staff = dict(name="教师", login="教师", epoch=1, browser="test")
    monkeypatch.setattr(app, "verify_teacher", lambda *_: ("staff", staff))
    post(teacher, "teacher", {"login": "教师"})
    guide = post(teacher, "guide")
    assert len(guide) == 6 and {item["type"] for item in guide} == set(TYPES)
    for item in guide:
        assert item["criteria"] and item["story"] == ROLES[item["type"]][3]
        assert item["scene"] == ROLES[item["type"]][1]
        secs = item["script"]["sections"]
        assert [s["key"] for s in secs] == ["traits", "schoolMismatch", "approach"]
        assert all(1 <= len(s["paragraphs"]) <= 2 for s in secs)
        assert all({"id", "text", "entryId", "paraIndex", "up", "down", "mine"} <= set(p) for s in secs for p in s["paragraphs"])
    staff["epoch"] = 2
    post(teacher, "guide", {}, 403)

    a = current_form()
    data = dict(answers=a, result={"types": []}, files=[])
    assert app.teacher_summary(data)["diagnosis"] == "未见"
    a["attention"] = "明确诊断"
    assert app.teacher_summary(data)["diagnosis"] == "有记录"
    data["files"] = [dict(kind="report", parts=[dict(indices={W4[0]: 100}, flags=[])])]
    info = app.teacher_summary(data)
    assert info["iq"] == "有原件" and info["diagnosis"] == "有记录"
    assert (info["dob"], info["schoolType"], info["grade"]) == (a["dob"], a["schoolType"], a["grade"])
    a["attention"] = OPT["attention"][-1]
    data["files"] = [dict(kind="report", parts=[])]
    assert app.teacher_summary(data)["diagnosis"] == "待核"
    assert app.teacher_summary(data)["iq"] == "待核"
    doc = z("word/document.xml", '<w:document xmlns:w="urn:test"><w:body>'
            '<w:p><w:r><w:t>临床诊断：待查</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>韦氏智力测验</w:t></w:r></w:p></w:body></w:document>')
    response = parent.post(app.API + "file", data={"kind": "report", "guardian": "true"},
                           files={"file": ("test.docx", doc)})
    assert response.status_code == 200
    assert "_document" not in response.text and "dx" not in response.json()
    with app.db() as c:
        meta = app.unseal(c.execute("select info from docs where id=?", (response.json()["id"],)).fetchone()[0])
    assert meta["dx"] and meta["iq"]
    assert not any(part["flags"] for part in meta["parts"])


def test_current_evidence_and_advice_have_same_task_count(monkeypatch, tmp_path):
    import json
    import runpy
    from strategy import packet, render_prompt, PROMPT
    from tools.freeze_blind import freeze

    samples = []
    for score, choices in [(None, []), (1, []), (2, []), (3, ["学习任务"]),
                           (4, ["生活任务"]), (4, ["生活任务", "学习任务"])]:
        a = current_form()
        for k in ("start", "focus", "finish"):
            a["scores"][k] = score
            a["detail"][k] = choices
        samples.append({"key": str(len(samples)), "answers": a})
    target = tmp_path / "worker"
    freeze(samples, target)
    worker = runpy.run_path(str(target / "run_blind.py"))
    raw = (target / "blind.json").read_bytes()
    prompt, items = worker["verify"](raw, worker["SEAL"])
    for row, item in zip(samples, items, strict=True):
        a = row["answers"]
        assert packet(a) == item
        assert not any(key in item for key in ("协商玩法", "生活启动", "学习分心", "生活收尾"))
        assert ("分心" in item) == (a["scores"]["focus"] is not None)
        assert a["dob"] not in raw.decode() and a["grade"] not in raw.decode()
        messages = json.loads(worker["request_data"](prompt, item))["messages"]
        assert messages[0]["content"] == render_prompt(PROMPT, item)
        assert "协商" not in messages[0]["content"] and "@DELTA@" not in messages[0]["content"]
        assert json.loads(messages[1]["content"]) == item
        assert not any("减生活" in key for key in item.get("项间差", {}))
    assert "执行第二高减理解中位数" not in items[-2]["项间差"]
    assert "执行第二高减理解中位数" in items[-1]["项间差"]
    def check_advice(_, data):
        assert "问答" not in data
        assert len(data["项目"]) == 21
        assert data["项目"]["分心"] == [4, ["生活任务", "学习任务"]]
        return dict(focus=["分心"], qa=[], plan="先完成一道题。", observe="记录何时需要提示。")
    monkeypatch.setattr(advice, "chat", check_advice)
    result = classify(a)
    advice.recommend(a, result, [], [])
    assert result["comparison"] == ["分心 严重"]


def test_attach_once_bound_to_exact_owner(tmp_path, monkeypatch):
    import json
    import sqlite3
    from tools import attach_originals as attach
    from tools import import_assessments as intake

    with app.db() as src, sqlite3.connect(tmp_path / "vault.sqlite") as dst:
        src.backup(dst)
    monkeypatch.setattr(app, "HOME", tmp_path)
    key = app.KEY
    batch = {
        f"P{i:03d}": dict(answers={"grade": "三年级", "schoolType": "公办"},
                         files=[], result={"types": ["2E"]}, simulation={"source": 1})
        for i in range(1, 171)
    }
    vault = tmp_path / "vault.sqlite"
    intake.sync(vault, key, batch, "apply")
    rows = {k: {"dob": None, "files": []} for k in batch}
    pages = [Image.new("RGB", (80, 100), c) for c in ("white", "black")]
    buf = io.BytesIO()
    pages[0].save(buf, "PDF", save_all=True, append_images=pages[1:])
    preview = buf.getvalue()
    original = b"synthetic office original"
    meta = dict(raw=attach.sha(original), preview=attach.sha(preview), ext="doc",
                view="pdf", pages=2, dx=False, iq=True, kind="report")
    rows["P001"] = dict(dob="2015-03-24", files=[meta])
    package = tmp_path / "x.zip"
    with zipfile.ZipFile(package, "x") as zf:
        zf.writestr("index.json", intake.encoded(rows))
        zf.writestr(meta["raw"], original)
        zf.writestr(meta["preview"], preview)
    with zipfile.ZipFile(package) as zf:
        def run(action):
            return attach.sync(vault, key, batch, zf, action)
        assert run("check")["inserted"] == 0
        with pytest.raises(ValueError):
            run("verify")
        with app.db() as c:
            c.execute("create trigger fail before update on records when OLD.owner='survey-v5:P170' "
                      "begin select raise(abort, 'conflict'); end")
        with pytest.raises(sqlite3.IntegrityError):
            run("apply")
        with app.db() as c:
            assert not c.execute("select 1 from docs where owner glob 'survey-v5:*'").fetchone()
            c.execute("drop trigger fail")
        assert run("apply")["inserted"] == 1
        assert run("apply")["inserted"] == 0
        assert run("verify")["verified"] == 1
    account = dict(login="teacher", name="教师", epoch=1, browser="test")
    monkeypatch.setattr(app, "verify_teacher", lambda *_: ("test", account))
    teacher = client()
    post(teacher, "teacher", {"login": "teacher"})
    scope = dict(teacher=True, code="P001")
    row, = post(teacher, "history", scope)["rows"]
    assert row["iq"] == "有原件" and row["dob"] == "2015-03-24"
    assert not {"archive", "files", "answers", "simulation"} & row.keys()
    query = dict(scope, id=row["id"])
    record = post(teacher, "read", query)
    assert record["answers"] == batch["P001"]["answers"]
    family = dict(query, familyPreview=True)
    preview_row = post(teacher, "read", family)
    assert set(preview_row) == {"name", "id", "at", "answers", "roles", "parentCta", "files", "familyPreview"}
    assert preview_row["files"] == []
    assert [r["name"] for r in preview_row["roles"]] == ["2E（双重特殊）"]
    assert post(teacher, "read", dict(teacher=True, recent=True, id=row["id"],
                                      familyPreview=True)) == preview_row
    post(teacher, "read", dict(family, code="P002"), 404)
    post(teacher, "read", dict(family, file=record["files"][0]["id"]), 404)
    post(teacher, "read", dict(family, file=record["files"][0]["id"], view=1), 403)
    assert "_preview" not in json.dumps(record)
    f, = record["files"]
    assert f["teacherOnly"] and f["pages"] == 2
    query["file"] = f["id"]
    assert teacher.post(app.API + "read", json=query).content == original
    for n, expected in [(1, 255), (2, 0)]:
        response = teacher.post(app.API + "read", json=dict(query, view=n))
        assert response.status_code == 200
        assert Image.open(io.BytesIO(response.content)).getpixel((10, 10))[0] == expected
    thumb = dict(query, view=1, thumbnail=True)
    response = teacher.post(app.API + "read", json=thumb)
    assert response.status_code == 200
    with Image.open(io.BytesIO(response.content)) as image:
        assert image.format == "JPEG" and max(image.size) <= 320
        assert image.getpixel((10, 10))[0] == 255
    post(teacher, "read", dict(query, thumbnail=True), 422)
    post(teacher, "read", dict(thumb, view=2), 422)
    post(teacher, "read", dict(thumb, code="P002"), 404)
    post(teacher, "read", dict(thumb, familyPreview=True), 403)
    for n in (True, 0, -1, 3, "2"):
        post(teacher, "read", dict(query, view=n), 422)
    post(teacher, "read", dict(query, view=1, code="P002"), 404)
    post(teacher, "read", dict(query, view=1, code="P002", id="survey-v5:P002:1"), 404)
    post(teacher, "read", dict(query, preview=True), 404)
    stranger = client()
    post(stranger, "read", dict(query, view=1), 401)
    post(stranger, "read", thumb, 401)
    post(stranger, "enter", dict(phone="19900000825", nickname="附件核验"))
    post(stranger, "read", dict(id=row["id"], file=f["id"]), 404)
    post(stranger, "read", dict(id=row["id"], file=f["id"], view=1), 403)
    account["epoch"] = 2
    post(teacher, "read", dict(query, view=1), 403)
    post(teacher, "read", thumb, 403)
    post(teacher, "read", family, 403)


@pytest.mark.parametrize("ext,view", [
    ("mp4", "video/mp4"), ("mov", "video/mp4"), ("mp3", "audio/mpeg"), ("xlsx", "pdf"),
])
def test_unsupported_archive_materials(ext, view):
    from tools import attach_originals as attach
    with zipfile.ZipFile(io.BytesIO(), "w") as archive:
        f = dict(raw=attach.sha(b"unsupported"), preview=None, ext=ext, view=view,
                 pages=1, dx=False, iq=False, kind="art")
        archive.writestr("index.json", attach.encoded({"P001": dict(dob=None, files=[f])}))
        archive.writestr(f["raw"], b"unsupported")
        with pytest.raises(ValueError):
            attach.index(archive, {"P001": {}})

def test_thumbnail_preserves_orientation_and_flattens_transparency():
    import base64
    from extract import thumbnail

    buf = io.BytesIO()
    raw = Image.new("RGBA", (600, 900), (0, 0, 0, 0))
    raw.save(buf, "PNG")
    small = base64.b64decode(thumbnail(buf.getvalue(), "image/png")["image"])
    with Image.open(io.BytesIO(small)) as im:
        assert im.format == "JPEG" and im.size == (213, 320)
        assert min(im.getpixel((10, 10))) > 250
    exif = Image.Exif()
    exif[274] = 6
    buf = io.BytesIO()
    raw.convert("RGB").save(buf, "JPEG", exif=exif)
    small = base64.b64decode(thumbnail(buf.getvalue(), "image/jpeg")["image"])
    with Image.open(io.BytesIO(small)) as im:
        assert im.size == (320, 213)


def test_teacher_phone_column_and_legacy_login(monkeypatch):
    monkeypatch.setattr(
        app, "verify_teacher",
        lambda req, login: ("teacher", dict(login=login, name=login, epoch=1, browser="test")),
    )
    parent, staff = client(), client()
    parent.headers["X-Profile-IP"] = "192.0.2.120"
    number = "19900009731"
    entered = dict(phone="199 0000-9731", nickname="测试昵称")
    post(parent, "enter", entered)
    ref = post(parent, "submit", dict(answers=answer(), requestId=uuid.uuid4().hex))
    post(staff, "teacher", dict(login="测试教师"))
    recent = dict(teacher=True, recent=True)

    def listed():
        return next(r for r in post(staff, "history", recent)["rows"] if r["id"] == ref["id"])

    assert listed()["phone"] == number
    assert "phone" not in post(parent, "history")["rows"][0]
    assert "phone" not in post(staff, "read", dict(recent, **ref, familyPreview=True))
    post(parent, "history", recent, 401)
    with app.db() as con:
        key = app.phone(number)
        assert app.unseal(con.execute("SELECT number FROM contacts WHERE lookup=?", (key,)).fetchone()[0]) == number
        con.execute("DELETE FROM contacts WHERE lookup=?", (key,))
    assert listed()["phone"] is None
    result = post(staff, "history", dict(teacher=True, phone=number))
    assert result["rows"][0]["phone"] == number
    assert not post(staff, "history", dict(teacher=True, phone="19900009732"))["rows"]
    post(client(), "enter", dict(entered, phone=number))
    assert listed()["phone"] == number
    post(parent, "remove", ref)


def test_current_report_only_uses_confirmed_material(monkeypatch):
    from rules import ADHD_DX, ATTENTION_PROBLEM, INTEREST_FOCUS

    def no_vote(prompt, data):
        assert prompt == advice.PROMPT
        assert "合成病历" not in str(data)
        return {}

    monkeypatch.setattr(advice, "chat", no_vote)
    c = client()
    c.headers["X-Profile-IP"] = "192.0.2.121"
    post(c, "enter", dict(phone="19900009732", nickname="报告核对"))
    answers = current_form()
    answers["scores"].update(write=None, focus=None)
    reports = [
        "临床诊断：1、注意缺陷与多动障碍",
        "老师反馈：上课经常注意力不集中。",
        "现病史：进行喜爱活动时非常专注。",
        "诊断：明确排除 ADHD",
    ]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for i, text in enumerate(reports):
            doc = z("word/document.xml", f"<doc><p>合成病历</p><p>{text}</p></doc>")
            archive.writestr(f"{i}.docx", doc)

    for selected, types, attention in [
        ([], ["天赋"], "unknown"),
        ([0], ["ADHD"], "diagnosis"),
        ([1], ["ADHD"], "report"),
        ([2], ["天赋"], "unknown"),
        ([1, 2], ["谱系"], "report"),
        ([0, 2, 3], ["天赋"], "excluded"),
    ]:
        upload = c.post(
            app.API + "file",
            data=dict(kind="report", guardian="true", scale="four-v2"),
            files={"file": ("test.zip", out.getvalue())},
        )
        assert upload.status_code == 200
        meta = upload.json()
        parts = meta["parts"]
        assert [p["member"] for p in parts] == [1, 2, 3, 4]
        assert all(p["location"] == "正文" for p in parts)
        assert parts[0]["flags"] == [ADHD_DX]
        assert parts[1]["observations"] == [ATTENTION_PROBLEM]
        assert parts[2]["observations"] == [INTEREST_FOCUS]
        body = dict(
            requestId=uuid.uuid4().hex, answers=answers, files=[meta["id"]],
            verified=[meta["id"] + ":" + str(i) for i in selected],
        )
        ref = post(c, "submit", body)
        with app.db() as con:
            saved = app.unseal(con.execute(
                "SELECT payload FROM records WHERE id=?", (ref["id"],)
            ).fetchone()[0])
        assert saved["answers"] == answers
        assert saved["verifiedReports"] == [parts[i] for i in selected]
        result = saved["result"]
        assert result["types"] == types
        assert result["steps"]["attention"] == attention
        assert len(result["steps"]["checks"]) == 6
        if types == ["谱系"]:
            evidence = result["steps"]["support"]["谱系"]
            assert evidence[0]["other"] == ["attentionProblem", "reportInterest"]
            assert not evidence[0]["items"]
        family = post(c, "read", ref)
        assert "result" not in family and "verifiedReports" not in family
        post(c, "remove", ref)


@pytest.mark.parametrize(
    "structure,detail,features,expected",
    [
        (3, 3, ["局部重复连接"], {}),
        (8, 9, ["分层构图", "细小变化"], {"结构复杂": 8, "细节丰富": 9}),
        (3, 8, ["局部纹理"], {"细节丰富": 8}),
        (8, 3, ["部件连接"], {"结构复杂": 8}),
        (3, 5, ["手工重复图案"], {"重复图案": None}),
    ],
)
def test_current_artwork_two_independent_signals(monkeypatch, structure, detail, features, expected):
    def read_page(prompt, task, picture):
        assert prompt == advice.ART and task == {"task": "作品结构与细节"}
        assert picture == "test"
        return dict(valid=True, complexity=structure, detail=detail, features=features)

    monkeypatch.setattr(advice, "chat", read_page)
    work = advice.artwork("test")
    assert work
    result = classify(current_form(), works=[work])
    assert result["art"] is bool(expected)
    assert result["types"] == (["谱系"] if expected else ["天赋"])
    if expected:
        assert result["steps"]["artPages"][0]["scores"] == expected


def diagnosis_form(*labels):
    a = current_form()
    a.pop("sources")
    a["diagnoses"] = list(labels)
    # Isolate the diagnosis from the ADHD + no writing difficulty combination.
    a["scores"]["write"] = None
    return a


def test_diagnosis_choices_and_old_form_are_disjoint():
    choices = ["谱系/ASD", "冲动多动", "发育迟缓", "对立违抗"]
    assert app.FORM["options"]["diagnoses"] == choices
    assert "ADHD" not in choices
    # A browser can load the previous script just before receiving the new form.
    assert app.FORM["options"]["sources"] == [
        "正式诊断", "医院评估", "机构评估", "学校评估", "未评估或不清楚"
    ]
    script = (app.ROOT / "static/app.js").read_text()
    assert "choice('diagnoses'" in script and "choice('sources'" not in script
    # Step 4 asks ADHD evaluation before other diagnoses, and puts accept after recent artwork
    att_pos = script.index("choice('attention'")
    dx_pos = script.index("choice('diagnoses'")
    art_pos = script.index("drop('art'")
    acc_pos = script.index("box('accept'")
    assert att_pos < dx_pos < art_pos < acc_pos
    validate(diagnosis_form())
    validate(diagnosis_form(*choices))
    # Legacy records with diagnoses=["ADHD"] stay valid for replay and in-flight tabs
    validate(diagnosis_form("ADHD"))
    for invalid in ("ADHD", ["谱系/ASD", "谱系/ASD"], ["医院评估"], ["2E"], ["非 ADHD"], [None]):
        with pytest.raises(ValueError):
            validate(dict(diagnosis_form(), diagnoses=invalid))
    with pytest.raises(ValueError):
        validate(dict(current_form(), diagnoses=[]))
    old = dict(current_form(), sources=["正式诊断", "医院评估"])
    validate(old)
    row = app.teacher_summary(dict(answers=old, result={"types": ["ADHD", "2E"]}))
    assert row["diagnoses"] == [] and not row["hasReports"]


def test_adhd_from_attention_question_matches_confirmed_report():
    from extract import current_report
    from strategy import diagnosis_labels

    a = dict(diagnosis_form(), attention="明确诊断")
    blank = diagnosis_form()
    parts = [current_report("临床诊断：ADHD", dict(flags=[], indices={}))]
    p, r = classify(a), classify(blank, parts)
    assert p["types"] == r["types"] == ["ADHD"]
    assert p["steps"]["signals"] == r["steps"]["signals"]
    assert diagnosis_labels(a, []) == diagnosis_labels(blank, parts) == ["ADHD"]
    assert "家长" in p["evidence"][0]
    assert "家长" not in r["evidence"][0]
    # Explicit exclusion still overrides ADHD; with no other issue, falls into 早慧
    excl = dict(diagnosis_form("ADHD"), attention="明确排除")
    assert classify(excl)["types"] == ["天赋"]
    assert diagnosis_labels(excl, []) == ["非 ADHD"]


@pytest.mark.parametrize("choice, direction", [
    ("ADHD", ["ADHD"]), ("谱系/ASD", ["谱系"]),
    ("冲动多动", ["天赋"]), ("发育迟缓", ["天赋"]), ("对立违抗", ["天赋"]),
])
def test_same_condition_from_form_and_confirmed_report(choice, direction):
    from extract import current_report
    from strategy import packet, diagnosis_labels

    a = diagnosis_form(choice)
    blank = diagnosis_form()
    parts = [current_report("临床诊断：" + choice, dict(flags=[], indices={}))]
    assert parts[0]["flags"]
    p, r = classify(a), classify(blank, parts)
    assert p["types"] == r["types"] == direction
    assert p["steps"]["signals"] == r["steps"]["signals"]
    assert not p["report"]
    assert diagnosis_labels(a, []) == diagnosis_labels(blank, parts) == [choice]
    assert packet(a) == packet(blank, parts)
    if direction and direction != ["天赋"]:
        assert "家长" in p["evidence"][0]
        assert "家长" not in r["evidence"][0]
    elif choice == "发育迟缓":
        assert "辅助" in p["steps"]["checks"][2]["reason"]
        assert "辅助" in r["steps"]["checks"][2]["reason"]
        low = [dict(indices=dict.fromkeys(W4, 85))]
        assert classify(a, low)["types"] == ["边缘智力"]
        assert diagnosis_labels(a, low) == ["发育迟缓"]
    else:
        assert p == classify(blank) == r


def test_diagnosis_column_uses_confirmed_evidence_and_priorities():
    from rules import ADHD_DX, BORDERLINE_DX, IMPULSE_DX, TWICE_DX
    from strategy import diagnosis_labels

    a = dict(diagnosis_form(*OPT["diagnoses"]), attention="明确诊断")
    assert diagnosis_labels(a, []) == ["ADHD", "谱系/ASD", "发育迟缓", "对立违抗"]
    assert diagnosis_labels(diagnosis_form("ADHD", *OPT["diagnoses"]), []) == [
        "ADHD", "谱系/ASD", "发育迟缓", "对立违抗"
    ]
    conflict = [dict(flags=[FLAGS[0], ADHD_DX, IMPULSE_DX, TWICE_DX])]
    assert diagnosis_labels(a, conflict) == [
        "非 ADHD", "冲动多动", "谱系/ASD", "发育迟缓", "对立违抗", "2E"
    ]
    result = classify(a, conflict)
    assert result["steps"]["attention"] == "excluded"
    assert not result["steps"]["explicitAttention"]
    assert result["types"] == ["谱系"]
    assert diagnosis_labels(diagnosis_form("冲动多动"), [dict(flags=[ADHD_DX])]) == ["ADHD"]
    blank = diagnosis_form()
    for status in OPT["attention"]:
        expected = {"明确诊断": ["ADHD"], "明确排除": ["非 ADHD"]}.get(status, [])
        assert diagnosis_labels(dict(blank, attention=status), []) == expected
    assert diagnosis_labels(blank, [dict(flags=[BORDERLINE_DX])]) == ["发育迟缓"]
    assert diagnosis_labels(blank, [dict(flags=[TWICE_DX])]) == ["2E"]
    ix = dict(indices=dict(zip(W4, [110, 90, 100, 95])))
    low = dict(indices=dict(zip(W4, [99, 79, 81, 82])))
    assert diagnosis_labels(blank, [ix, ix]) == ["2E"]
    assert diagnosis_labels(blank, [low]) == ["发育迟缓"]
    assert not diagnosis_labels(blank, [ix, low])
    assert not diagnosis_labels(dict(blank, low=76, high=121, lowName=W4[0], highName=W4[1]), [])
    data = dict(answers=blank, files=[dict(kind="report", dx=True, parts=conflict)],
                result={"types": ["谱系", "2E"]}, verifiedReports=[])
    summary = app.teacher_summary(data)
    assert summary["hasReports"] and not summary["diagnoses"]
    data["result"]["steps"] = {"attentionSourceFile": "confirmed"}
    assert not app.teacher_summary(data)["diagnoses"]
    data["files"][0]["id"] = "confirmed"
    assert app.teacher_summary(data)["diagnoses"] == ["ADHD"]
    data["verifiedReports"] = [dict(flags=[FLAGS[0]])]
    assert app.teacher_summary(data)["diagnoses"] == ["非 ADHD"]
    for text in ("诊断：疑似对立违抗", "发育迟缓", "家族史：诊断为冲动多动", "未确诊2E",
                 "诊断：排除发育迟缓、对立违抗", "诊断：多动冲动待查", "注意力不集中、冲动多动"):
        assert not preview_findings(text)


def test_input_hardening_phone_nickname_dob_file_and_scores():
    c = client()
    c.headers["X-Profile-IP"] = "192.0.2.211"
    # +86, dashes, spaces, and full-width digits normalize cleanly
    post(c, "enter", {"phone": "+86 138-0013-8099", "nickname": "边界测试娃"})
    post(c, "enter", {"phone": "１３８００１３８０９９", "nickname": "边界测试娃"})
    # Invisible / control characters rejected in nickname
    for bad_nick in ("\u200b", "测试\u202e名", "测试\x00名", "测试\n名"):
        r = post(c, "enter", {"phone": "13800138099", "nickname": bad_nick}, 422)
        assert "昵称" in r["detail"]
    # 0-byte upload and extensionless filename give clear 422 errors
    r0 = c.post(
        app.API + "file",
        data={"kind": "report", "guardian": "true", "scale": "four-v2"},
        files={"file": ("empty.pdf", b"")},
    )
    assert r0.status_code == 422 and "文件为空" in r0.json()["detail"]
    r_noext = c.post(
        app.API + "file",
        data={"kind": "report", "guardian": "true", "scale": "four-v2"},
        files={"file": ("jpg", b"not-empty")},
    )
    assert r_noext.status_code == 422 and "扩展名" in r_noext.json()["detail"]

    # rules.validate hardening
    base = diagnosis_form()
    for bad_dob in ("2018-W01-1", "20180101", "2020-02-30", "1989-12-31"):
        with pytest.raises(ValueError, match="出生日期"):
            validate(dict(base, dob=bad_dob))
    with pytest.raises(ValueError, match="非自定义成绩"):
        validate(dict(base, math="70～89 分", mathScore=80, mathFull=100))
    with pytest.raises(ValueError, match="整数"):
        validate(dict(base, iq=115.5))
    with pytest.raises(ValueError, match="30 字"):
        validate(dict(base, lowName="分" * 31))
    with pytest.raises(ValueError, match="数值"):
        validate(dict(base, iq=""))
    with pytest.raises(ValueError, match="输入格式"):
        validate(dict(base, med=None))
    # four-v1 submit still checks sex/grade/dob when supplied
    v1 = dict(
        answer(),
        scale="four-v1",
        scores=dict.fromkeys(ITEMS, 1),
        detail={},
        ai=False,
        sex="机器人",
    )
    r_v1 = post(
        c,
        "submit",
        {"requestId": uuid.uuid4().hex, "answers": v1, "files": []},
        422,
    )
    assert "性别" in r_v1["detail"]


def test_new_diagnoses_saved_listed_and_private(monkeypatch):
    monkeypatch.setattr(advice, "chat", lambda *_: {})
    parent, teacher = client(), client()
    phone = "19900007610"
    parent.headers["X-Profile-IP"] = "192.0.2.197"
    post(parent, "enter", dict(phone=phone, nickname="勾选测试"))
    a = diagnosis_form("冲动多动", "谱系/ASD", "对立违抗")
    ref = post(parent, "submit", dict(requestId=uuid.uuid4().hex, answers=a, files=[]))
    try:
        assert post(parent, "read", ref)["answers"]["diagnoses"] == a["diagnoses"]
        assert all("diagnoses" not in r for r in post(parent, "history")["rows"])
        post(parent, "history", dict(teacher=True, recent=True), 401)
        staff = dict(name="教师", login="教师", epoch=1, browser="test")
        monkeypatch.setattr(app, "verify_teacher", lambda *_: ("staff", staff))
        post(teacher, "teacher", {"login": "教师"})
        for scope in (dict(recent=True), dict(phone=phone)):
            found = post(teacher, "history", dict(teacher=True, **scope))
            row = next(r for r in found["rows"] if r["id"] == ref["id"])
            assert row["diagnoses"] == ["冲动多动", "谱系/ASD", "对立违抗"]
            assert row["types"] == ["谱系"] and not row["hasReports"]
    finally:
        post(parent, "remove", ref)


def resume_as(c, role, code=200, **headers):
    r = c.get(app.API + "session", params={"role": role}, headers=headers)
    assert r.status_code == code, (role, r.status_code)
    assert "no-store" in r.headers["cache-control"]
    return r


def test_anonymous_resume_does_not_enrol_or_create_sessions(teacher_service):
    c, calls, _ = teacher_service
    for role in ("teacher", "parent"):
        r = resume_as(c, role)
        assert r.json() == {} and "set-cookie" not in r.headers
        assert "x-profile-context" not in r.headers
    resume_as(c, "demo", 422)
    resume_as(c, "teacher", 403, Origin="https://elsewhere.test")
    resume_as(c, "teacher", 403, **{"Sec-Fetch-Site": "cross-site"})
    resume_as(c, "parent", 403, **{"X-Profile": ""})
    assert not calls


def test_persistent_roles_across_cleanup_and_separate_logout(teacher_service, monkeypatch, tmp_path):
    with app.db() as src, app.sqlite3.connect(tmp_path / "vault.sqlite") as dest:
        src.backup(dest)
    monkeypatch.setattr(app, "HOME", tmp_path)
    c, calls, _ = teacher_service
    c.get(app.BASE + "teacher/")
    logins = {
        "parent": c.post(app.API + "enter", json=dict(phone="19900000101", nickname="合成家庭")),
        "teacher": c.post(app.API + "teacher", json=dict(login="合成教师")),
    }
    tokens = {role: c.cookies["lp_" + role] for role in logins}
    now = app.stamp()
    for elapsed in (3601, 43201, 86400 * 6):
        monkeypatch.setattr(app, "stamp", lambda: now + elapsed)
        app.clean()
        for role, original in logins.items():
            restored = resume_as(c, role)
            assert restored.json() == original.json()
            assert set(restored.json()) == ({"name", "roleNames"} if role == "teacher" else {"name"})
            assert restored.headers["X-Profile-Context"] == original.headers["X-Profile-Context"]
            for response in (original, restored):
                cookie = next(h for h in response.headers.get_list("set-cookie") if h.startswith("lp_" + role + "="))
                assert all(t in cookie for t in ("HttpOnly", "Secure", "SameSite=strict", "Max-Age=604800" if role == "parent" else "expires=", "Path=" + app.BASE))
            assert tokens[role] == c.cookies["lp_" + role]
        assert post(c, "history")["name"] == "合成家庭"
        post(c, "history", dict(teacher=True, recent=True))
    assert [k for k, _ in calls] == ["login"] + ["verify"] * 6
    for role in ("teacher", "parent"):
        post(c, "exit", {"teacher": role == "teacher"})
        assert resume_as(c, role).json() == {}
        if role == "teacher":
            assert resume_as(c, "parent").json()["name"] == "合成家庭"
        c.cookies.set("lp_" + role, tokens[role], path=app.BASE)
        resume_as(c, role, 401)


@pytest.mark.parametrize("offset", [120, 0, -1])
def test_only_active_old_cookie_can_be_upgraded(monkeypatch, offset):
    c = client()
    post(c, "enter", dict(phone="19900000102", nickname="旧版"))
    k = app.digest(c.cookies["lp_parent"])
    now = app.stamp()
    with app.db() as con:
        con.execute("UPDATE sessions SET expires=? WHERE token=?", (now + offset, k))
    if offset > 0:
        r = c.post(app.API + "history", json={})
        assert r.status_code == 200 and "lp_parent=" in r.headers["set-cookie"]
    monkeypatch.setattr(app, "stamp", lambda: now + 999)
    r = resume_as(c, "parent", 200 if offset > 0 else 401)
    with app.db() as con:
        expires = con.execute("SELECT expires FROM sessions WHERE token=?", (k,)).fetchone()[0]
    assert expires == (now + 999 + app.PARENT_TTL if offset > 0 else now + offset)
    if offset <= 0:
        assert "set-cookie" not in r.headers


def test_teacher_resume_requires_matching_browser_and_current_access(teacher_service, monkeypatch):
    c, calls, reply = teacher_service
    c.get(app.BASE + "teacher/")
    post(c, "teacher", {"login": "合成教师"})
    with monkeypatch.context() as m:
        m.setattr(app.httpx, "post", lambda *a, **kw: httpx.Response(503, json={}))
        assert "set-cookie" not in resume_as(c, "teacher", 503).headers
    assert resume_as(c, "teacher").json()["name"] == "合成教师"
    reply["teacher"]["epoch"] = reply["principal"]["epoch"] = 2
    resume_as(c, "teacher", 403)
    reply["teacher"]["epoch"] = reply["principal"]["epoch"] = 1
    c.cookies.delete(app.BROWSER_COOKIE)
    resume_as(c, "teacher", 403)
    c.get(app.BASE + "teacher/")
    resume_as(c, "teacher", 403)
    assert sum(kind == "login" for kind, _ in calls) == 1


def test_old_tab_cannot_log_out_new_family():
    c = client()
    old = c.post(app.API + "enter", json=dict(phone="19900000103", nickname="甲"))
    post(c, "enter", dict(phone="19900000103", nickname="乙"))
    c.headers["X-Profile-Context"] = old.headers["X-Profile-Context"]
    post(c, "exit", code=401)
    del c.headers["X-Profile-Context"]
    assert resume_as(c, "parent").json()["name"] == "乙"


def test_legacy_teacher_denied_or_logged_out_during_verify_cannot_renew(teacher_service, monkeypatch):
    c, _, reply = teacher_service
    c.get(app.BASE + "teacher/")
    post(c, "teacher", {"login": "合成教师"})
    key = app.digest(c.cookies["lp_teacher"])
    expiry = app.stamp() + 600
    with app.db() as con:
        con.execute("UPDATE sessions SET expires=? WHERE token=?", (expiry, key))
    reply["teacher"]["epoch"] = reply["principal"]["epoch"] = 2
    assert "set-cookie" not in resume_as(c, "teacher", 403).headers
    with app.db() as con:
        assert con.execute("SELECT expires FROM sessions WHERE token=?", (key,)).fetchone()[0] == expiry
    reply["teacher"]["epoch"] = reply["principal"]["epoch"] = 1
    verify = app.verify_teacher

    def logout_while_verifying(*args, **kwargs):
        identity = verify(*args, **kwargs)
        with app.db() as con:
            con.execute("DELETE FROM sessions WHERE token=?", (key,))
        return identity

    monkeypatch.setattr(app, "verify_teacher", logout_while_verifying)
    assert "set-cookie" not in resume_as(c, "teacher", 401).headers
    post(c, "guide", code=401)


def test_resume_without_device_cannot_recover_original_grant():
    c = client()
    post(c, "enter", dict(phone="19900000104", nickname="合成档案"))
    old = c.cookies["lp_device"]
    c.cookies.delete("lp_device")
    assert resume_as(c, "parent").json()["name"] == "合成档案"
    assert c.cookies["lp_device"] != old
    with app.db() as con:
        assert not con.execute("SELECT 1 FROM devices WHERE token=?", (app.digest(c.cookies["lp_device"]),)).fetchone()


@pytest.fixture
def isolated_vault(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "HOME", tmp_path)
    app.initialize()
    return tmp_path / "vault.sqlite"


def test_import_has_no_database_or_process_side_effects(tmp_path):
    import subprocess
    import sys

    target = tmp_path / "new"
    env = dict(os.environ, PROFILE_DATA=str(target), PROFILE_KEY_FILE=str(tmp_path / "missing"))
    subprocess.run(
        [sys.executable, "-c", "import os; os.umask(0o022); import app; assert os.umask(0o022)==0o022"],
        env=env, cwd=app.ROOT, check=True,
    )
    assert not target.exists()


def test_contacts_legacy_upgrade_rollback_and_bad_key(isolated_vault):
    from tools import rollback_contacts

    a, b, wrong = "19900000201", "19900000202", "19900000203"
    with app.db() as c:
        c.execute("DROP TABLE contacts")
        c.execute("CREATE TABLE contacts(lookup TEXT PRIMARY KEY, number TEXT NOT NULL)")
        for i, n in enumerate((a, b)):
            c.execute("INSERT INTO owners VALUES(?,?,?,?)",
                      (str(i), app.phone(n), str(i), app.seal("示例")))
            c.execute("INSERT INTO devices VALUES(?,?,?)", (str(i), str(i), app.stamp()+86400))
            c.execute("INSERT INTO contacts VALUES(?,?)", (app.phone(n), n if i == 0 else wrong))
    with pytest.raises(ValueError):
        app.initialize()
    with app.db() as c:
        assert c.execute("SELECT count(*) FROM contacts WHERE typeof(number)='text'").fetchone()[0] == 2
        c.execute("UPDATE contacts SET number=? WHERE lookup=?", (b, app.phone(b)))
    app.initialize()
    with app.db() as c:
        original = dict(c.execute("SELECT lookup,number FROM contacts"))
        for n in (a, b):
            assert n.encode() not in original[app.phone(n)]
            assert app.unseal(original[app.phone(n)]) == n
    app.initialize()
    with app.db() as c:
        assert original == dict(c.execute("SELECT lookup,number FROM contacts"))
    post(client(), "enter", dict(phone=wrong, nickname="升级后新增"))
    assert rollback_contacts.run(isolated_vault)["encryptedBefore"] == 3
    assert rollback_contacts.run(isolated_vault, True)["restored"] == 3
    with app.db() as c:
        assert {row[0] for row in c.execute("SELECT number FROM contacts")} == {a, b, wrong}
    app.initialize()
    assert rollback_contacts.run(isolated_vault)["encryptedBefore"] == 3


def test_family_seven_days_cleanup_and_teacher_unlimited(isolated_vault, teacher_service, monkeypatch):
    c, _, _ = teacher_service
    start = app.stamp()
    monkeypatch.setattr(app, "stamp", lambda: start)
    c.get(app.BASE + "teacher/")
    post(c, "teacher", dict(login="合成教师"))
    post(c, "enter", dict(phone="19900000211", nickname="续登"))
    with app.db() as db:
        db.execute("UPDATE sessions SET expires=NULL WHERE role='parent'")
    app.initialize()
    t = start + 6 * 86400
    monkeypatch.setattr(app, "stamp", lambda: t)
    app.initialize()
    with app.db() as db:
        assert db.execute("SELECT expires FROM sessions WHERE role='parent'").fetchone()[0] == start+604800
    post(c, "history")
    with app.db() as db:
        assert db.execute("SELECT expires FROM sessions WHERE role='parent'").fetchone()[0] == t+604800
        assert db.execute("SELECT expires FROM devices").fetchone()[0] == t+31536000
    monkeypatch.setattr(app, "stamp", lambda: t+604799)
    post(c, "read", {"id": "missing"}, 404)
    monkeypatch.setattr(app, "stamp", lambda: t+604800)
    resume_as(c, "parent", 401)
    app.clean()
    with app.db() as db:
        assert [tuple(x) for x in db.execute("SELECT role,expires FROM sessions")] == [("teacher", None)]
    monkeypatch.setattr(app, "stamp", lambda: t+31536001)
    app.clean()
    with app.db() as db:
        assert not db.execute("SELECT 1 FROM owners").fetchone()
        assert not db.execute("SELECT 1 FROM contacts").fetchone()
    assert resume_as(c, "teacher").json()["name"] == "合成教师"


def test_resume_rate_and_trusted_peer(isolated_vault, teacher_service, monkeypatch):
    from types import SimpleNamespace
    c, calls, _ = teacher_service
    now = app.stamp()
    monkeypatch.setattr(app, "stamp", lambda: now)
    c.get(app.BASE + "teacher/")
    post(c, "teacher", dict(login="合成教师"))
    for _ in range(30):
        resume_as(c, "teacher")
    resume_as(c, "teacher", 429)
    assert len(calls) == 31
    req = SimpleNamespace(client=SimpleNamespace(host="203.0.113.1"),headers={"x-profile-ip":"192.0.2.10"})
    assert app.client_address(req) == req.client.host
    req.client.host = "127.0.0.1"
    assert app.client_address(req) == "192.0.2.10"


def test_shared_verifier_and_maintenance_recovery(monkeypatch, isolated_vault):
    import asyncio
    from contextlib import contextmanager
    hits = []
    account = teacher_reply(dict(stuhub_teacher_id=15, name="合成教师", epoch=1,
                                 active=True, blocked=False, is_employed=True))
    @contextmanager
    def stub():
        hits.append("start")
        class Service:
            def post(self, url, **kwargs):
                hits.append("verify")
                return httpx.Response(200, json=account)
        yield Service()
        hits.append("closed")
    monkeypatch.setattr(app, "teacher_client", stub)
    with client() as c:
        c.cookies.set(app.BROWSER_COOKIE, app.uid(), path="/")
        post(c, "teacher", dict(login="合成教师"))
        resume_as(c, "teacher")
        post(c, "guide")
    assert hits == ["start", "verify", "verify", "verify", "closed"]
    cycles = []
    async def delay(seconds):
        assert seconds == 900
        if len(cycles) == 2:
            raise asyncio.CancelledError
    def sometimes_locked():
        cycles.append(1)
        if len(cycles) == 1:
            raise app.sqlite3.OperationalError("synthetic lock")
    monkeypatch.setattr(app.asyncio, "sleep", delay)
    monkeypatch.setattr(app, "clean", sometimes_locked)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(app.maintenance())
    assert len(cycles) == 2


def test_remote_art_does_not_block_extraction_or_thumbnails(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Event
    from types import SimpleNamespace

    barrier, finish = Barrier(3), Event()
    def wait_for_remote(_):
        barrier.wait(5)
        assert finish.wait(10)
        return {}
    def fake_extract(args, **kwargs):
        response = b'[{"picture":"x","location":"one"}]' if args[-1]=="art" else b'{}'
        return SimpleNamespace(returncode=0, stdout=response)
    monkeypatch.setattr(app, "artwork", wait_for_remote)
    monkeypatch.setattr(app.subprocess, "run", fake_extract)
    with ThreadPoolExecutor(2) as workers:
        requests = [workers.submit(app.process, b"x", "png", "art", True) for _ in range(2)]
        try:
            barrier.wait(5)
            assert app.process(b"x", "pdf", "report", False) == {}
            with app.pool, app.pool:
                assert app.process(b"x", "pdf", "thumbnail", False) == {}
                assert app.process(b"x", "pdf", "page-2", False) == {}
        finally:
            finish.set()
        assert all(request.result() for request in requests)


def test_report_version_enforced_for_current_submit(isolated_vault, monkeypatch):
    c = client()
    post(c, "enter", dict(phone="19900000400", nickname="报告"))
    monkeypatch.setattr(app, "process", lambda *a, **kw: [{"indices": {}, "flags": []}])
    ref = c.post(app.API+"file", data=dict(kind="report",guardian="true"), files={"file": ("old.pdf",b"old")})
    r = post(c,"submit",dict(answers=current_form(), requestId=uuid.uuid4().hex,
                             files=[ref.json()["id"]]),422)
    assert "重新上传这份报告" in r["detail"]


def test_boundaries_manual_pair_and_time():
    from strategy import manual_pair

    validate(dict(answer(), minutes=0))
    current = dict(current_form(), lowName="VCI", highName="WMI", low=88.0, high=112.0)
    validate(current)
    assert manual_pair(current) == {W4[0]: 88, W4[2]: 112}
    assert all(type(v) is int for v in manual_pair(current).values())
    for bad in (dict(minutes=0), dict(minutes=61), dict(minutes=420), dict(low=88.5), dict(high=True)):
        with pytest.raises(ValueError):
            validate(dict(current, **bad))
    assert not manual_pair(dict(current, low=88.5))


def test_current_blind_worker_accepts_only_projected_observations(tmp_path):
    import subprocess
    import sys
    from rules import ATTENTION_PROBLEM, INTEREST_FOCUS
    from strategy import packet, render_prompt, PROMPT
    from tools.freeze_blind import freeze

    a = current_form()
    findings = [ATTENTION_PROBLEM, INTEREST_FOCUS]
    reports = [dict(flags=[], indices={}, observations=findings)]
    works = [dict(valid=True, complexity=2, detail=2, features=["重复单元"])]
    item = packet(a, reports, works)
    for key in findings + ["手工重复图案"]:
        assert item[key] == 1 and key in render_prompt(PROMPT, item)
    assert "手工重复图案" not in packet(a, [], [dict(works[0], valid=False)])
    incomplete = dict(a, scores=dict(a["scores"], start=3), detail={})
    assert "勾选启动" not in packet(incomplete)
    row = dict(key="local-key", answers=a, verifiedReports=reports, works=works)
    dest = tmp_path/"worker"
    freeze([row], dest)
    raw = (dest/"blind.json").read_text()
    assert all(s not in raw for s in ("local-key", a["dob"], a["grade"]))
    subprocess.run([sys.executable, "run_blind.py", "--check"], cwd=dest, check=True)
    with pytest.raises(ValueError):
        freeze([dict(row, verifiedReports=[dict(observations=["自由正文"])])], tmp_path/"bad")


def test_missing_and_summary_count_merged_answers_once():
    from rules import CURRENT, TASKS, NAMES

    a = current_form()
    a["scores"].update(dict.fromkeys(TASKS, 4))
    a["detail"] = {k: ["学习任务"] for k in TASKS}
    remaining = sorted(CURRENT - set(TASKS))
    for n in (5, 7, 8):
        a["scores"].update(dict.fromkeys(remaining[:n]))
        validate(a)
        assert any("多项表现" in f for f in classify(a)["flags"]) == (n >= 8)
    a["detail"] = {k: ["学习任务", "生活任务"] for k in TASKS}
    facts = classify(a)["facts"]
    for k in TASKS:
        assert sum(NAMES[k] in x and NAMES[k+"Life"] in x for x in facts) == 1


def test_direct_gift_and_report_twice_label_are_separate():
    from rules import TWICE_DX
    from strategy import diagnosis_labels

    a = current_form()
    plain = [dict(indices={}, flags=[TWICE_DX])]
    assert "2E" in diagnosis_labels(a, plain)
    assert "2E" not in classify(a, plain)["types"]
    # Clean form with high IQ (and no other issue) yields 早慧; adding ADHD does NOT get overridden
    clean_gift = [dict(indices=dict.fromkeys(W4, 131), flags=[TWICE_DX])]
    assert classify(a, clean_gift)["types"] == ["天赋"]
    adhd_hi_iq = dict(a, attention="明确诊断", scores={**a["scores"], "write": None})
    assert classify(adhd_hi_iq, clean_gift)["types"] == ["ADHD"]
    # Explicit ASD & dysgraphia diagnoses are NEVER overwritten
    full = [dict(indices=dict.fromkeys(W4, 131), flags=[TWICE_DX, FLAGS[1], FLAGS[2]])]
    r = classify(a, full)
    assert "2E" in diagnosis_labels(a, full) and r["types"] == ["谱系", "读写障碍"]
    assert r["steps"]["signals"][3:5] == [1, 1]
    # Parent ASD diagnosis + questionnaire 2E + reading keeps [谱系, 2E] (reading ranks below S/E/B)
    asd_form = current_form()
    asd_form.pop("sources", None)
    asd_form["diagnoses"] = ["谱系/ASD"]
    asd_form["scores"].update({"logic": 4, "word": 4, "read": 4, "write": 4})
    asd_form["detail"].update({
        "logic": ["找图形规律"],
        "word": ["应用题"],
        "read": ["漏读", "猜读"],
        "write": ["字迹难辨", "影响做题"],
    })
    res_asd = classify(asd_form)
    assert res_asd["types"] == ["谱系", "2E"]
    assert res_asd["twicePair"] == {"strong": "逻辑推理", "weak": "文字理解", "label": "逻辑推理强 / 文字理解弱"}


def test_zaohui_default_rule_and_2e_backend_twice_pair(monkeypatch):
    from evidence import resolve_twice_pair

    # 1. 早慧 requires neither IQ nor high grades when no other problem matches
    low_score = current_form()
    low_score["math"] = "70～89 分"
    low_score["chinese"] = "70～89 分"
    assert classify(low_score)["types"] == ["天赋"]

    very_low = current_form()
    very_low["math"] = "40～69 分"
    very_low["scores"]["word"] = 3
    very_low["detail"]["word"] = ["应用题"]
    assert classify(very_low)["types"] == ["天赋"]

    preschool = current_form()
    preschool["grade"] = "大班"
    preschool["math"] = preschool["chinese"] = OPT["grades"][4]
    assert classify(preschool)["types"] == ["天赋"]

    # 2. 2E two-dimension extraction across WISC, manual WISC, semantic, oral, and uneven paths
    wisc_res = classify(
        current_form(),
        [dict(indices={"言语理解": 128, "知觉推理": 110, "工作记忆": 94, "加工速度": 84}, flags=[])],
    )
    assert wisc_res["types"] == ["2E"]
    assert wisc_res["twicePair"]["strong"] == "言语理解"
    assert wisc_res["twicePair"]["weak"] == "加工速度"
    assert wisc_res["twicePair"]["label"] == "言语理解强 / 加工速度弱"
    assert "128" in wisc_res["twicePair"]["detail"] and "84" in wisc_res["twicePair"]["detail"]

    manual_form = current_form()
    manual_form.update(highName="VCI", high=124, lowName="WMI", low=86)
    manual_res = classify(manual_form)
    assert manual_res["types"] == ["2E"]
    assert manual_res["twicePair"]["label"] == "言语理解强 / 工作记忆弱"

    sem_lang = current_form()
    sem_lang["scores"].update(logic=4, express=4, listen=4)
    sem_lang["detail"].update(
        logic=[ITEMS["logic"]["choices"][0]],
        express=[ITEMS["express"]["choices"][0]],
    )
    assert classify(sem_lang)["twicePair"]["label"] == "逻辑推理强 / 听说表达弱"

    oral_quiz = current_form()
    oral_quiz["math"] = OPT["grades"][4]
    oral_quiz["quiz"] = "做完一半左右"
    oral_quiz["scores"]["word"] = 1
    assert classify(oral_quiz)["twicePair"]["label"] == "应用题理解强 / 课堂小测弱"

    uneven_form = current_form()
    uneven_form["math"] = "90 分及以上"
    uneven_form["scores"].update(write=4, forget=4, calc=1, express=1, listen=1)
    uneven_form["detail"].update(write=["写字极慢"], forget=["常忘记所学"])
    assert classify(uneven_form)["twicePair"]["label"] == "数学成绩强 / 书写与记忆弱"

    # 3. Historical 2E record without persisted twicePair resolves dynamically for teachers only
    legacy_payload = {
        "answers": sem_lang,
        "result": {"types": ["2E"], "sub": "偏爱逻辑推理，理解文字或组织语言较吃力", "evidence": [], "facts": [], "flags": []},
        "verifiedReports": [],
        "files": [],
    }
    assert resolve_twice_pair(legacy_payload)["label"] == "逻辑推理强 / 听说表达弱"

    # 4. API end-to-end: teacher roster + detail + history show twicePair; parent view never leaks it
    parent = client()
    parent.headers["X-Profile-IP"] = "192.0.2.211"
    post(parent, "enter", {"phone": "19900008811", "nickname": "双项测试"})
    rid = post(parent, "submit", {"answers": manual_form, "files": [], "verified": [], "requestId": uuid.uuid4().hex})["id"]
    parent_read = post(parent, "read", {"id": rid})
    assert "twicePair" not in str(parent_read)
    assert [r["name"] for r in parent_read["roles"]] == ["2E（双重特殊）"]

    account = dict(login="teacher", name="教师", epoch=1, browser="test")
    monkeypatch.setattr(app, "verify_teacher", lambda *_: ("test-2e", account))
    teacher = client()
    post(teacher, "teacher", {"login": "teacher"})
    q_rows = post(teacher, "history", {"teacher": True, "query": "双项测试", "grouped": True})["rows"]
    assert q_rows and q_rows[0]["twicePair"]["label"] == "言语理解强 / 工作记忆弱"
    t_read = post(teacher, "read", {"teacher": True, "query": "双项测试", "grouped": True, "id": rid})
    assert t_read["result"]["twicePair"]["label"] == "言语理解强 / 工作记忆弱"
    assert t_read["recordHistory"][0]["twicePair"]["label"] == "言语理解强 / 工作记忆弱"
    preview = post(teacher, "read", {"teacher": True, "query": "双项测试", "grouped": True, "id": rid, "familyPreview": True})
    assert "twicePair" not in str(preview)


def test_numeric_observation_preserves_page_but_not_contact_numbers():
    fields = dict(valid=True, complexity=8, detail=7, features=["多栋建筑"])
    note = "画面有3层建筑，门窗逐一排列。"
    assert advice.parse_artwork(dict(fields, observation=note))["observation"] == note
    assert "observation" not in advice.parse_artwork(dict(fields, observation="画面有12345678个小点。"))


def test_api_script_caching_voting_and_parent_isolation(monkeypatch):
    import speech_gen

    parent, t1, t2 = client(), client(), client()
    phone = "19900007788"
    post(parent, "enter", {"phone": phone, "nickname": "话术测试娃"})
    ans = current_form()
    ans["scores"].update({"focus": 4, "start": 4, "write": 4, "calc": 3, "mood": 3})
    ans["detail"].update({
        "focus": ["学习任务", "生活任务"],
        "start": ["学习任务"],
        "write": ["写字极慢", "字迹难辨", "影响做题"],
        "calc": ["前面算得好，后面正确率大幅下降"],
        "mood": ["学习时焦虑"],
    })
    ans.pop("sources", None)
    ans["diagnoses"] = ["ADHD"]
    ans["attention"] = "明确诊断"
    monkeypatch.setattr(app, "recommend", lambda *a, **kw: None)
    rid = post(parent, "submit", {"answers": ans, "requestId": uuid.uuid4().hex})["id"]

    # Parent read NEVER includes Part 1 typeScripts or Part 2 studentScript
    p_read = post(parent, "read", {"id": rid})
    assert "typeScripts" not in p_read
    assert "studentScript" not in p_read
    assert "studentScriptPending" not in p_read
    post(parent, "script", {"teacher": True, "id": rid, "phone": phone}, 401)
    post(parent, "speech-vote", {"paraId": "C002:0", "vote": 1}, 401)

    # Two distinct teacher accounts
    monkeypatch.setattr(
        app,
        "verify_teacher",
        lambda req, login: (
            "101" if login == "教师甲" else "102",
            dict(name=login, login=login, epoch="1", browser="b"),
        ),
    )
    post(t1, "teacher", {"login": "教师甲"})
    post(t2, "teacher", {"login": "教师乙"})

    # Teacher familyPreview NEVER exposes speech scripts
    fp = post(t1, "read", {"teacher": True, "phone": phone, "id": rid, "familyPreview": True})
    assert "typeScripts" not in fp and "studentScript" not in fp and "studentScriptPending" not in fp

    # First teacher open: Part 1 present immediately, Part 2 pending
    r1 = post(t1, "read", {"teacher": True, "phone": phone, "id": rid})
    assert r1["typeScripts"] and [x["type"] for x in r1["typeScripts"]] == r1["result"]["types"]
    assert r1["studentScript"] is None
    assert r1["studentScriptPending"] is True

    call_count = 0
    picked_para = "C004:0"
    assert picked_para in speech_gen.PARA_INDEX

    def fake_eval(rec):
        nonlocal call_count
        call_count += 1
        return {
            "supported": True,
            "version": speech_gen.SCRIPT_VERSION,
            "generatedAt": app.stamp(),
            "model": "mock",
            "matchedTags": [{"id": "type:ADHD", "label": "ADHD", "category": "type", "highlighted": True, "signals": ["ADHD"]}],
            "evaluatedCount": 5,
            "items": [
                {
                    "entryId": "C004",
                    "tagId": "trait:attention_start",
                    "tagLabel": "专注、启动与收尾弱",
                    "tagCategory": "trait",
                    "shortTitle": "三五分钟断线与执行负荷",
                    "entryTitle": speech_gen.ENTRY_BY_ID["C004"]["title"],
                    "kind": "cross",
                    "confidence": "high",
                    "highGrade": "high",
                    "gradeLabel": "高·高",
                    "evidence": ["分心选了“严重”"],
                    "reason": "直击分心痛点",
                    "paragraphs": [speech_gen._para_payload(picked_para)],
                }
            ],
        }

    monkeypatch.setattr(app, "evaluate_student_script", fake_eval)

    # First /api/script generates once and caches encrypted in vault.sqlite
    s1 = post(t1, "script", {"teacher": True, "phone": phone, "id": rid})
    assert call_count == 1
    assert s1["supported"] is True and s1["items"][0]["paragraphs"][0]["id"] == picked_para

    # Second /api/script hits cache without calling model again
    s2 = post(t2, "script", {"teacher": True, "phone": phone, "id": rid})
    assert call_count == 1
    assert s2["items"][0]["paragraphs"][0]["id"] == picked_para

    # Subsequent /api/read returns cached studentScript directly (no pending!)
    r2 = post(t1, "read", {"teacher": True, "phone": phone, "id": rid})
    assert r2["studentScriptPending"] is False
    assert r2["studentScript"]["items"][0]["paragraphs"][0]["id"] == picked_para

    # Regenerate invokes model again
    post(t1, "script", {"teacher": True, "phone": phone, "id": rid, "regenerate": True})
    assert call_count == 2

    # Paragraph voting: Teacher 1 votes up, Teacher 2 votes down, counts sync EVERYWHERE
    part1_para = r1["typeScripts"][0]["sections"][0]["paragraphs"][0]["id"]
    v1 = post(t1, "speech-vote", {"paraId": part1_para, "vote": 1})
    assert v1 == {"paraId": part1_para, "up": 1, "down": 0, "mine": 1}
    v2 = post(t2, "speech-vote", {"paraId": part1_para, "vote": -1})
    assert v2 == {"paraId": part1_para, "up": 1, "down": 1, "mine": -1}

    # Teacher 2 mine=-1 verified in /api/guide, /api/speeches, and /api/read
    guide_t2 = post(t2, "guide")
    g_paras = [
        p
        for g in guide_t2
        for s in g["script"]["sections"]
        for p in s["paragraphs"]
        if p["id"] == part1_para
    ]
    assert g_paras and all((p["up"], p["down"], p["mine"]) == (1, 1, -1) for p in g_paras)

    cat_t1 = post(t1, "speeches")
    c_paras = [p for e in cat_t1["entries"] for p in e["paragraphs"] if p["id"] == part1_para]
    assert c_paras and all((p["up"], p["down"], p["mine"]) == (1, 1, 1) for p in c_paras)

    r_t2 = post(t2, "read", {"teacher": True, "phone": phone, "id": rid})
    r_paras = [
        p
        for ts in r_t2["typeScripts"]
        for s in ts["sections"]
        for p in s["paragraphs"]
        if p["id"] == part1_para
    ]
    assert r_paras and all((p["up"], p["down"], p["mine"]) == (1, 1, -1) for p in r_paras)

    # Vote on Part 2 paragraph also syncs to /api/read
    post(t1, "speech-vote", {"paraId": picked_para, "vote": 1})
    r_t1 = post(t1, "read", {"teacher": True, "phone": phone, "id": rid})
    assert r_t1["studentScript"]["items"][0]["paragraphs"][0]["up"] == 1
    assert r_t1["studentScript"]["items"][0]["paragraphs"][0]["mine"] == 1

    # Toggle vote off back to 0
    v_off = post(t1, "speech-vote", {"paraId": part1_para, "vote": 0})
    assert v_off == {"paraId": part1_para, "up": 0, "down": 1, "mine": 0}

    # Validation rejects unknown paraId and invalid vote values (including booleans)
    post(t1, "speech-vote", {"paraId": "NOPE:99", "vote": 1}, 422)
    post(t1, "speech-vote", {"paraId": part1_para, "vote": True}, 422)
    post(t1, "speech-vote", {"paraId": part1_para, "vote": 2}, 422)

    # Model outage returns 503 and does NOT overwrite or cache failure
    def broken_eval(rec):
        raise RuntimeError("down")

    monkeypatch.setattr(app, "evaluate_student_script", broken_eval)
    post(t1, "script", {"teacher": True, "phone": phone, "id": rid, "regenerate": True}, 503)

    # Deleting the record also removes its cached script row
    post(parent, "remove", {"id": rid})
    with app.db() as con:
        assert con.execute("SELECT 1 FROM scripts WHERE record_id=?", (rid,)).fetchone() is None


def test_legacy_explanations_keep_answers_and_drop_source_labels():
    reason = "旧表情绪、表达与漏读符合原组合，需核同伴互动。"
    result = dict(
        types=["谱系"], evidence=[reason], facts=["情绪 0 分"],
        steps={"checks": [{"reason": reason}]}, flags=[],
    )
    view = app.teacher_result_view(result)
    assert view["evidence"][0] == view["steps"]["checks"][0]["reason"]
    assert "旧表" not in view["evidence"][0] and "同伴互动" in view["evidence"][0]
    assert view["facts"] == ["情绪 0 分"] and view["types"] == result["types"]
    assert result["evidence"][0] == result["steps"]["checks"][0]["reason"] == reason


def test_parent_multi_child_household_login_switch_and_stranger_isolation(monkeypatch):
    parent = client()
    parent.headers["X-Profile-IP"] = "192.0.2.221"
    phone = "13800138221"
    # 1. Brand-new household logs in with first child 大宝 and submits
    post(parent, "enter", {"phone": phone, "nickname": "大宝"})
    a1 = dict(diagnosis_form(), grade="三年级", attention="明确诊断")
    r1 = post(parent, "submit", {"requestId": uuid.uuid4().hex, "answers": a1, "nickname": "大宝", "files": []})
    h1 = post(parent, "history")
    assert [c["name"] for c in h1["children"]] == ["大宝"]
    assert h1["children"][0]["current"] is True

    # 2. Upload a draft report, then submit under second child 二宝 (same session switches cleanly!)
    doc = z(
        "word/document.xml",
        '<w:document xmlns:w="urn:test"><w:body>'
        '<w:p><w:r><w:t>临床诊断：ASD</w:t></w:r></w:p></w:body></w:document>',
    )
    up = parent.post(
        app.API + "file",
        data={"kind": "report", "guardian": "true", "scale": "four-v2"},
        files={"file": ("dx.docx", doc)},
    )
    assert up.status_code == 200
    fid = up.json()["id"]
    a2 = dict(diagnosis_form("谱系/ASD"), grade="一年级")
    resp2 = parent.post(
        app.API + "submit",
        json={"requestId": uuid.uuid4().hex, "answers": a2, "nickname": "二宝", "files": [fid], "verified": [f"{fid}:0"]},
    )
    assert resp2.status_code == 200
    assert resp2.json()["name"] == "二宝"
    assert "x-profile-context" in resp2.headers
    parent.headers["X-Profile-Context"] = resp2.headers["X-Profile-Context"]
    assert resume_as(parent, "parent").json()["name"] == "二宝"
    # Draft attachment transferred cleanly to 二宝
    r2_read = post(parent, "read", {"id": resp2.json()["id"]})
    assert r2_read["name"] == "二宝" and [f["id"] for f in r2_read["files"]] == [fid]

    # 3. On a brand-new device, logging in with EITHER 大宝 OR 二宝 sees BOTH children!
    for chosen in ("大宝", "二宝"):
        fresh = client()
        fresh.headers["X-Profile-IP"] = "192.0.2.222"
        post(fresh, "enter", {"phone": phone, "nickname": chosen})
        h = post(fresh, "history")
        names_seen = {c["name"] for c in h["children"]}
        assert names_seen == {"大宝", "二宝"}
        cur = [c["name"] for c in h["children"] if c["current"]]
        assert cur == [chosen]

    # 4. A stranger on a new device guessing an unrecorded nickname CANNOT enumerate 大宝/二宝
    stranger = client()
    stranger.headers["X-Profile-IP"] = "192.0.2.223"
    post(stranger, "enter", {"phone": phone, "nickname": "陌生猜名"})
    hs = post(stranger, "history")
    assert hs["children"] == [] and hs["rows"] == []
    # Even if stranger submits a dummy evaluation and logs in again, still isolated from 大宝/二宝!
    post(stranger, "submit", {"requestId": uuid.uuid4().hex, "answers": diagnosis_form(), "nickname": "陌生猜名", "files": []})
    stranger2 = client()
    stranger2.headers["X-Profile-IP"] = "192.0.2.224"
    post(stranger2, "enter", {"phone": phone, "nickname": "陌生猜名"})
    hs2 = post(stranger2, "history")
    assert [c["name"] for c in hs2["children"]] == ["陌生猜名"]


def test_teacher_unified_search_grouped_roster_and_record_history(monkeypatch):
    parent = client()
    parent.headers["X-Profile-IP"] = "192.0.2.225"
    phone = "13800138225"
    post(parent, "enter", {"phone": phone, "nickname": "明轩"})
    old_form = dict(diagnosis_form("谱系/ASD"), grade="大班")
    r_old = post(parent, "submit", {"requestId": uuid.uuid4().hex, "answers": old_form, "nickname": "明轩", "files": []})
    new_form = dict(diagnosis_form(), grade="三年级", attention="明确诊断")
    r_new = post(parent, "submit", {"requestId": uuid.uuid4().hex, "answers": new_form, "nickname": "明轩", "files": []})
    sib_form = dict(diagnosis_form(), grade="一年级")
    r_sib = post(parent, "submit", {"requestId": uuid.uuid4().hex, "answers": sib_form, "nickname": "明悦", "files": []})

    # Seed one simulated P099 record for nickname search coverage
    with app.db() as con:
        con.execute(
            "INSERT OR REPLACE INTO owners VALUES(?,?,?,?)",
            ("survey-v5:P099", "sim-hash-099", "sim-fam-099", app.seal("P099")),
        )
        con.execute(
            "INSERT OR REPLACE INTO records VALUES(?,?,?,?)",
            ("sim-rec-099", "survey-v5:P099", app.stamp(), app.seal({"answers": diagnosis_form(), "result": {"types": ["2E"], "facts": [], "evidence": [], "flags": [], "steps": {}}, "files": [], "verifiedReports": [], "works": [], "simulation": {"id": "P099"}})),
        )

    teacher = client()
    teacher.headers["X-Profile-IP"] = "192.0.2.226"
    staff = dict(name="合审教师", login="合审教师", epoch="1", browser="b")
    monkeypatch.setattr(app, "verify_teacher", lambda *a, **kw: ("staff-q", staff))
    post(teacher, "teacher", {"login": "合审教师"})

    # 1. Grouped recent list collapses 明轩 into 1 row with count=2, keeps sibling 明悦 separate
    recent = post(teacher, "history", {"teacher": True, "recent": True, "grouped": True})
    by_name = {r["name"]: r for r in recent["rows"]}
    assert by_name["明轩"]["id"] == r_new["id"] and by_name["明轩"]["count"] == 2
    assert by_name["明轩"]["grade"] == "三年级"
    assert by_name["明悦"]["id"] == r_sib["id"] and by_name["明悦"]["count"] == 1

    # 2. Unified search by full phone (+86/dash), partial phone suffix, Chinese nickname substring, and lowercase p099
    for q, expected_names in (
        ("+86 138-0013-8225", {"明轩", "明悦"}),
        ("8225", {"明轩", "明悦"}),
        ("明", {"明轩", "明悦"}),
        ("明轩", {"明轩"}),
        ("p099", {"P099"}),
    ):
        found = post(teacher, "history", {"teacher": True, "query": q, "grouped": True})
        assert {r["name"] for r in found["rows"]} == expected_names, (q, found["rows"])
    p099_row = post(teacher, "history", {"teacher": True, "query": "p099", "grouped": True})["rows"][0]
    assert p099_row["phone"] is None

    # 3. Detail read returns recordHistory (newest -> oldest) and allows switching to older record under both recent+grouped & query+grouped
    detail_new = post(teacher, "read", {"teacher": True, "recent": True, "grouped": True, "id": r_new["id"]})
    assert [h["id"] for h in detail_new["recordHistory"]] == [r_new["id"], r_old["id"]]
    assert detail_new["answers"]["grade"] == "三年级"

    detail_old = post(teacher, "read", {"teacher": True, "query": "明轩", "grouped": True, "id": r_old["id"]})
    assert detail_old["id"] == r_old["id"] and detail_old["answers"]["grade"] == "大班"
    assert [h["id"] for h in detail_old["recordHistory"]] == [r_new["id"], r_old["id"]]


def test_parent_engagement_tracking_and_teacher_visibility(monkeypatch):
    t = [1800100000]
    monkeypatch.setattr(app, "stamp", lambda: t[0])

    # 1. Anonymous and teacher sessions cannot post parent activity
    anon = client()
    anon.headers["X-Profile-IP"] = "192.0.2.230"
    post(anon, "activity", {"delta": 10}, 401)

    teacher = client()
    teacher.headers["X-Profile-IP"] = "192.0.2.231"
    staff = dict(name="统计教师", login="统计教师", epoch="1", browser="b")
    monkeypatch.setattr(app, "verify_teacher", lambda *a, **kw: ("staff-eng", staff))
    post(teacher, "teacher", {"login": "统计教师"})
    post(teacher, "activity", {"delta": 10}, 401)

    # 2. Parent login & input validation + pre-submission resultVisit ignored
    parent = client()
    parent.headers["X-Profile-IP"] = "192.0.2.232"
    phone = "13800138232"
    post(parent, "enter", {"phone": phone, "nickname": "乐宇"})
    for bad in (-1, 121, True, "10"):
        post(parent, "activity", {"delta": bad}, 422)

    # Pre-submission: heartbeat credits online time, but resultVisit does NOT count before a record exists
    post(parent, "activity", {"delta": 25, "resultVisit": True})
    t[0] += 20
    # Wall-clock clamp: advancing 20s and sending delta=100 credits at most 23s (20+3)
    post(parent, "activity", {"delta": 100})

    # Submit 乐宇 with remaining 10s un-flushed activeSeconds (advance 12s so wall-clock allows 10s)
    t[0] += 12
    r_big = post(
        parent,
        "submit",
        {
            "requestId": uuid.uuid4().hex,
            "answers": diagnosis_form(),
            "nickname": "乐宇",
            "files": [],
            "activeSeconds": 10,
        },
    )
    # First real result visit counts (+1); duplicate within 30s is deduped
    post(parent, "activity", {"resultVisit": True, "childName": "乐宇"})
    t[0] += 10
    post(parent, "activity", {"resultVisit": True, "childName": "乐宇"})
    # After 30s cooldown, revisiting counts (+1 => 2)
    t[0] += 35
    post(parent, "activity", {"resultVisit": True, "childName": "乐宇"})

    # 3. Multi-child: submit 乐欣 with 90s held draft activeSeconds; credit 乐宇 from 乐欣 session
    r_small = post(
        parent,
        "submit",
        {
            "requestId": uuid.uuid4().hex,
            "answers": diagnosis_form(),
            "nickname": "乐欣",
            "files": [],
            "activeSeconds": 90,
        },
    )
    post(parent, "activity", {"resultVisit": True, "childName": "乐欣"})
    t[0] += 40
    post(parent, "activity", {"delta": 15, "resultVisit": True, "childName": "乐宇"})

    # 4. Stranger on same phone CANNOT target or probe 乐宇 via childName
    stranger = client()
    stranger.headers["X-Profile-IP"] = "192.0.2.233"
    post(stranger, "enter", {"phone": phone, "nickname": "外人"})
    post(stranger, "activity", {"delta": 10, "childName": "乐宇"}, 404)

    # 5. Teacher roster (recent+grouped & query+grouped) and record detail expose accurate stats
    expected_big_sec = 25 + 23 + 10 + 15  # 73s
    expected_big_vis = 3
    recent = post(teacher, "history", {"teacher": True, "recent": True, "grouped": True})
    by_name = {r["name"]: r for r in recent["rows"]}
    assert by_name["乐宇"]["onlineSeconds"] == expected_big_sec
    assert by_name["乐宇"]["resultVisits"] == expected_big_vis
    assert by_name["乐欣"]["onlineSeconds"] == 90
    assert by_name["乐欣"]["resultVisits"] == 1

    searched = post(teacher, "history", {"teacher": True, "query": phone, "grouped": True})
    by_q = {r["name"]: r for r in searched["rows"]}
    assert by_q["乐宇"]["onlineSeconds"] == expected_big_sec
    assert by_q["乐宇"]["resultVisits"] == expected_big_vis
    assert by_q["乐欣"]["onlineSeconds"] == 90
    assert by_q["乐欣"]["resultVisits"] == 1

    detail = post(teacher, "read", {"teacher": True, "recent": True, "grouped": True, "id": r_big["id"]})
    assert detail["engagement"]["onlineSeconds"] == expected_big_sec
    assert detail["engagement"]["resultVisits"] == expected_big_vis

    # 6. Family preview and parent read NEVER expose engagement stats
    preview = post(
        teacher,
        "read",
        {"teacher": True, "recent": True, "grouped": True, "familyPreview": True, "id": r_big["id"]},
    )
    assert "engagement" not in preview
    parent_read = post(parent, "read", {"id": r_small["id"]})
    assert "engagement" not in parent_read


def test_copy_counts_plain_flags_teacher_roles_and_admin_speech_edits(monkeypatch):
    import hashlib
    import types
    import speech_gen

    # Override local admin hash strictly for this unit test (no real password in test code)
    salt = "00112233445566778899aabbccddeeff"
    test_pwd = "unit-test-secret-99"
    dk = hashlib.pbkdf2_hmac("sha256", test_pwd.encode("utf-8"), bytes.fromhex(salt), 10000, dklen=32)
    monkeypatch.setenv("PROFILE_ADMIN_PASSWORD_HASH", f"pbkdf2_sha256:10000:{salt}:{dk.hex()}")

    # 1. Parent submits a record that triggers focus-with-ASD note ("不是明确的注意力障碍...")
    parent = client()
    parent.headers["X-Profile-IP"] = "192.0.2.241"
    phone = "13900119922"
    post(parent, "enter", {"phone": phone, "nickname": "明轩"})
    ans = current_form()
    ans.pop("sources", None)
    ans["diagnoses"] = ["谱系/ASD"]
    ans["scores"].update({"focus": 4, "forget": 3})
    ans["detail"].update({"focus": ["学习任务"], "forget": ["遗失物品"]})
    rec = post(parent, "submit", {"requestId": uuid.uuid4().hex, "answers": ans, "files": []})

    # 2. Regular teacher: sees roles cards & plain-Chinese flags, CANNOT edit speeches
    lux_uuid = "22222222-3333-4444-8555-666666666666"

    def fake_teacher_post(url, headers=None, json=None, **kw):
        login = (json or {}).get("login")
        if login == "lux":
            return httpx.Response(200, json={
                "schema_version": 1,
                "teacher": {
                    "identity_source": "pie_local",
                    "pie_teacher_id": lux_uuid,
                    "local_approved": True,
                    "name": "lux",
                    "active": True,
                    "blocked": False,
                    "epoch": 3,
                },
                "principal": {
                    "source": "pie_local",
                    "subject": "local:pie:" + lux_uuid,
                    "name": "lux",
                    "eligible": True,
                    "browser_verified": True,
                    "epoch": 3,
                },
            })
        return httpx.Response(200, json={
            "schema_version": 1,
            "teacher": {
                "stuhub_teacher_id": 701,
                "is_employed": True,
                "name": "合成教师",
                "active": True,
                "blocked": False,
                "epoch": 2,
            },
            "principal": {
                "source": "stuhub",
                "subject": "stuhub:701",
                "name": "合成教师",
                "eligible": True,
                "browser_verified": True,
                "epoch": 2,
            },
        })

    monkeypatch.setattr(app.app.state, "teacher_client", types.SimpleNamespace(post=fake_teacher_post), raising=False)
    regular = client()
    regular.headers["X-Profile-IP"] = "192.0.2.242"
    regular.cookies.set(app.BROWSER_COOKIE, "b" * 43)
    teacher_login_reply = post(regular, "teacher", {"login": "合成教师"})
    assert "isAdmin" not in teacher_login_reply
    detail = post(regular, "read", {"teacher": True, "recent": True, "grouped": True, "id": rec["id"]})
    assert detail["roles"] and detail["roles"][0]["name"] == "规则依赖"
    assert any(f.startswith("不是明确的注意力障碍") for f in detail["result"]["flags"])
    assert any(f.startswith("不是明确的学习记忆问题") for f in detail["result"]["flags"])

    # Historical flag wording translation on legacy saved strings
    legacy_view = app.teacher_result_view({
        "types": ["谱系"],
        "facts": [],
        "evidence": [],
        "flags": [
            "注意维持困难仍需支持，教学分组未把它另列一项。",
            "勾选了物品遗失，不能直接推断学过的内容记不住。",
            "多项表现尚不清楚，可以补充一次具体任务的表现。",
            "作品中暂未读到结构复杂或细节丰富的依据。",
            "主指数不全，不能据此判断整体偏低。",
            "最高和最低两项来自家长手填，未核原报告。",
            "最高和最低项未能配对到同一版韦氏的两项主指数。请核对名称和分数。",
            "多份韦氏指数不一致，逐份保留，待核实版本和日期。",
            "有报告未识别或未确认，已保留给老师查看，未用于自动分析。",
        ],
    })
    assert all(f.startswith("不是") for f in legacy_view["flags"])

    # Copy-as-useful increments cumulatively on every copy click and stays compatible with down toggle
    pid = detail["typeScripts"][0]["sections"][0]["paragraphs"][0]["id"]
    orig_text = speech_gen.PARA_INDEX[pid]["text"]
    r1 = post(regular, "speech-vote", {"paraId": pid, "vote": 1, "copy": True})
    assert (r1["up"], r1["down"], r1["mine"]) == (1, 0, 1)
    r2 = post(regular, "speech-vote", {"paraId": pid, "vote": 1, "copy": True})
    assert (r2["up"], r2["down"], r2["mine"]) == (2, 0, 1)
    r3 = post(regular, "speech-vote", {"paraId": pid, "vote": -1})
    assert (r3["up"], r3["down"], r3["mine"]) == (2, 1, -1)
    r4 = post(regular, "speech-vote", {"paraId": pid, "vote": 0})
    assert (r4["up"], r4["down"], r4["mine"]) == (2, 0, 0)

    # Regular teacher blocked from editing speeches
    post(regular, "speech-edit", {"paraId": pid, "action": "save", "text": "非法修改"}, 403)

    # 3. Local admin admindandan: password prompt -> wrong pwd -> right pwd -> isAdmin=True
    admin = client()
    admin.headers["X-Profile-IP"] = "192.0.2.243"
    need_pwd = post(admin, "teacher", {"login": "admindandan"}, 401)
    assert need_pwd["needPassword"] is True
    bad_pwd = post(admin, "teacher", {"login": "admindandan", "password": "wrong"}, 403)
    assert bad_pwd["badPassword"] is True
    admin_reply = post(admin, "teacher", {"login": "admindandan", "password": test_pwd})
    assert admin_reply["name"] == "admindandan" and admin_reply["isAdmin"] is True

    # Session resume keeps isAdmin=True
    resumed = admin.get(
        app.API + "session?role=teacher",
        headers={"X-Profile": "1", "Origin": app.ORIGIN},
    )
    assert resumed.status_code == 200 and resumed.json().get("isAdmin") is True

    # 4. Admin edits paragraph -> immediately visible across guide, speeches, and student read
    edited_text = "管理员修订后的新话术，用来测试跨页实时生效与回退第一版。"
    saved = post(admin, "speech-edit", {"paraId": pid, "action": "save", "text": edited_text})
    assert saved == {"paraId": pid, "text": edited_text, "edited": True}

    g = post(admin, "guide", {})
    found_g = [p for role in g for sec in role["script"]["sections"] for p in sec["paragraphs"] if p["id"] == pid]
    assert found_g and found_g[0]["text"] == edited_text and found_g[0]["edited"] is True

    cat = post(admin, "speeches", {})
    found_c = [p for e in cat["entries"] for p in e["paragraphs"] if p["id"] == pid]
    assert found_c and found_c[0]["text"] == edited_text and found_c[0]["edited"] is True

    read_after = post(regular, "read", {"teacher": True, "recent": True, "grouped": True, "id": rec["id"]})
    found_r = [p for ts in read_after["typeScripts"] for s in ts["sections"] for p in s["paragraphs"] if p["id"] == pid]
    assert found_r and found_r[0]["text"] == edited_text and found_r[0]["edited"] is True

    # 5. lux (via pie_local) also has admin permission and can revert back to permanent v1
    lux_client = client()
    lux_client.headers["X-Profile-IP"] = "192.0.2.244"
    lux_client.cookies.set(app.BROWSER_COOKIE, "a" * 43)
    lux_reply = post(lux_client, "teacher", {"login": "lux"})
    assert lux_reply["name"] == "lux" and lux_reply["isAdmin"] is True

    reverted = post(lux_client, "speech-edit", {"paraId": pid, "action": "revert"})
    assert reverted == {"paraId": pid, "text": orig_text, "edited": False}
    cat2 = post(admin, "speeches", {})
    found_c2 = [p for e in cat2["entries"] for p in e["paragraphs"] if p["id"] == pid]
    assert found_c2 and found_c2[0]["text"] == orig_text and found_c2[0]["edited"] is False

    # 6. Rotating admin password hash immediately invalidates old admindandan session
    monkeypatch.setenv("PROFILE_ADMIN_PASSWORD_HASH", f"pbkdf2_sha256:10000:{salt}:{'ff'*32}")
    post(admin, "speeches", {}, 403)


def test_parent_single_result_priority_confidence_and_teacher_primary_first(monkeypatch):
    import types
    import roles

    # 1. Pure unit checks on confidence tiers & tie-break priority (A > B > G > E > S > R)
    # Tier 3 ASD diagnosis beats Tier 2 manual 2E
    res_asd_2e = {
        "types": ["2E", "谱系"],
        "steps": {"spectrum": "parent", "support": {"谱系": [{"other": ["diagnoses"]}]}},
    }
    rec_asd_2e = {"answers": {"diagnoses": ["谱系/ASD"], "scores": {"focus": 2}}}
    assert roles.type_confidence("谱系", res_asd_2e, rec_asd_2e) == 3
    assert roles.type_confidence("2E", res_asd_2e, rec_asd_2e) == 2
    assert roles.order_types_for_display(res_asd_2e, rec_asd_2e) == ["谱系", "2E"]
    assert roles.parent_names(res_asd_2e, rec_asd_2e) == ["规则依赖"]

    # Tier 3 verified WISC 2E beats Tier 1 indirect-contrast ASD
    res_wisc_2e_asd = {
        "types": ["谱系", "2E"],
        "steps": {"spectrum": "contrast", "support": {"2E": [{"other": ["report"]}]}},
    }
    rec_wisc_2e_asd = {"answers": {}, "verifiedReports": [{"indices": {"VCI": 122, "WMI": 88}}]}
    assert roles.type_confidence("2E", res_wisc_2e_asd, rec_wisc_2e_asd) == 3
    assert roles.type_confidence("谱系", res_wisc_2e_asd, rec_wisc_2e_asd) == 1
    assert roles.order_types_for_display(res_wisc_2e_asd, rec_wisc_2e_asd) == ["2E", "谱系"]
    assert roles.parent_names(res_wisc_2e_asd, rec_wisc_2e_asd) == ["2E（双重特殊）"]

    # Tied Tier 2: ADHD (focus=4) + 2E -> 注意力障碍 wins by fixed priority A > B > G > E > S > R
    res_tie_a_e = {"types": ["2E", "ADHD"], "steps": {"attention": "scale"}}
    rec_tie_a_e = {"answers": {"scale": "four-v2", "scores": {"focus": 4}}}
    assert roles.type_confidence("ADHD", res_tie_a_e, rec_tie_a_e) == 2
    assert roles.type_confidence("2E", res_tie_a_e, rec_tie_a_e) == 2
    assert roles.order_types_for_display(res_tie_a_e, rec_tie_a_e) == ["ADHD", "2E"]
    assert roles.parent_names(res_tie_a_e, rec_tie_a_e) == ["注意力障碍"]

    # Tied Tier 2: 谱系 (art) + 2E -> 2E wins by fixed priority E > S
    res_tie_s_e = {"types": ["谱系", "2E"], "steps": {"spectrum": "art"}, "art": True}
    assert roles.order_types_for_display(res_tie_s_e, {"answers": {}}) == ["2E", "谱系"]
    assert roles.parent_names(res_tie_s_e, {"answers": {}}) == ["2E（双重特殊）"]

    # Tied Tier 2: 边缘智力 + 2E -> 迁移性障碍 wins by fixed priority B > E
    res_tie_b_e = {"types": ["2E", "边缘智力"], "steps": {}}
    assert roles.order_types_for_display(res_tie_b_e, {"answers": {}}) == ["边缘智力", "2E"]
    assert roles.parent_names(res_tie_b_e, {"answers": {}}) == ["迁移性障碍"]

    # 2. End-to-end API verification with a 2-type child: ASD diagnosis (Tier 3) + 2E WISC gap (Tier 2 manual)
    monkeypatch.setattr(advice, "chat", lambda *_: {})
    parent = client()
    parent.headers["X-Profile-IP"] = "192.0.2.245"
    phone = "13900117701"
    post(parent, "enter", {"phone": phone, "nickname": "双型娃"})
    ans = current_form()
    ans.pop("sources", None)
    ans["diagnoses"] = ["谱系/ASD"]
    ans["highName"] = "言语理解"
    ans["high"] = 124
    ans["lowName"] = "工作记忆"
    ans["low"] = 92
    rec = post(parent, "submit", {"requestId": uuid.uuid4().hex, "answers": ans, "files": []})

    # Parent side ALWAYS receives strictly ONE card with spaced paragraphs
    p_hist = post(parent, "history", {})
    assert len(p_hist["latest"]) == 1
    assert p_hist["latest"][0]["name"] == "规则依赖"
    assert "\n\n" in p_hist["latest"][0]["story"]
    assert len(p_hist["rows"][0]["roles"]) == 1
    assert p_hist["rows"][0]["roles"] == ["规则依赖"]
    assert [r["name"] for r in p_hist["children"][0]["roles"]] == ["规则依赖"]

    p_read = post(parent, "read", {"id": rec["id"]})
    assert len(p_read["roles"]) == 1
    assert p_read["roles"][0]["name"] == "规则依赖"
    assert "\n\n" in p_read["roles"][0]["story"]

    # Teacher side keeps BOTH types, with parent-shown type FIRST across roster, detail, and familyPreview
    def fake_staff_post(url, headers=None, json=None, **kw):
        return httpx.Response(200, json={
            "schema_version": 1,
            "teacher": {"stuhub_teacher_id": 702, "is_employed": True, "name": "双型测试老师", "active": True, "blocked": False, "epoch": 1},
            "principal": {"source": "stuhub", "subject": "stuhub:702", "name": "双型测试老师", "eligible": True, "browser_verified": True, "epoch": 1},
        })

    monkeypatch.setattr(app.app.state, "teacher_client", types.SimpleNamespace(post=fake_staff_post), raising=False)
    teacher = client()
    teacher.headers["X-Profile-IP"] = "192.0.2.246"
    teacher.cookies.set(app.BROWSER_COOKIE, "c" * 43)
    post(teacher, "teacher", {"login": "双型测试老师"})

    t_roster = post(teacher, "history", {"teacher": True, "query": phone, "grouped": True})
    t_row = next(r for r in t_roster["rows"] if r["id"] == rec["id"])
    assert t_row["types"] == ["谱系", "2E"]

    t_detail = post(teacher, "read", {"teacher": True, "query": phone, "grouped": True, "id": rec["id"]})
    assert t_detail["result"]["types"] == ["谱系", "2E"]
    assert [r["name"] for r in t_detail["roles"]] == ["规则依赖", "2E（双重特殊）"]
    assert [ts["type"] for ts in t_detail["typeScripts"]] == ["谱系", "2E"]

    # Family preview mirrors parent side: strictly ONE card
    preview = post(
        teacher,
        "read",
        {"teacher": True, "query": phone, "grouped": True, "familyPreview": True, "id": rec["id"]},
    )
    assert len(preview["roles"]) == 1
    assert preview["roles"][0]["name"] == "规则依赖"


def test_role_description_admin_edit_syncs_guide_parent_and_chat(monkeypatch):
    import hashlib
    import types
    import chat_ai
    import roles

    salt = "11223344556677889900aabbccddeeff"
    test_pwd = "role-edit-secret-42"
    dk = hashlib.pbkdf2_hmac("sha256", test_pwd.encode("utf-8"), bytes.fromhex(salt), 10000, dklen=32)
    monkeypatch.setenv("PROFILE_ADMIN_PASSWORD_HASH", f"pbkdf2_sha256:10000:{salt}:{dk.hex()}")
    monkeypatch.setattr(advice, "chat", lambda *_: {})

    # Parent submits an ADHD record
    parent = client()
    parent.headers["X-Profile-IP"] = "192.0.2.247"
    phone = "13900117702"
    post(parent, "enter", {"phone": phone, "nickname": "改稿娃"})
    ans = current_form()
    ans.pop("sources", None)
    ans["diagnoses"] = []
    ans["attention"] = "明确诊断"
    ans["scores"]["write"] = None
    rec = post(parent, "submit", {"requestId": uuid.uuid4().hex, "answers": ans, "files": []})

    def fake_staff_post(url, headers=None, json=None, **kw):
        return httpx.Response(200, json={
            "schema_version": 1,
            "teacher": {"stuhub_teacher_id": 703, "is_employed": True, "name": "普通审稿师", "active": True, "blocked": False, "epoch": 1},
            "principal": {"source": "stuhub", "subject": "stuhub:703", "name": "普通审稿师", "eligible": True, "browser_verified": True, "epoch": 1},
        })

    monkeypatch.setattr(app.app.state, "teacher_client", types.SimpleNamespace(post=fake_staff_post), raising=False)
    regular = client()
    regular.headers["X-Profile-IP"] = "192.0.2.248"
    regular.cookies.set(app.BROWSER_COOKIE, "d" * 43)
    post(regular, "teacher", {"login": "普通审稿师"})
    post(regular, "speech-edit", {"paraId": "ROLE:ADHD", "action": "save", "text": "越权修改"}, 403)

    admin = client()
    admin.headers["X-Profile-IP"] = "192.0.2.249"
    post(admin, "teacher", {"login": "admindandan", "password": test_pwd})

    new_role_copy = "第一段：注意力窗口偏短，需要短节拍任务。\n\n第二段：用清晰的分段节奏保护信心。\n\n底句：核心是短时高频，不靠硬撑。"
    saved = post(admin, "speech-edit", {"paraId": "ROLE:ADHD", "action": "save", "text": new_role_copy})
    assert saved == {"paraId": "ROLE:ADHD", "text": new_role_copy, "edited": True}

    # 1. Guide first block reflects edit
    g = post(admin, "guide", {})
    adhd_g = next(item for item in g if item["type"] == "ADHD")
    assert adhd_g["roleEditId"] == "ROLE:ADHD" and adhd_g["roleEdited"] is True
    assert adhd_g["story"] == "第一段：注意力窗口偏短，需要短节拍任务。\n\n第二段：用清晰的分段节奏保护信心。"
    assert adhd_g["practice"] == "底句：核心是短时高频，不靠硬撑。"

    # 2. Parent page & familyPreview & teacher detail immediately reflect edit
    p_hist = post(parent, "history", {})
    assert p_hist["latest"][0]["story"] == adhd_g["story"]
    assert p_hist["latest"][0]["practice"] == adhd_g["practice"]
    p_read = post(parent, "read", {"id": rec["id"]})
    assert p_read["roles"][0]["story"] == adhd_g["story"]
    t_detail = post(regular, "read", {"teacher": True, "query": phone, "grouped": True, "id": rec["id"]})
    assert t_detail["roles"][0]["story"] == adhd_g["story"]
    t_preview = post(regular, "read", {"teacher": True, "query": phone, "grouped": True, "familyPreview": True, "id": rec["id"]})
    assert t_preview["roles"][0]["story"] == adhd_g["story"]

    # 3. AI chat core knowledge automatically picks up the edited copy
    kb = chat_ai._core_knowledge_block(app.speech_overrides())
    assert "第一段：注意力窗口偏短，需要短节拍任务。" in kb

    # 4. Revert restores exact permanent v1
    reverted = post(admin, "speech-edit", {"paraId": "ROLE:ADHD", "action": "revert"})
    assert reverted == {"paraId": "ROLE:ADHD", "text": roles.ROLE_EDIT_ORIGINALS["ROLE:ADHD"], "edited": False}
    g2 = post(admin, "guide", {})
    adhd_g2 = next(item for item in g2 if item["type"] == "ADHD")
    assert adhd_g2["roleEdited"] is False and adhd_g2["story"] == roles.ROLES["ADHD"][3]


def test_teacher_ai_chat_student_phone_nickname_and_multimodal_images(monkeypatch):
    import base64
    import io
    import types
    from PIL import Image
    import chat_ai

    monkeypatch.setattr(advice, "chat", lambda *_: {})

    # Prepare 1-child phone and 2-child phone records
    p_single = client()
    p_single.headers["X-Profile-IP"] = "192.0.2.250"
    phone_one = "13900118866"
    post(p_single, "enter", {"phone": phone_one, "nickname": "单宝"})
    ans_one = current_form()
    ans_one.pop("sources", None)
    ans_one["diagnoses"] = []
    ans_one["attention"] = "明确诊断"
    ans_one["scores"]["focus"] = 4
    ans_one["detail"]["focus"] = ["学习任务"]
    ans_one["math"] = "70～89 分"
    rec_one = post(p_single, "submit", {"requestId": uuid.uuid4().hex, "answers": ans_one, "files": []})

    p_multi = client()
    p_multi.headers["X-Profile-IP"] = "192.0.2.251"
    phone_two = "13900118877"
    post(p_multi, "enter", {"phone": phone_two, "nickname": "乐宇"})
    ans_a = current_form()
    ans_a.pop("sources", None)
    ans_a["diagnoses"] = ["谱系/ASD"]
    rec_a = post(p_multi, "submit", {"requestId": uuid.uuid4().hex, "answers": ans_a, "files": []})
    ans_b = current_form()
    ans_b.pop("sources", None)
    ans_b["diagnoses"] = []
    ans_b["grade"] = "二年级"
    rec_b = post(
        p_multi,
        "submit",
        {"requestId": uuid.uuid4().hex, "answers": ans_b, "nickname": "乐欣", "files": []},
    )

    # Unauthenticated & parent blocked from /api/chat
    post(client(), "chat", {"message": "注意力障碍是什么"}, 401)
    post(p_single, "chat", {"message": "注意力障碍是什么"}, 401)

    # Teacher login
    def fake_staff_post(url, headers=None, json=None, **kw):
        return httpx.Response(200, json={
            "schema_version": 1,
            "teacher": {"stuhub_teacher_id": 704, "is_employed": True, "name": "聊天测试师", "active": True, "blocked": False, "epoch": 1},
            "principal": {"source": "stuhub", "subject": "stuhub:704", "name": "聊天测试师", "eligible": True, "browser_verified": True, "epoch": 1},
        })

    monkeypatch.setattr(app.app.state, "teacher_client", types.SimpleNamespace(post=fake_staff_post), raising=False)
    teacher = client()
    teacher.headers["X-Profile-IP"] = "192.0.2.252"
    teacher.cookies.set(app.BROWSER_COOKIE, "e" * 43)
    post(teacher, "teacher", {"login": "聊天测试师"})

    captured: list[list[dict]] = []

    def fake_chat_model(messages, *, has_images=False):
        captured.append(messages)
        return f"大白话回复（带图={has_images}，轮数={len(messages)}）"

    monkeypatch.setattr(chat_ai, "_call_chat_model", fake_chat_model)

    # 1. General mode question -> grounded in 6 types & speeches, no student context
    r_gen = post(teacher, "chat", {"message": "注意力障碍和规则依赖怎么区分？"})
    assert r_gen["student"] is None and r_gen["candidates"] == []
    assert "大白话回复" in r_gen["reply"]
    assert len(captured) == 1
    assert "注意力障碍" in captured[-1][0]["content"]
    assert "通用咨询模式" in captured[-1][-1]["content"]

    # 2. Nickname / P-code lookup in general mode -> prompts for phone WITHOUT calling model
    for nick_q in ("帮我查一下乐宇的情况", "单宝的评测结果怎么样", "P018 是什么分型"):
        r_nick = post(teacher, "chat", {"message": nick_q})
        assert r_nick["reply"] == chat_ai.NICKNAME_PROMPT_REPLY
        assert r_nick["student"] is None and r_nick["candidates"] == []
    assert len(captured) == 1

    # 3. Unknown 11-digit phone -> friendly miss message without calling model
    r_miss = post(teacher, "chat", {"message": "查一下 13900119999 的记录"})
    assert "139****9999" in r_miss["reply"] and "未查到" in r_miss["reply"]
    assert r_miss["student"] is None and len(captured) == 1

    # 4. Single-child phone -> auto-binds student, sends full original record, NEVER leaks raw phone to model
    r_one = post(teacher, "chat", {"message": f"帮我看看 {phone_one} 这位孩子的情况"})
    assert r_one["student"]["recordId"] == rec_one["id"]
    assert r_one["student"]["name"] == "单宝"
    assert r_one["student"]["phoneMasked"] == "139****8866"
    assert len(captured) == 2
    sent_payload = captured[-1][-1]["content"]
    assert "当前学生原始记录" in sent_payload and "70～89 分" in sent_payload
    assert phone_one not in sent_payload
    assert "139****8866" in sent_payload

    # 5. Multi-child phone -> returns candidates without calling model, then selecting recordId binds child
    r_multi = post(teacher, "chat", {"message": f"查一下 {phone_two} 的孩子"})
    assert r_multi["student"] is None and len(r_multi["candidates"]) == 2
    assert {c["name"] for c in r_multi["candidates"]} == {"乐宇", "乐欣"}
    assert len(captured) == 2

    r_pick = post(
        teacher,
        "chat",
        {
            "message": "请结合原始记录讲讲怎么跟家长沟通",
            "recordId": rec_a["id"],
            "studentSource": "phone",
        },
    )
    assert r_pick["student"]["recordId"] == rec_a["id"]
    assert r_pick["student"]["name"] == "乐宇"
    assert len(captured) == 3
    assert "谱系/ASD" in captured[-1][-1]["content"]
    assert phone_two not in captured[-1][-1]["content"]
    assert rec_b["id"] != rec_a["id"]

    # 6. Single-student page context (recordId directly)
    r_page = post(teacher, "chat", {"message": "他最核心的卡点是什么？", "recordId": rec_one["id"]})
    assert r_page["student"]["recordId"] == rec_one["id"] and r_page["student"]["source"] == "page"
    assert len(captured) == 4
    assert "问卷突出表现" in captured[-1][-1]["content"]

    # 7. Arbitrary image formats (RGBA PNG, WebP, GIF) normalized to JPEG image_url; corrupt/excess rejected
    def make_b64(fmt: str, mode: str = "RGB") -> str:
        im = Image.new(mode, (32, 24), (40, 120, 220, 180) if "A" in mode else (40, 120, 220))
        buf = io.BytesIO()
        im.save(buf, format=fmt)
        return f"data:image/{fmt.lower()};base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    imgs = [make_b64("PNG", "RGBA"), make_b64("WEBP"), make_b64("GIF", "P")]
    r_img = post(teacher, "chat", {"message": "帮我解读这几张诊断截图", "images": imgs})
    assert "带图=True" in r_img["reply"]
    last_content = captured[-1][-1]["content"]
    assert isinstance(last_content, list) and len(last_content) == 4
    assert all(p["image_url"]["url"].startswith("data:image/jpeg;base64,") for p in last_content[1:])

    post(teacher, "chat", {"message": "坏图", "images": ["data:image/png;base64,bm90YW5pbWFnZQ=="]}, 422)
    post(teacher, "chat", {"message": "太多图", "images": [imgs[0]] * 5}, 422)


def test_chat_humanizer_pii_scrub_alternating_history_and_confidence_fixes(monkeypatch):
    import base64
    import io
    import types
    from PIL import Image
    import chat_ai
    import chat_humanizer
    import roles

    # 1. Humanizer strips bullets, numbering, headings, AI boilerplate, dashes, and enforces <=300 chars
    ai_slop = (
        "### 总结\n\n"
        "先说结论：这个孩子**不是**不认真——而是脑子临时记事慢。\n"
        "1. 核心特点：上课坐不住，注意力窗口只有几分钟。\n"
        "2. 沟通建议：建议回家把作业拆成十分钟一小段。\n"
        "- 可以直接发给家长的话：孩子并不是偷懒，咱们换个短节拍试试看。\n\n"
        + "这是一段故意超长的测试补充内容用来验证字数硬上限裁切不会在句子中间生硬截断。" * 10
    )
    cleaned = chat_humanizer.sanitize_chat_reply(ai_slop)
    assert len(cleaned.replace("\n\n", "")) <= 300
    assert "###" not in cleaned and "**" not in cleaned and "——" not in cleaned
    assert "先说结论" not in cleaned and "核心特点：" not in cleaned and "沟通建议：" not in cleaned
    assert not any(
        line.lstrip().startswith(("1.", "2.", "-", "*", "•"))
        for line in cleaned.splitlines()
        if line.strip()
    )
    assert "\n\n" in cleaned

    # 2. Roles confidence fixes: verified WISC token, incomplete WISC-V guard, focus=3 ADHD vs questionnaire 2E
    res_verified_2e = {
        "types": ["谱系", "2E"],
        "steps": {"spectrum": "contrast", "ability": "verified", "support": {"2E": [{"other": ["verified"]}]}},
    }
    assert roles.type_confidence("2E", res_verified_2e, None) == 3
    assert roles.order_types_for_display(res_verified_2e, None) == ["2E", "谱系"]

    # Incomplete WISC-V (only 4 of 5 indices) must NOT falsely promote B to Tier 3
    rec_inc_wisc5 = {"answers": {}, "verifiedReports": [{"indices": {"VCI": 82, "VSI": 84, "FRI": 86, "WMI": 85}}]}
    assert roles.type_confidence("边缘智力", {"types": ["边缘智力"], "steps": {}}, rec_inc_wisc5) == 2

    # Questionnaire focus=3 ADHD ties Tier 2 with questionnaire 2E -> 注意力障碍 wins by A > E
    res_f3_tie = {"types": ["2E", "ADHD"], "steps": {"attention": "scale"}}
    rec_f3_tie = {"answers": {"scale": "four-v2", "scores": {"focus": 3}}}
    assert roles.type_confidence("ADHD", res_f3_tie, rec_f3_tie) == 2
    assert roles.order_types_for_display(res_f3_tie, rec_f3_tie) == ["ADHD", "2E"]

    # 3. Nickname lookup guard: ZERO false positives on ordinary general questions, true lookups still caught
    for general_q in (
        "帮我分析一下孩子专注力的问题",
        "聊聊孩子情绪的问题",
        "说说三年级的情况",
        "分析一下执行功能的问题",
        "为什么不能用昵称查记录",
        "韦氏报告怎么样",
        "P002 话术怎么用",
    ):
        assert not chat_ai.looks_like_nickname_student_query(general_q), general_q
    for lookup_q in ("帮我查一下乐宇的情况", "小宇的评测结果怎么样", "P018 是什么分型"):
        assert chat_ai.looks_like_nickname_student_query(lookup_q), lookup_q

    # 4. iOS invisible Cf chars & 0086 phone extraction + redaction
    ios_phone = "\u202d139-0011-7755\u202c"
    assert chat_ai.extract_china_phone(f"查一下 {ios_phone}") == "13900117755"
    assert chat_ai.extract_china_phone("联系 0086 139·0011·7755") == "13900117755"
    assert "13900117755" not in chat_ai.redact_phones(f"电话 {ios_phone} 和 008613900117755")

    # 5. End-to-end PII scrubbing (no raw med, no child nickname, no DOB), alternating history, legacy flag translation, & tricky image formats
    monkeypatch.setattr(advice, "chat", lambda *_: {})
    p = client()
    p.headers["X-Profile-IP"] = "192.0.2.253"
    phone_num = "13900117755"
    post(p, "enter", {"phone": phone_num, "nickname": "明朗"})
    ans = current_form()
    ans.pop("sources", None)
    ans["diagnoses"] = ["谱系/ASD"]
    ans["scores"]["focus"] = 4
    ans["detail"]["focus"] = ["学习任务"]
    ans["med"] = "服用专注达18mg，北京儿童医院王主任开具，联系电话13900117755"
    rec = post(p, "submit", {"requestId": uuid.uuid4().hex, "answers": ans, "files": []})

    def fake_staff_post(url, headers=None, json=None, **kw):
        return httpx.Response(200, json={
            "schema_version": 1,
            "teacher": {"stuhub_teacher_id": 705, "is_employed": True, "name": "质量审计师", "active": True, "blocked": False, "epoch": 1},
            "principal": {"source": "stuhub", "subject": "stuhub:705", "name": "质量审计师", "eligible": True, "browser_verified": True, "epoch": 1},
        })

    monkeypatch.setattr(app.app.state, "teacher_client", types.SimpleNamespace(post=fake_staff_post), raising=False)
    t = client()
    t.headers["X-Profile-IP"] = "192.0.2.254"
    t.cookies.set(app.BROWSER_COOKIE, "f" * 43)
    post(t, "teacher", {"login": "质量审计师"})

    captured: list[list[dict]] = []

    def fake_model(messages, *, has_images=False):
        captured.append(messages)
        return "这孩子最需要明确指令。\n\n跟家长聊时可以先说清楚这一点。"

    monkeypatch.setattr(chat_ai, "_call_chat_model", fake_model)

    # Malformed non-alternating history + raw phone/name/dob in history & message
    messy_hist = [
        {"role": "assistant", "content": "开头的孤立助手消息"},
        {"role": "user", "content": f"明朗 {ans['dob']} 电话 {phone_num}"},
        {"role": "user", "content": "连续第二条用户消息"},
        {"role": "assistant", "content": "第一轮回复"},
        {"role": "user", "content": "末尾未闭合的用户消息"},
    ]
    # Tricky images: 16-bit PNG + animated GIF + base64 with newlines
    im16 = Image.new("I;16", (24, 24), 32000)
    b16 = io.BytesIO()
    im16.save(b16, format="PNG")
    b16_str = base64.b64encode(b16.getvalue()).decode("ascii")
    b16_wrapped = "data:image/png;base64," + b16_str[:20] + "\n" + b16_str[20:]

    gf1 = Image.new("P", (20, 20), 1)
    gf2 = Image.new("P", (20, 20), 2)
    bgif = io.BytesIO()
    gf1.save(bgif, format="GIF", save_all=True, append_images=[gf2], duration=100, loop=0)
    gif_url = "data:image/gif;base64," + base64.b64encode(bgif.getvalue()).decode("ascii")

    res = post(
        t,
        "chat",
        {
            "message": f"帮我看看明朗（{phone_num}）怎么沟通",
            "history": messy_hist,
            "images": [b16_wrapped, gif_url],
        },
    )
    assert res["student"]["recordId"] == rec["id"]
    msgs = captured[-1]
    # Strict alternating roles after system: user -> assistant -> user
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user"]
    serialized = str(msgs)
    # Zero PII leaks: no raw med, no raw phone, no raw child nickname, no exact DOB, no legacy flag wording!
    assert "北京儿童医院" not in serialized and "专注达" not in serialized
    assert phone_num not in serialized
    assert "明朗" not in serialized
    assert ans["dob"] not in serialized
    assert "注意维持困难仍需支持" not in serialized
    assert "不是明确的注意力障碍" in serialized


def test_weekly_chat_faq_auto_aggregation_and_privacy(monkeypatch, isolated_vault):
    import types
    import chat_ai

    monkeypatch.setattr(advice, "chat", lambda *_: {})

    # Prepare one student record for student-mode questions
    p = client()
    p.headers["X-Profile-IP"] = "192.0.2.210"
    phone_num = "13900116688"
    post(p, "enter", {"phone": phone_num, "nickname": "晨熙"})
    ans = current_form()
    ans.pop("sources", None)
    ans["diagnoses"] = ["谱系/ASD"]
    rec = post(p, "submit", {"requestId": uuid.uuid4().hex, "answers": ans, "files": []})

    # Anonymous & parent blocked from /api/chat-faqs
    post(client(), "chat-faqs", {}, 401)
    post(p, "chat-faqs", {}, 401)

    # Teacher login
    def fake_staff_post(url, headers=None, json=None, **kw):
        return httpx.Response(200, json={
            "schema_version": 1,
            "teacher": {"stuhub_teacher_id": 706, "is_employed": True, "name": "周更测试师", "active": True, "blocked": False, "epoch": 1},
            "principal": {"source": "stuhub", "subject": "stuhub:706", "name": "周更测试师", "eligible": True, "browser_verified": True, "epoch": 1},
        })

    monkeypatch.setattr(app.app.state, "teacher_client", types.SimpleNamespace(post=fake_staff_post), raising=False)
    t = client()
    t.headers["X-Profile-IP"] = "192.0.2.211"
    t.cookies.set(app.BROWSER_COOKIE, "g" * 43)
    post(t, "teacher", {"login": "周更测试师"})

    # Fixed Monday 2026-12-21 10:00 +08:00 timestamp
    week1_mon = 1797818400
    now_ref = [week1_mon]
    monkeypatch.setattr(app, "stamp", lambda: now_ref[0])

    # 1. Cold start (<3 questions): returns defaults and makes zero LLM calls
    cold = post(t, "chat-faqs", {})
    assert cold["general"] == list(chat_ai.QUICK_QUESTIONS_GENERAL)
    assert cold["student"] == list(chat_ai.QUICK_QUESTIONS_STUDENT)
    faq_calls: list[tuple[str, list]] = []
    res_cold = app.refresh_weekly_chat_faqs(call_model=lambda m, w: faq_calls.append((m, w)) or [])
    assert res_cold == {"general": False, "student": False} and not faq_calls

    # 2. Simulate real teacher questions in both modes (including PII + an off-topic refusal)
    def fake_chat_reply(messages, *, has_images=False):
        txt = str(messages[-1]["content"])
        if "天气" in txt:
            return "我只负责解答学习分型、学生评测记录、家长沟通和诊断聊天截图相关的问题，其他话题帮不上忙。"
        return "孩子主要对明确指令依赖较强。\n\n跟家长沟通时把每天步骤写清楚就行。"

    monkeypatch.setattr(chat_ai, "_call_chat_model", fake_chat_reply)

    for q in (
        "家长总说孩子只是粗心不是学习问题怎么沟通？",
        "家长不相信孩子有注意力障碍怎么办？",
        "注意力障碍和规则依赖怎么用大白话区分？",
        "今天北京天气怎么样？",  # refused -> must NOT be stored!
    ):
        post(t, "chat", {"message": q})

    for q in (
        f"晨熙 {ans['dob']} 写作业总要催半天怎么跟家长说？",
        f"家长问晨熙（{phone_num}）要不要吃药该怎么回？",
        "这个孩子平时在家先抓哪一件事最见效？",
    ):
        post(t, "chat", {"message": q, "recordId": rec["id"]})

    # Verify stored chat_questions have ZERO PII and ZERO refused off-topic rows
    with app.db() as c:
        stored_gen = [r["question"] for r in c.execute("SELECT question FROM chat_questions WHERE mode='general'")]
        stored_stu = [r["question"] for r in c.execute("SELECT question FROM chat_questions WHERE mode='student'")]
    assert len(stored_gen) == 3 and all("天气" not in q for q in stored_gen)
    assert len(stored_stu) == 3
    joined_stu = "\n".join(stored_stu)
    assert "晨熙" not in joined_stu and phone_num not in joined_stu and ans["dob"] not in joined_stu

    # 3. Week 1 refresh runs once per mode, strips forbidden/invalid items, and pads cleanly to 3
    def fake_faq_llm(mode, weighted):
        faq_calls.append((mode, weighted))
        if mode == "general":
            return [
                "1. 家长觉得孩子只是粗心，怎么聊才不反感？",
                "二访中控台内部禁词测试应当被过滤",
                "注意力障碍和规则依赖怎么用大白话区分？",
            ]
        return [
            "写作业总要催半天，怎么跟家长沟通最顺耳？",
            "家长问孩子要不要吃药，老师该怎么回应？",
            "结合原始记录，回家最先抓哪一件事见效最快？",
        ]

    r_w1 = app.refresh_weekly_chat_faqs(call_model=fake_faq_llm)
    assert r_w1 == {"general": True, "student": True}
    assert len(faq_calls) == 2

    fetched_w1 = post(t, "chat-faqs", {})
    assert fetched_w1["general"][0] == "家长觉得孩子只是粗心，怎么聊才不反感？"
    assert fetched_w1["general"][1] == "注意力障碍和规则依赖怎么用大白话区分？"
    assert len(fetched_w1["general"]) == 3 and all("二访" not in q for q in fetched_w1["general"])
    assert fetched_w1["student"] == [
        "写作业总要催半天，怎么跟家长沟通最顺耳？",
        "家长问孩子要不要吃药，老师该怎么回应？",
        "结合原始记录，回家最先抓哪一件事见效最快？",
    ]

    # 4. Same week (+2 days, Wednesday): MUST NOT refresh again!
    now_ref[0] = week1_mon + 2 * 86400
    r_same_week = app.refresh_weekly_chat_faqs(call_model=fake_faq_llm)
    assert r_same_week == {"general": False, "student": False}
    assert len(faq_calls) == 2

    # 5. Next week (+7 days, next Monday): transient failure keeps old cache + respects cooldown, then success updates!
    now_ref[0] = week1_mon + 7 * 86400
    r_fail = app.refresh_weekly_chat_faqs(call_model=lambda m, w: (_ for _ in ()).throw(RuntimeError("503")))
    assert r_fail == {"general": False, "student": False}
    # Still serves previous week's cached FAQs
    assert post(t, "chat-faqs", {})["student"][0] == "写作业总要催半天，怎么跟家长沟通最顺耳？"
    # Within 1h cooldown -> skips retry
    now_ref[0] += 600
    assert app.refresh_weekly_chat_faqs(call_model=fake_faq_llm) == {"general": False, "student": False}
    assert len(faq_calls) == 2

    # After cooldown expires -> refreshes cleanly for new week!
    now_ref[0] += chat_ai.FAQ_RETRY_COOLDOWN_SEC + 10
    r_w2 = app.refresh_weekly_chat_faqs(
        call_model=lambda m, w: (
            ["第二周高频通用问题一怎么看？", "第二周高频通用问题二怎么回？", "第二周高频通用问题三怎么做？"]
            if m == "general"
            else ["第二周单生高频问题一怎么回？", "第二周单生高频问题二怎么抓？", "第二周单生高频问题三看哪项？"]
        )
    )
    assert r_w2 == {"general": True, "student": True}
    fetched_w2 = post(t, "chat-faqs", {})
    assert fetched_w2["general"][0] == "第二周高频通用问题一怎么看？"
    assert fetched_w2["student"][0] == "第二周单生高频问题一怎么回？"
    assert fetched_w2["weekKey"] != fetched_w1["weekKey"]

    # 6. 90-day retention cleanup removes expired rows
    now_ref[0] = week1_mon + 95 * 86400
    app.clean()
    with app.db() as c:
        assert c.execute("SELECT count(*) FROM chat_questions").fetchone()[0] == 0


def test_parent_cta_admin_edit_and_no_exam_grade_compat(monkeypatch):
    import hashlib
    import types
    import roles
    import rules
    import speech_gen

    # 1. "没有考试或暂无稳定成绩" and legacy "暂无稳定成绩" validate & classify identically
    assert rules.OPT["grades"][4] == "没有考试或暂无稳定成绩"
    a_new = current_form()
    a_new.pop("sources", None)
    a_new["diagnoses"] = []
    a_new["math"] = "没有考试或暂无稳定成绩"
    a_new["chinese"] = "没有考试或暂无稳定成绩"
    a_new["quiz"] = "做完一半左右"
    a_new["scores"]["word"] = 1
    rules.validate(a_new)
    assert rules.grade(a_new, "math") == -1
    assert rules.grade(a_new, "chinese") == -1
    assert rules.quiz_level(a_new) == "一半"

    a_legacy = dict(a_new, math="暂无稳定成绩", chinese="暂无稳定成绩")
    rules.validate(a_legacy)
    assert rules.grade(a_legacy, "math") == -1
    assert rules.grade(a_legacy, "chinese") == -1
    assert rules.classify(a_new)["types"] == rules.classify(a_legacy)["types"] == ["2E"]
    assert speech_gen._academic_level(a_new, "math", "stage:lower") == "没有考试或暂无稳定成绩"
    assert speech_gen._academic_level(a_legacy, "math", "stage:lower") == "没有考试或暂无稳定成绩"

    # 2. Parent CTA default, admin edit, live propagation, non-admin 403, and revert to V1
    salt = "aabbccddeeff00112233445566778899"
    test_pwd = "cta-admin-secret-99"
    dk = hashlib.pbkdf2_hmac("sha256", test_pwd.encode("utf-8"), bytes.fromhex(salt), 10000, dklen=32)
    monkeypatch.setenv("PROFILE_ADMIN_PASSWORD_HASH", f"pbkdf2_sha256:10000:{salt}:{dk.hex()}")
    monkeypatch.setenv("PROFILE_ENGINE_TOKEN", "eng-cta-token-123")
    monkeypatch.setattr(advice, "chat", lambda *_: {})

    parent = client()
    parent.headers["X-Profile-IP"] = "192.0.2.252"
    phone = "13900119911"
    post(parent, "enter", {"phone": phone, "nickname": "引导娃"})
    rec = post(parent, "submit", {"requestId": uuid.uuid4().hex, "answers": a_new, "files": []})

    default_cta = "针对此类孩子特点的高收益学习方法，已为您整理好，请找班主任获取。"
    assert roles.PARENT_CTA_DEFAULT == default_cta

    p_hist = post(parent, "history", {})
    assert p_hist["parentCta"] == default_cta
    assert p_hist["latest"][0]["name"] == "2E（双重特殊）"
    p_read = post(parent, "read", {"id": rec["id"]})
    assert p_read["parentCta"] == default_cta
    assert p_read["roles"][0]["name"] == "2E（双重特殊）"

    def fake_staff_post(url, headers=None, json=None, **kw):
        return httpx.Response(200, json={
            "schema_version": 1,
            "teacher": {"stuhub_teacher_id": 709, "is_employed": True, "name": "普通老师CTA", "active": True, "blocked": False, "epoch": 1},
            "principal": {"source": "stuhub", "subject": "stuhub:709", "name": "普通老师CTA", "eligible": True, "browser_verified": True, "epoch": 1},
        })

    monkeypatch.setattr(app.app.state, "teacher_client", types.SimpleNamespace(post=fake_staff_post), raising=False)
    regular = client()
    regular.headers["X-Profile-IP"] = "192.0.2.253"
    regular.cookies.set(app.BROWSER_COOKIE, "e" * 43)
    post(regular, "teacher", {"login": "普通老师CTA"})
    post(regular, "speech-edit", {"paraId": "ROLE:CTA", "action": "save", "text": "越权改引导"}, 403)

    admin = client()
    admin.headers["X-Profile-IP"] = "192.0.2.254"
    post(admin, "teacher", {"login": "admindandan", "password": test_pwd})

    g_before = post(admin, "guide", {})
    assert g_before[0]["parentCta"] == default_cta
    assert g_before[0]["parentCtaEditId"] == "ROLE:CTA"
    assert g_before[0]["parentCtaEdited"] is False

    custom_cta = "我们已为孩子定制了针对性学习方案，请联系班主任领取完整指导。"
    saved = post(admin, "speech-edit", {"paraId": "ROLE:CTA", "action": "save", "text": custom_cta})
    assert saved == {"paraId": "ROLE:CTA", "text": custom_cta, "edited": True}

    g_after = post(admin, "guide", {})
    assert g_after[0]["parentCta"] == custom_cta and g_after[0]["parentCtaEdited"] is True
    assert post(parent, "history", {})["parentCta"] == custom_cta
    assert post(parent, "read", {"id": rec["id"]})["parentCta"] == custom_cta
    t_preview = post(
        regular,
        "read",
        {"teacher": True, "query": phone, "grouped": True, "familyPreview": True, "id": rec["id"]},
    )
    assert t_preview["parentCta"] == custom_cta
    assert t_preview["roles"][0]["name"] == "2E（双重特殊）"

    # Remote parent device (scaleOnly) also reflects updated CTA
    p_remote = client()
    p_remote.headers["X-Profile-IP"] = "192.0.2.255"
    post(p_remote, "enter", {"phone": phone, "nickname": "引导娃"})
    r_remote = post(p_remote, "read", {"id": rec["id"]})
    assert r_remote["scaleOnly"] is True and r_remote["parentCta"] == custom_cta

    # Engine API /meta and /classify reflect updated CTA + 2E（双重特殊）
    eng_hdr = {"Authorization": "Bearer eng-cta-token-123"}
    meta_r = admin.get("/learning-profile/engine/v1/meta", headers=eng_hdr)
    assert meta_r.status_code == 200
    meta_json = meta_r.json()
    assert meta_json["parentCta"] == custom_cta
    assert any(r["type"] == "2E" and r["name"] == "2E（双重特殊）" for r in meta_json["roles"])

    cls_r = admin.post("/learning-profile/engine/v1/classify", headers=eng_hdr, json={"answers": a_new})
    assert cls_r.status_code == 200 and cls_r.json()["parentCta"] == custom_cta

    # Revert restores permanent V1 default everywhere
    rev = post(admin, "speech-edit", {"paraId": "ROLE:CTA", "action": "revert"})
    assert rev == {"paraId": "ROLE:CTA", "text": default_cta, "edited": False}
    assert post(parent, "history", {})["parentCta"] == default_cta
    assert post(admin, "guide", {})[0]["parentCtaEdited"] is False







