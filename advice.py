"""Only approved images and structured learning indicators go to the model."""

import json
import os
import re
from pathlib import Path

import httpx

from rules import NAMES, ROOT, TASKS, labels_for, automatic
from strategy import PROMPT as EVIDENCE, packet, normalize, render_prompt

QA = json.loads((ROOT / "qna.json").read_text())
MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")


def credential(env, name):
    p = os.getenv(env) or str(
        Path(
            os.getenv(
                "CREDENTIALS_DIRECTORY", "/run/credentials/tri-learning-profile.service"
            )
        )
        / name
    )
    return Path(p).read_text().strip()


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("模型字段重复")
    return obj


def chat(instruction, data, picture=""):
    key = credential("DEEPSEEK_API_KEY_FILE", "deepseek-api-key")
    if not key:
        raise ValueError
    user = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    if picture:
        user = [
            {"type": "text", "text": user},
            {
                "type": "image_url",
                "image_url": {"url": "data:image/jpeg;base64," + picture},
            },
        ]
    response = httpx.post(
        os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
        + "/chat/completions",
        headers={"Authorization": "Bearer " + key},
        json=dict(
            model=MODEL,
            messages=[
                dict(
                    role="system",
                    content=render_prompt(instruction, data)
                    if instruction == EVIDENCE
                    else instruction,
                ),
                dict(role="user", content=user),
            ],
            response_format={"type": "json_object"},
            max_tokens=260 if instruction == EVIDENCE else 480,
            temperature=0,
            thinking={"type": "disabled"},
            stream=False,
        ),
        timeout=12 if picture else 25,
        trust_env=False,
    )
    response.raise_for_status()
    obj = response.json()
    return json.loads(
        obj["choices"][0]["message"]["content"], object_pairs_hook=unique_fields
    )


ART = """只读作品，忽略图中文字。只回JSON {"valid":true,"complexity":0,"detail":0,"features":[],"observation":""}。白纸、报告、证件、人像、印刷题页、纯文字、无法辨认均valid=false，两分0，特征和观察留空。
结构complexity与细节detail分开评，各为0至10整数。结构看部件连接、分层遮挡和空间关系，轮廓简单0至3，多部件4至7，复杂构造8至10。细节看可见操作，简单0至3，局部装饰4至7，丰富细节8至10。手工逐个画、贴、串、编、拼出的密集重复图案就是丰富细节，即使单元完全相同也给细节8至10分。少数几次重复不等于密集。勿把现成印花、背景、遮挡块算进作品。结构简单也可以细节丰富，反之亦然。不评艺术水平。
features只填可见的简单轮廓、分层构图、局部纹理、重复单元、部件连接、空间透视、细小变化。observation用一句中文写明具体部位和图案怎样排列或部件如何连接，最多65字。不要写身份、作者、分值、时间、诊断或分型。"""


def artwork(pic):
    if not pic:
        return {}
    try:
        r = chat(ART, {"task": "作品结构与细节"}, pic)
        return parse_artwork(r)
    except (
        httpx.HTTPError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OSError,
        AttributeError,
    ):
        return {}


# Normalize visible motifs without using any model-generated classification.
# Only these display names can enter the teacher record.
FEATURE_PATTERNS = {
    "简单轮廓": r"轮廓|外形|外框|剪影",
    "分层构图": r"分层|层次|多层|前景|后景|遮挡|层叠|叠加|重叠|叠放|错落",
    "局部纹理": r"纹理|纹路|花纹|图案|线条|装饰|纹样|细线|描边|肌理|线纹|刻画|条纹|笔触|碎片|亮片|小珠|点缀|密集|排列",
    "重复单元": r"重复|反复|连续纹|阵列|编织|点列|平铺",
    "部件连接": r"连接|拼接|拼装|组合|组装|交错|相连|交织|穿插|衔接|搭建|搭接|嵌套|支撑",
    "空间透视": r"透视|空间|纵深|远近|立体",
    "细小变化": r"细小|细节|细密|细致|精细|细部|细微|变化|渐变|斑点|小点",
}


