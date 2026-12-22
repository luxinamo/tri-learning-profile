"""Teaching hypotheses, never clinical conclusions. No remote side effects."""

import json
from datetime import date
from pathlib import Path

ROOT = Path(__file__).parent
FORM = json.loads((ROOT / "static/form.json").read_text())
ITEMS = {i["id"]: i for i in FORM["items"]}
COMPULSION = "反复检查或重做，自己也很难停下来"
OPT = FORM["options"]
TYPES = ["2E", "边缘智力", "ADHD", "谱系", "读写障碍", "天赋"]
E, B, A, S, R, G = TYPES
W4 = ["言语理解", "知觉推理", "工作记忆", "加工速度"]
W5 = ["言语理解", "视觉空间", "流体推理", "工作记忆", "加工速度"]
FLAGS = ["明确排除 ADHD", "确诊 ASD／谱系", "确诊书写障碍"]
# Keep the three legacy flags stable. Only confirmed current reports can add these.
ADHD_DX = "明确诊断 ADHD"
IMPULSE_DX = "确诊冲动多动"
DELAY_DX = "确诊发育迟缓"
BORDERLINE_DX = "确诊边缘智力"
ODD_DX = "确诊对立违抗"
TWICE_DX = "明确 2E"
PARENT_FLAGS = {
    "ADHD": ADHD_DX,
    "谱系/ASD": FLAGS[1],
    "冲动多动": IMPULSE_DX,
    "发育迟缓": DELAY_DX,
    "对立违抗": ODD_DX,
}
REPORT_FLAGS = frozenset((*FLAGS, *PARENT_FLAGS.values(), BORDERLINE_DX, TWICE_DX))


def stated_diagnoses(answers, reports):
    """Normalize explicit findings without manufacturing an attachment or a report."""
    facts = {f for p in reports for f in p.get("flags", ()) if f in REPORT_FLAGS}
    facts.update(PARENT_FLAGS[v] for v in answers.get("diagnoses", ()) if v in PARENT_FLAGS)
    if answers.get("attention") == "明确诊断":
        facts.add(ADHD_DX)
    if answers.get("attention") == "明确排除":
        facts.add(FLAGS[0])
    if FLAGS[0] in facts:
        facts.discard(ADHD_DX)
    return facts


ATTENTION_PROBLEM = "报告记录注意力困难"
INTEREST_FOCUS = "报告记录对感兴趣的事高度专注"
NAMES = dict(
    zip(
        ITEMS,
        "计算 概念 应用题 读题 书写 听后处理 表达 遗忘 情绪 抵触 校规 坚持原样 学习启动 生活启动 学习分心 生活分心 学习收尾 生活收尾 兴趣专注 反复做 逻辑兴趣 对话回应 话题转换 协商玩法 不参与游戏".split(),
        strict=True,
    )
)


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def number(n, lo, hi):
    return type(n) in (int, float) and lo <= n <= hi


REVISION = FORM["revision"]
TASKS = REVISION["tasks"]
CONTEXTS = REVISION["contexts"]
CURRENT = set(ITEMS) - set(REVISION["remove"]) - {key + "Life" for key in TASKS}
LEGACY_NO_GRADE = "暂无稳定成绩"


def valid_minutes(value):
    return type(value) is int and value in (h * 60 for h in FORM["identity"]["afterHours"])


def labels_for(key):
    group = (
        "logic"
        if key == "logic"
        else ("frequency" if key in REVISION["frequency"] else "difficulty")
    )
    return REVISION["labels"][group]


def analysis_fields(d):
    """Expand task contexts only in memory. Never synthesize a rating for an omitted context."""
    if d.get("scale") != "four-v2":
        return d
    scores, choices = d["scores"].copy(), d.get("detail", {}).copy()
    for key in TASKS:
        selected = choices.pop(key, [])
        value = scores[key]
        for dest, label in zip((key, key + "Life"), CONTEXTS):
            scores[dest] = value if not selected or label in selected else None
    for key in REVISION["remove"]:
        scores[key] = None
    return dict(d, scores={k: scores[k] for k in ITEMS}, detail=choices)


def automatic(d):
    return d.get("scale") == "four-v2" and d.get("accept") is True


