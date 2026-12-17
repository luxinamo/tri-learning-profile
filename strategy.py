"""Small, blind evidence request. No recommendations, prior labels or raw documents."""

import re

from patterns import differences, select
from rules import FLAGS, ITEMS, NAMES, W4, W5, grade

PROMPT = """逐项找证据，独立填0或1，缺证据填0。只回JSON。
{"注意":0,"2E":0,"边缘":0,"谱系":0,"读写":0,"天赋":0,"delta":[]}
注意：学习或生活分心≥3填1，明确排除ADHD时填0。
有韦氏只按同份指数判下两项：
2E：指数差≥20。无韦氏看强项伴执行落差≥2，或逻辑兴趣≥8伴应用题困难≥7，或应用题≤3且数学档0或1。
边缘：完整指数均值<90且最高<100。无韦氏须全面困难且无强项。
谱系：明确ASD，或话题转换困难伴固执重复，或独立≥30分钟且作品两分均≥8。
读写：书写确诊、明确反馈、读题书写均≥8，或均≥5且一项≥7且读写最低高于听说最高。
天赋：两科均3档且各困难≤3。
delta原样复制输入末键“指数差”，空数组照填[]，保留[0]。严禁填入项间差。"""
WORDS = ("注意", "2E", "边缘", "谱系", "读写", "天赋")


def normalize(response):
    if type(response) is not dict or set(response) != {"delta", *WORDS}:
        raise ValueError("模型证据字段不完整")
    result = {"delta": response["delta"]}
    result["v"] = [response[x] for x in WORDS]
    model_types(result)
    return result


LEGACY = {"strength", "strengths_answered", "logic", "no_attention", "reading"}


def report_fields(reports):
    """Only same-edition index names and three confirmed conclusions are permitted."""
    flags = set()
    blocks = []
    for r in reports:
        flags.update(f for f in FLAGS if f in r.get("flags", []))
        ix = r.get("indices", {})
        if not ix:
            continue
        if not any(set(ix) <= set(w) for w in (W4, W5)) or not all(
            type(i) is int and 30 <= i <= 170 for i in ix.values()
        ):
            raise ValueError("请核对韦氏版本及主指数")
        if ix not in blocks:
            blocks.append({k: ix[k] for k in dict.fromkeys(W4 + W5) if k in ix})
    return flags, blocks


def manual_pair(d):
    """Only known primary-index names from the same edition may be paired."""
    names = dict(zip(["VCI", "PRI", "WMI", "PSI", "VSI", "FRI"], W4 + W5[1:3]))
    names.update({"语言理解": "言语理解", "处理速度": "加工速度"})

    def canonical(field):
        value = re.sub(r"指数|[\s（）()]", "", d.get(field, "")).upper()
        return names.get(value, value)

    lo, hi = canonical("lowName"), canonical("highName")
    low, high = d.get("low"), d.get("high")
    if (
        lo != hi
        and any({lo, hi} <= set(w) for w in (W4, W5))
        and all(type(x) is int for x in (low, high))
        and 30 <= low <= high <= 170
    ):
        return {lo: low, hi: high}
    return {}


def complete(ix):
    return set(ix) in (set(W4), set(W5))


def packet(answers, reports=(), works=(), legacy=None):
    flags, blocks = report_fields(reports)
    s = answers["scores"]
    out = {NAMES[k]: s[k] for k in ITEMS if type(s.get(k)) is int and 0 <= s[k] <= 10}
    for k, j in (("math", "数学档"), ("chinese", "语文档")):
        n = grade(answers, k)
        if n >= 0:
            out[j] = n
    for k in ITEMS:
        opts = [
            x for x in ITEMS[k]["choices"] if x in answers.get("detail", {}).get(k, [])
        ]
        if opts and s.get(k):
            out["勾选" + NAMES[k]] = opts
    if not blocks and (manual := manual_pair(answers)):
        out["手填两项"] = 1
        blocks = [manual]
    if blocks:
        out["完整指数均值"] = [
            sum(x.values()) / len(x) if complete(x) else None for x in blocks
        ]
        out["韦氏"] = blocks
        out["总分减90乘项数"] = [sum(ix.values()) - 90 * len(ix) for ix in blocks]
    diff = differences(s)
    if diff:
        out["项间差"] = diff
    if answers.get("attention") == "明确排除":
        flags.add(FLAGS[0])
    for f in FLAGS:
        if f in flags:
            out[f] = 1
    if legacy is not None:
        out["旧表"] = 1
        for k, j in (
            ("strength", "功能强项"),
            ("logic", "数学逻辑或策略兴趣"),
            ("reading", "家长明确读写困难"),
            ("no_attention", "无注意问题"),
        ):
            if legacy.get(k) is True:
                out[j] = 1
        if legacy.get("strengths_answered") and not legacy.get("strength"):
            out["功能强项"] = 0
    pairs = [
        [w["complexity"], w["detail"]]
        for w in works
        if w.get("valid") is True
        and all(
            type(w.get(k)) is int and 0 <= w[k] <= 10 for k in ("complexity", "detail")
        )
    ]
    if pairs:
        out["作品复杂和细节"] = pairs
        if answers.get("solo") == "独立完成":
            out["独立"] = 1
        minute = answers.get("artTime")
        if type(minute) in (int, float) and 0 < minute <= 100000:
            out["分钟"] = minute
    out["指数差"] = [max(ix.values()) - min(ix.values()) for ix in blocks]
    return out


def model_types(response):
    if type(response) is not dict or set(response) != {"delta", "v"}:
        raise ValueError("模型证据字段不完整")
    votes, delta = response["v"], response["delta"]
    if (
        type(votes) is not list
        or len(votes) != 6
        or any(type(x) is not int or x not in (0, 1) for x in votes)
    ):
        raise ValueError("模型证据位无效")
    if type(delta) is not list or not all(
        type(x) is int and 0 <= x <= 140 for x in delta
    ):
        raise ValueError("韦氏分差缺失或不合法")
    return select(votes)