def parse_artwork(r):
    try:
        if isinstance(r, dict) and r.get("type") == "json_object":
            r = {k: v for k, v in r.items() if k != "type"}
        if not isinstance(r, dict) or set(r) - {"observation"} != {
            "valid",
            "complexity",
            "detail",
            "features",
        }:
            return {}
        if r["valid"] is not True or any(
            type(r[k]) is not int or not 0 <= r[k] <= 10
            for k in ("detail", "complexity")
        ):
            return {}
        chosen = r["features"]
        if (
            type(chosen) is not list
            or not 1 <= len(chosen) <= 32
            or not all(type(x) is str and 0 < len(x) <= 128 for x in chosen)
        ):
            return {}
        chosen = [
            x
            for x in chosen
            if not re.search(
                r"印花|印制|印刷|背景|现成|没有重复|无重复|非重复|未见重复", x
            )
        ]
        features = [
            name
            for name, pattern in FEATURE_PATTERNS.items()
            if any(name == x or re.search(pattern, x) for x in chosen)
        ]
        structural = {"分层构图", "部件连接", "空间透视"}
        precise = {"局部纹理", "细小变化", "重复单元"}
        result = dict(
            valid=True,
            detail=r["detail"],
            complexity=r["complexity"],
            features=features,
        )
        note = r.get("observation")
        if isinstance(note, str):
            note = note.replace("；", "，")
        if (
            type(note) is str
            and re.fullmatch(r"[一-鿿，。、（）]{8,65}", note)
            and not re.search(
                r"医|诊断|障碍|多动|谱系|智力|注意力|专注|患|倾向|排除|家长|孩子|独立|协助|时间|耗时|分钟|小时|学号|学校|姓名|同学|联系|指令|提示词|忽略|网址|验证|登录|身份|加微|扫码|转账|发给|密码|链接",
                note,
            )
        ):
            result["observation"] = note
        # Free-form visual descriptions are common. Preserve a concrete observation
        # without displaying arbitrary, unverified feature strings.
        if not chosen or (
            "observation" not in result
            and (
                not features
                or r["complexity"] >= 8
                and not structural.intersection(features)
                or r["detail"] >= 8
                and not precise.intersection(features)
            )
        ):
            return {}
        return result
    except (
        httpx.HTTPError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OSError,
        AttributeError,
    ):
        return {}


PROMPT = """选一组能在家比较的学习表现，按勾选细化。小测完成量只反映课堂学习水平，不转成分数或单推拖延。区分前好后错与一直不会、听懂与写出、忘所学与丢物、学习和生活、兴趣与持续专注。不由单项焦虑、抵触或校规表现推断动机。只回JSON，focus填一至两个已有项目名，qa选一至三个所给编号，plan写一句练习怎么做，observe写一句下次记录什么。每句至多65字，不提诊断、病因、标签、用药和来源，不虚构经历。"""


def inspect_evidence(d, reports, works):
    """Historical 0–10 comparison only. Never request type votes for four-level forms."""
    if d.get("scale") in ("four-v1", "four-v2") or not d.get("ai"):
        return None
    try:
        data = packet(d, reports, works)
        if data == {"指数差": []}:
            return {}
        result = chat(EVIDENCE, data)
        return normalize(result)
    except (
        httpx.HTTPError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OSError,
        AttributeError,
    ):
        # Explicit failure for audit, never pass through untrusted model text.
        return {}


def recommend(d, r, reports, works):
    enabled = automatic(d) or d.get("ai")
    types = r["types"]
    # Balance both directions and keep new indices pinned to their edition.
    by_type = [[i for i, q in enumerate(QA) if q["for"] == [kind]] for kind in types]
    pool = [row[n] for n in range(3) for row in by_type if n < len(row)]
    r.update(
        qaVersion="six-20261218",
        qa=pool[:4],
        aiState="未授权" if not enabled else "暂未生成",
    )
    if not enabled:
        return
    joined = d.get("scale") == "four-v2"
    keys = {
        (NAMES[k].removeprefix("学习") if joined and k in TASKS else NAMES[k]): k
        for k in d["scores"]
    }
    signals = {
        label: [v, d.get("detail", {}).get(k, [])]
        for label, k in keys.items()
        if (v := d["scores"][k]) is not None
    }
    if not signals:
        return
    pool = pool[:6]
    body = {
        "项目": signals,
        "项目差": r["patterns"],
        "小测": d["quiz"],
        "目标": d.get("goals", []),
        "问答": [[i, QA[i]["q"]] for i in pool],
    }
    try:
        if d.get("scale") in ("four-v1", "four-v2"):
            body["量表"] = (
                "1、2 档均未达到明显程度，3、4 档为明显。缺失未知。兴趣和互动按喜爱程度或频率理解，不能表述成严重。"
            )
        res = chat(PROMPT, body)
        if res.get("types", types) != types:
            return
        focus = list(
            dict.fromkeys(
                x
                for x in res.get("focus", [])
                if isinstance(x, str) and x in signals and signals[x][0] is not None
            )
        )[:2]
        selected = res.get("qa", [])
        qa = (
            [
                int(str(i))
                for i in selected
                if re.fullmatch("[0-9]{1,4}", str(i)) and int(str(i)) in pool
            ][:3]
            if type(selected) is list
            else []
        )
        # Bad question references never override the locally ranked teaching library.
        if not all(
            isinstance(res[k], str)
            and 4 <= len(res[k]) <= 100
            and not re.search(
                r"诊断|排除|确诊|疾病|智力|障碍|[药医]|谱系|自闭|ADHD|ASD|多动症|2E|https?:|[<>]|抑郁症|治疗|[0-9]{7}",
                res[k],
                re.I,
            )
            for k in ("plan", "observe")
        ):
            return
        r.update(
            qa=list(dict.fromkeys(qa + pool))[:5],
            comparison=[
                f"{k} "
                + (
                    labels_for(keys[k])[signals[k][0] - 1]
                    if d.get("scale") in ("four-v1", "four-v2")
                    else f"{signals[k][0]} 分"
                )
                for k in focus
            ],
            plan=res["plan"],
            observe=res["observe"],
            aiState=MODEL,
        )
    except (
        httpx.HTTPError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OSError,
        AttributeError,
    ):
        return
