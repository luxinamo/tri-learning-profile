"""Teaching hypotheses, never clinical conclusions. No remote side effects."""

import json
import re
from datetime import date
from pathlib import Path
from statistics import median

ROOT = Path(__file__).parent
FORM = json.loads((ROOT / "static/form.json").read_text())
ITEMS = {i["id"]: i for i in FORM["items"]}
OPT = FORM["options"]
TYPES = ["2E", "边缘智力", "ADHD", "谱系", "读写障碍", "天赋"]
E, B, A, S, R, G = TYPES
W4 = ["言语理解", "知觉推理", "工作记忆", "加工速度"]
W5 = ["言语理解", "视觉空间", "流体推理", "工作记忆", "加工速度"]
FLAGS = ["明确排除 ADHD", "确诊 ASD／谱系", "确诊书写障碍"]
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
        if k not in ("scores", "detail", "goals", "sources"):
            need(
                type(v) in (str, int, float, bool) and len(str(v)) <= 200,
                "请缩短输入内容。",
            )
    for k in ["dob", "grade", "sex", "lowName", "highName", "solo", "med"]:
        need(type(d.get(k, "")) is str, "请核对文字输入。")
    if d.get("dob"):
        need(
            date(1990, 1, 1) <= date.fromisoformat(d["dob"]) <= date.today(),
            "请核对出生日期。",
        )
    for k in ("hand", "schoolType", "schoolLevel", "quiz", "attention"):
        need(d.get(k) in OPT[k], "请补全选项。")
    for k in ("goals", "sources"):
        a = d.get(k, [])
        need(
            type(a) is list and all(y in OPT[k] for y in a) and len(a) == len(set(a)),
            "请核对多选内容。",
        )
    for k in ("math", "chinese"):
        need(d.get(k) in OPT["grades"], "请填写两科成绩。")
        if d[k] == OPT["grades"][-1]:
            n = d.get(k + "Full")
            need(
                number(n, 1, 10000) and number(d.get(k + "Score"), 0, n),
                "得分应在 0 和满分之间。",
            )
    for k, m, h in [
        ("iq", 30, 200),
        ("low", 30, 170),
        ("high", 30, 170),
        ("artTime", 1, 100000),
        ("hours", 0, 24),
        ("minutes", 0, 1440),
        ("age", 2, 30),
    ]:
        if d.get(k) not in (None, ""):
            need(number(d[k], m, h), f"请检查填写的数值，范围为 {m}～{h}。")
    if d.get("high") and d.get("low"):
        need(d["high"] >= d["low"], "请检查最高和最低指数。")
    if "solo" in d:
        need(d["solo"] in ("独立完成", "有人帮助", "不清楚", ""), "请核对作品说明。")
    need(
        d.get("accept") is True
        and type(d.get("ai")) is bool
        and type(d.get("imageConsent", False)) is bool,
        "请确认授权。",
    )
    s = d.get("scores")
    o = d.get("detail", {})
    need(
        type(s) is dict
        and set(s) == set(ITEMS)
        and type(o) is dict
        and set(o) <= set(ITEMS),
        "请逐项选择评分或不清楚。",
    )
    for k, v in s.items():
        need(v is None or type(v) is int and 0 <= v <= 10, "评分应为 0～10 或不清楚。")
        a = o.get(k, [])
        need(
            type(a) is list
            and all(j in ITEMS[k]["choices"] for j in a)
            and len(set(a)) == len(a)
            and (v or not a),
            "请核对评分中的表现选项。",
        )


def grade(d, k):
    x = OPT["grades"].index(d[k])
    if x == 5:
        v = d[k + "Score"] * 100 / d[k + "Full"]
        return sum(v >= i for i in (40, 70, 90))
    return x if x < 4 else -1