def validate(d):
    need(isinstance(d, dict), "请重新检查答卷。")
    known = set(OPT) - {"grades"} | {
        "dob",
        "grade",
        "sex",
        "hours",
        "minutes",
        "math",
        "chinese",
        "mathScore",
        "chineseScore",
        "mathFull",
        "chineseFull",
        "scale",
        "scores",
        "detail",
        "med",
        "age",
        "iq",
        "low",
        "high",
        "lowName",
        "highName",
        "artTime",
        "solo",
        "accept",
        "ai",
        "imageConsent",
        "confirmed",
    }
    need(set(d) <= known, "问卷版本有更新，请刷新。")
    for k, v in d.items():
        if k not in ("scores", "detail", "goals", "sources", "diagnoses"):
            need(type(v) in (str, int, float, bool), "请核对输入格式。")
            need(len(str(v)) <= 200, "请缩短输入内容。")
    for k in ["dob", "grade", "sex", "lowName", "highName", "solo", "med"]:
        need(type(d.get(k, "")) is str, "请核对文字输入。")
    for k in ("lowName", "highName"):
        need(len(d.get(k, "")) <= 30, "分项名称请控制在 30 字以内。")
    if d.get("dob"):
        try:
            born = date.fromisoformat(d["dob"])
        except ValueError:
            raise ValueError("请核对出生日期。") from None
        need(
            born.isoformat() == d["dob"] and date(1990, 1, 1) <= born <= date.today(),
            "请核对出生日期。",
        )
    for k in ("hand", "schoolType", "schoolLevel", "quiz", "attention"):
        need(d.get(k) in OPT[k], "请补全选项。")
    for k in ("goals", "sources", "diagnoses"):
        a = d.get(k, [])
        allowed = PARENT_FLAGS if k == "diagnoses" else OPT[k]
        need(
            type(a) is list and all(y in allowed for y in a) and len(a) == len(set(a)),
            "请核对多选内容。",
        )
    for k in ("math", "chinese"):
        need(d.get(k) in OPT["grades"] or d.get(k) == LEGACY_NO_GRADE, "请填写两科成绩。")
        if d[k] == OPT["grades"][-1]:
            n = d.get(k + "Full")
            need(
                number(n, 1, 10000) and number(d.get(k + "Score"), 0, n),
                "得分应在 0 和满分之间。",
            )
        else:
            need(
                d.get(k + "Score") in (None, "") and d.get(k + "Full") in (None, ""),
                "非自定义成绩请勿填写得分或满分。",
            )
    joined = d.get("scale") == "four-v2"
    for k, m, h in [
        ("iq", 30, 200),
        ("low", 30, 170),
        ("high", 30, 170),
        ("artTime", 1, 100000),
        ("hours", 0, 24),
        ("minutes", 0, 1440),
        ("age", 2, 30),
    ]:
        if k in d and d[k] == "" and joined:
            raise ValueError(f"请检查填写的数值，范围为 {m}～{h}。")
        if d.get(k) not in (None, ""):
            need(number(d[k], m, h), f"请检查填写的数值，范围为 {m}～{h}。")
            if k in ("iq", "low", "high"):
                need(int(d[k]) == d[k], "总智商及最高、最低指数请填写整数。")
    if d.get("high") and d.get("low"):
        need(d["high"] >= d["low"], "请检查最高和最低指数。")
    if "solo" in d:
        need(d["solo"] in ("独立完成", "有人帮助", "不清楚", ""), "请核对作品说明。")
    if joined:
        need(
            automatic(d) and "ai" not in d and "imageConsent" not in d,
            "请确认答卷及材料用途。",
        )
        need(
            all(d.get(k) for k in ("sex", "grade", "dob")) and d.get("minutes") is not None,
            "请补全基本信息和学习时长。",
        )
        need(valid_minutes(d["minutes"]), "请从列表中选择工作日课后学习时长。")
        need(1 <= len(d.get("goals", [])) <= 2, "家庭期望请选择 1～2 项。")
        if "diagnoses" in d:
            need("sources" not in d, "请核对已有诊断。")
        else:
            sources = d.get("sources", [])
            need(
                sources and (OPT["sources"][-1] not in sources or len(sources) == 1),
                "请核对已有评估。",
            )
    else:
        need("diagnoses" not in d, "问卷版本有更新，请刷新。")
        need(
            d.get("accept") is True
            and type(d.get("ai")) is bool
            and type(d.get("imageConsent", False)) is bool,
            "请确认授权。",
        )
    expected = CURRENT if joined else set(ITEMS)
    s = d.get("scores")
    o = d.get("detail", {})
    need(
        type(s) is dict
        and set(s) == expected
        and type(o) is dict
        and set(o) <= expected,
        "请逐项选择评分或不清楚。",
    )
    four = "scale" in d
    need(not four or joined or d["scale"] == "four-v1", "未知的问卷版本。")
    for k, v in s.items():
        if four:
            need(
                v is None or type(v) is int and 1 <= v <= 4,
                "请选择四档中的一项或不清楚。",
            )
        else:
            need(
                v is None or type(v) is int and 0 <= v <= 10,
                "评分应为 0～10 或不清楚。",
            )
        a = o.get(k, [])
        task = joined and k in TASKS
        options = CONTEXTS if task else ITEMS[k]["choices"]
        if joined and options and v in (3, 4):
            need(
                a,
                "请选择学习任务、生活任务或两项都选。"
                if task
                else "请勾选符合的表现。",
            )
        need(
            type(a) is list
            and all(j in options for j in a)
            and len(set(a)) == len(a)
            and (not a or v is not None and v >= (3 if four else 1)),
            "请核对评分中的表现选项。",
        )


def grade(d, k):
    if d[k] == LEGACY_NO_GRADE:
        return -1
    x = OPT["grades"].index(d[k])
    if x == 5:
        v = d[k + "Score"] * 100 / d[k + "Full"]
        return sum(v >= i for i in (40, 70, 90))
    return x if x < 4 else -1


def quiz_level(d):
    """Keep test completion categorical. No conversion to an exam score."""
    if grade(d, "math") >= 0:
        return None
    return dict(zip(OPT["quiz"][:2], ("通常做完", "一半"))).get(d.get("quiz"))


def classify(d, reports=(), works=(), *, legacy=None, model=None):
    if "scale" in d:
        from profile_review import Review

        need(legacy is None, "新旧量表不能混用。")
        return Review(d, reports, works, model=model).decide()
    from evidence import Evidence

    return Evidence(d, reports, works, legacy, model).decide()