def classify(d, reports=(), works=()):
    s = d["scores"]
    a = d.get("detail", {})

    def ge(k, v=7):
        return s[k] is not None and s[k] >= v

    def le(k, v=3):
        return s[k] is not None and s[k] <= v

    def vals(keys):
        return [s[k] for k in keys if s[k] is not None]

    def chosen(k, x):
        return x in a.get(k, [])

    gr = [grade(d, k) for k in ("math", "chinese")]
    flags = set()
    pairs = []
    warnings = []
    for r in reports:
        flags.update(r.get("flags", []))
        ix = r.get("indices", {})
        if ix:
            pairs.append(ix)
    formal = False
    ability = []
    trace = []
    if pairs:
        formal = True
        if len({json.dumps(p, sort_keys=True, ensure_ascii=False) for p in pairs}) > 1:
            warnings.append("不同报告的分项不一致，请老师逐份核对，本次不拼接指数。")
        else:
            x = pairs[0]
            v = list(x.values())
            if len(v) >= 2:
                gap = max(v) - min(v)
                trace.append(f"已确认的韦氏主指数最高与最低相差 {gap} 分。")
                if gap >= 20:
                    ability.append(E)
            complete = set(x) in (set(W4), set(W5))
            if complete and max(v) < 100 and sum(v) < 90 * len(v):
                ability.append(B)
            if not complete:
                warnings.append("主指数不全，不能据此判断整体偏低。")
    elif d.get("high") and d.get("low"):

        def index_name(k):
            return re.sub(r"指数|[\s（）()]", "", str(d.get(k, ""))).upper()

        aliases = dict(zip(["VCI", "PRI", "WMI", "PSI", "VSI", "FRI"], W4 + W5[1:3]))
        lo, hi = [
            aliases.get(index_name(k), index_name(k)) for k in ("lowName", "highName")
        ]
        if lo != hi and any({lo, hi} <= set(w) for w in [W4, W5]):
            formal = True
            gap = d["high"] - d["low"]
            if gap >= 20:
                ability.append(E)
            trace.append(f"家长填写的两项指数相差 {gap} 分，尚未核对原报告。")
            warnings.append("只填了最高和最低项，不能推算其他指数。")
        else:
            warnings.append("手填项目未能配对到同版韦氏主指数，暂未采用。")
    # Three within-child contrasts, not between-student deltas.
    core = vals(["calc", "express", "listen"])
    material_only = bool(a.get("forget")) and not chosen("forget", "常忘记所学")
    out = vals(["write", "read", "focus", "forget"])
    gap = sorted(out)[-2] - median(core) if len(out) == 4 and len(core) == 3 else None
    rw = (
        min(s["write"], s["read"]) - max(s["express"], s["listen"])
        if len(vals(["write", "read", "express", "listen"])) == 4
        else None
    )
    diff = {
        name: s[i] - s[j]
        for name, i, j in [
            ("学习比生活更易分心", "focus", "focusLife"),
            ("书写比应用题更困难", "write", "word"),
            ("读题比听后处理更困难", "read", "listen"),
            ("情绪波动与抵触", "mood", "resist"),
        ]
        if None not in (s[i], s[j])
    }
    if gap is not None:
        diff["执行第二高项减理解中位数"] = gap
    if rw is not None:
        diff["读写较轻项减听说较重项"] = rw
    strong = ge("logic", 8) or max(gr) >= 3
    uneven = (
        gap is not None
        and gap >= 2
        and sorted(out)[-2] >= 7
        and (ge("write") or ge("read"))
    )
    semantic = ge("logic", 8) and (ge("word") or ge("express") and ge("listen"))
    oral = (
        le("word")
        and 0 <= gr[0] <= 1
        and (ge("write") or ge("calc") or ge("read") or ge("finish"))
    )
    broad = (
        not material_only
        and all(
            ge(k) for k in ["calc", "concept", "word", "express", "listen", "forget"]
        )
        and (ge("read") or ge("write"))
        and le("logic", 4)
        and -1 not in gr
        and max(gr) < 2
    )
    if not formal:
        if semantic or oral or (strong and uneven):
            ability.append(E)
        elif broad:
            ability.append(B)
    sub = ""
    if E in ability:
        if semantic:
            sub = "逻辑兴趣突出，语言理解较费力"
        elif oral:
            sub = "应用题理解顺畅，卷面表现落后"
        elif uneven:
            sub = "理解与读写执行有落差"
        elif ge("logic", 8):
            sub = "偏爱规律与逻辑推理"
        else:
            sub = "分项表现不均衡"
        trace.append(sub + "。")
    if B in ability:
        trace.append("多个学习环节同时需要支持，适合先降低单次任务负担。")
    social = ge("topic") and (le("talk", 4) or le("negotiate", 4))
    inflex = ge("rigid") and (
        ge("school") or ge("repeat") or chosen("rigid", "反复纠正别人")
    )
    interest = ge("absorb", 8) and ge("repeat", 8)
    art = (
        any(
            w.get("complexity", 0) >= 8
            and w.get("detail", 0) >= 8
            and w.get("valid") is True
            for w in works
        )
        and d.get("solo") == "独立完成"
        and (d.get("artTime") or 0) >= 30
    )
    spec = (
        FLAGS[1] in flags
        or (social and (inflex or interest))
        or (inflex and interest and ge("topic"))
        or art
    )
    if art:
        trace.append(
            "作品结构与细节丰富，家长记录了独立持续投入。按本项目教学规则，优先观察兴趣切换和规则适应。"
        )
    if spec:
        if FLAGS[1] in flags:
            trace.append("已确认的评估材料中有谱系相关结论。")
        elif not art:
            trace.append("对话转题、协商与坚持原样或重复兴趣之间有组合信号。")
    if art and not (social or FLAGS[1] in flags):
        warnings.append(
            "作品只反映这次任务中的表现。请补看同伴互动和活动切换，不能凭作品确认或排除诊断。"
        )
    read = (
        FLAGS[2] in flags
        or (
            ge("read", 5)
            and ge("write", 5)
            and (ge("read") or ge("write"))
            and ((rw is not None and rw > 0) or (ge("read", 8) and ge("write", 8)))
        )
        or (
            ge("write", 8)
            and chosen("write", "影响做题")
            and chosen("write", "字迹难辨")
        )
        or (ge("read", 8) and len(a.get("read", [])) >= 2)
    )
    if read:
        trace.append("读题或书面输出值得单独支持，可比较口述与独立书写。")
    negative = FLAGS[0] in flags or d["attention"] == "明确排除"
    none = le("focus", 2) and le("focusLife", 2)
    att = (ge("focus", 3) or ge("focusLife", 3)) and not negative and not none
    tags = ([S] if spec else []) + [v for v in ability if v != B or not spec]
    if read:
        tags = tags[:1] + [R]
    if not tags and att:
        tags = [A]
        trace.append("家长观察到注意维持困难，先比较学习和生活中的启动、专注及收尾。")
    weak = [
        k
        for k in s
        if k not in ("logic", "talk", "negotiate", "absorb", "repeat", "refuse")
    ]
    if (
        not tags
        and gr == [3, 3]
        and none
        and all(le(k) for k in weak)
        and all(ge(k, 6) for k in ["talk", "negotiate"])
    ):
        tags = [G]
        trace.append("两科均在高分段，本表已观察到的困难较少。可试一次开放题。")
    if chosen("calc", "前面算得好，后面正确率大幅下降"):
        trace.append(
            "前后段正确率不同。可用相同难度的小段比较休息前后，先分清持续时间和计算方法的影响。"
        )
    if chosen("forget", "遗失物品") and not chosen("forget", "常忘记所学"):
        warnings.append("这次勾选了物品遗失，不能直接推断学过的内容记不住。")
    if not tags:
        trace.append("目前资料不能明确分组，先从下列具体表现开始观察。")
    if sum(x is None for x in s.values()) >= 8:
        warnings.append("有多项尚不清楚。建议给老师补充一次真实任务中的表现。")
    if any(ge(k) for k in ["focus", "focusLife"]) and tags != [A]:
        warnings.append("注意维持困难仍需支持，教学分组未把它另列一项。")
    ordered = sorted([k for k in weak if ge(k, 5)], key=lambda k: -s[k])
    facts = [
        f"{NAMES[k]} {s[k]} 分" + ("（" + "、".join(a[k]) + "）" if a.get(k) else "")
        for k in ordered[:4]
    ]
    return dict(
        types=tags[:2],
        sub=sub if E in tags else "",
        evidence=trace,
        flags=warnings,
        patterns=diff,
        facts=facts,
        report=sorted(flags),
        art=art,
        grades=gr,
        version="2026.12.17.1",
    )
