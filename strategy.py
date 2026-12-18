"""Small, blind evidence request. No recommendations, prior labels or raw documents."""

import re

from patterns import differences, effective, select
from rules import (
    ATTENTION_PROBLEM, INTEREST_FOCUS,
    ADHD_DX, BORDERLINE_DX, DELAY_DX, IMPULSE_DX, ODD_DX, TWICE_DX, stated_diagnoses,
    FLAGS,
    ITEMS,
    NAMES,
    W4,
    W5,
    grade,
    quiz_level,
    analysis_fields,
    TASKS,
    CONTEXTS,
)

PROMPT = """逐项独立核对六个候选，允许同时命中。符合一条完整规则填1，否则0。缺条件不推断。只回JSON
{"注意":0,"2E":0,"边缘":0,"谱系":0,"读写":0,"天赋":0,"delta":@DELTA@}
?学习分心|生活分心\t注意：学习分心或生活分心≥3填1，明确排除ADHD或无注意问题才撤销。
?!学习分心&!生活分心\t注意：分心未填，有其他他评分就暂列1，明确排除或无注意问题则0。
?勾选计算|勾选遗忘|生活启动|生活收尾\t启动、分心、收尾分场景核。后段才错、丢物不等于学不会。
?韦氏\t有{份}份韦氏。多份时2E和边缘都为0。仅一份按下两条。
?韦氏\t2E：只查指数差，20及以上填1。
?韦氏\t边缘：均值已给且低于90，并且最高指数低于100（实为{最高}，100不通过）。
?!韦氏&应用题&数学档|!韦氏&应用题&数学小测\t2E：应用题≤3且数学档为0或1或小测为一半。
?!韦氏&逻辑兴趣\t2E：逻辑兴趣≥8，同时应用题≥7或表达和听后处理均≥7。仅兴趣不够。
?!韦氏&书写&计算&遗忘&读题&学习分心&听后处理&表达\t2E：任科3档或逻辑兴趣≥8，且执行差、读写较高分、执行第二高{执行}分别≥2、7、7。
?!韦氏&概念&应用题&遗忘&逻辑兴趣&语文档&计算&表达&听后处理\t边缘：计算概念应用题表达听后遗忘最低≥7（实{最低}），读或写≥7，逻辑兴趣≤4，语文档≤1，数学档≤1或小测一半。仅丢物时不成立。
?确诊 ASD／谱系\t谱系：已确认报告，填1。
?作品复杂和细节\t谱系：任一页结构或细节≥8。最高分{作品}，7不够。
?不参与游戏\t谱系：不参与游戏≥7，且坚持原样、校规、话题转换至少一项≥7。情绪抵触不算。
?不参与游戏&兴趣专注&反复做\t谱系：不参与游戏≥7且兴趣专注、反复做均≥8。
?话题转换&坚持原样&勾选话题转换|话题转换&对话回应|话题转换&协商玩法|话题转换&反复做&兴趣专注\t谱系：话题转换≥7且下列至少两组。①换题仍讲或回应/协商≤4（只讲兴趣不算）②坚持原样≥7伴纠正别人或校规/反复做≥7 ③兴趣专注与反复做均≥8。
?确诊书写障碍|家长明确读写困难\t读写：已有明确反馈，填1。
?读题&书写\t读写：两项均≥8，或低分≥5且高分≥7且读写最低减听说最高>0。三数{读写}。
?勾选读题\t读写：读题≥8且至少勾2种，实勾{种}种。
?勾选书写\t读写：书写≥8且同时字迹难辨和影响做题。仅慢不够。
?勾选读题&勾选书写\t读写：勾漏读与影响做题，读题书写均≥5，表达或听后处理≤4也成立。
?数学档&语文档&对话回应&协商玩法\t天赋：两科均3档，困难最高≤3（实{困难}），分心≤2，回应协商均≥6，前五项0。兴趣和优势不算困难。
delta原样保留@DELTA@，不要代入问卷项间差。"""
WORDS = ("注意", "2E", "边缘", "谱系", "读写", "天赋")


def render_prompt(template, item):
    """Use only input field presence, never scores or expected labels, to pick instructions."""

    if item.get("四档") == 2:
        # Show the testable facts beside their conditions. No selected classes
        # or old results. Each expression must still be evaluated by the model.
        def obs(k, low=False):
            n = item.get(k)
            present = (1, 2) if low else (3, 4)
            return (
                k
                + ("低" if low else "高")
                + ("?" if n is None else "✓" if n in present else "×")
            )

        def fact(name, ok):
            return name + ("✓" if ok else "×")

        def checked(k, opt):
            return opt in item.get("勾选" + k, [])

        def flag(k):
            return fact(k, k in item)

        text = [
            "从左到右只算下列六个表达式。✓真，×或?假。且需全部真，或只需一个真。真填1，假填0。21题的1/2档是低，3/4档是高。未列不推测。",
            "注意=(%s 或 %s 或 %s) 且 %s"
            % (
                obs("分心"),
                flag("已核注意诊断"),
                flag("报告记录注意力困难"),
                fact("未被排除", "明确排除 ADHD" not in item),
            ),
        ]
        ix = item.get("韦氏", [])
        math, lang = item.get("数学档"), item.get("语文档")
        highscore = 3 in (math, lang)
        lowmath = fact("数学低", math in (0, 1) or item.get("数学小测") == "一半")
        reading, writing = obs("读题"), obs("书写")
        if ix:
            unique = fact("单份", len(ix) == 1)
            delta = item["指数差"][0]
            mean = item["完整指数均值"][0]
            text.append(f"2E={unique} 且 差{delta}≥20")
            text.append(
                f"边缘={unique} 且 均值{mean if mean is not None else '缺'}<90 且 最高{max(ix[0].values())}<100"
            )
        else:
            diff = item.get("项间差", {}).get("执行第二高减理解中位数")
            text.append(
                "2E=(%s 且 %s) 或 (%s 且 (%s 或 (%s 且 %s)))"
                % (
                    obs("应用题", True),
                    lowmath,
                    obs("逻辑兴趣"),
                    obs("应用题"),
                    obs("表达"),
                    obs("听后处理"),
                )
            )
            if diff is not None:
                text[-1] += (
                    f" 或 (({fact('有科目高分', highscore)} 或 {obs('逻辑兴趣')}) 且 执行差{diff}≥1 且 ({reading} 或 {writing}))"
                )
            text.append(
                "边缘="
                + " 且 ".join(
                    [
                        *(
                            obs(k)
                            for k in "计算 概念 应用题 表达 听后处理 遗忘".split()
                        ),
                        fact(
                            "非仅遗失",
                            not item.get("勾选遗忘") or checked("遗忘", "常忘记所学"),
                        ),
                        f"({reading} 或 {writing})",
                        obs("逻辑兴趣", True),
                        lowmath,
                        fact("语文低", lang in (0, 1)),
                    ]
                )
            )
        text.append(
            "谱系=%s 或 (注意为1 且 ((%s 且 %s) 或 %s 或 %s 或 %s))"
            % (
                flag("确诊 ASD／谱系"),
                obs("书写", True),
                fact("无书写障碍报告", "确诊书写障碍" not in item),
                obs("兴趣专注"),
                flag("报告记录对感兴趣的事高度专注"),
                fact(
                    "难停重做", checked("坚持原样", "反复检查或重做，自己也很难停下来")
                ),
            )
        )
        repeat = "(" + obs("兴趣专注") + " 且 " + obs("反复做") + ")"
        if item.get("不参与游戏") in (3, 4):
            text[-1] += " 或 (拒玩✓ 且 (%s 或 %s 或 %s 或 %s))" % (
                obs("坚持原样"),
                obs("校规"),
                obs("话题转换"),
                repeat,
            )
        if item.get("话题转换") in (3, 4):
            text[-1] += " 或 (换题困难✓ 且 三选二[①%s或%s ②%s且(%s或%s或%s) ③%s])" % (
                obs("对话回应", True),
                fact("换题仍讲", checked("话题转换", "别人换话题后仍接着讲")),
                obs("坚持原样"),
                obs("校规"),
                obs("反复做"),
                fact("纠正别人", checked("坚持原样", "反复纠正别人")),
                repeat,
            )
        if "手工重复图案" in item:
            text[-1] += " 或 手工重复图案✓"
        if "作品复杂和细节" in item:
            best = max(max(pair) for pair in item["作品复杂和细节"])
            text[-1] += f" 或 (作品结构或细节最高分{best}≥8)"
        text.append(
            "读写=%s 或 (%s 且 %s) 或 (%s 且 勾选数%d≥2) 或 (%s 且 %s 且 %s)"
            % (
                flag("确诊书写障碍"),
                reading,
                writing,
                reading,
                len(item.get("勾选读题", [])),
                writing,
                fact("字迹难辨", checked("书写", "字迹难辨")),
                fact("影响做题", checked("书写", "影响做题")),
            )
        )
        weak = "计算 概念 应用题 读题 书写 听后处理 表达 遗忘 情绪 抵触 校规 坚持原样 启动 分心 收尾 话题转换".split()
        text.append(
            "天赋=(%s 且 %s 且 %s 且 前五全0 且 %s)"
            % (
                fact("双科高", lang == math == 3),
                fact("16项全低", all(item.get(k) in (1, 2) for k in weak)),
                obs("对话回应"),
                fact("报告无冲突", len(ix) <= 1),
            )
        )
        if len(ix) == 1 and mean is not None:
            text[-1] += f" 或 (均值{mean}>130 且 差{delta}<20 且 2E为0)"
        text.append(
            f"只回JSON，注意、2E、边缘、谱系、读写、天赋各填整数0或1，delta原样填{item['指数差']}。"
        )
        return "\n".join(text)

    if item.get("四档"):
        # Give the model observations, never a target or an adjudicated label.
        fields = "计算 概念 应用题 读题 书写 听后处理 表达 遗忘 情绪 抵触 校规 坚持原样 学习启动 生活启动 学习分心 生活分心 学习收尾 生活收尾 话题转换 兴趣专注 反复做 逻辑兴趣 对话回应 协商玩法 不参与游戏".split()
        yes = [k for k in fields if item.get(k) in (3, 4)]
        no = [k for k in fields if item.get(k) in (1, 2)]
        text = [
            "逐条独立核对六项，可同时成立。只回JSON，满足填1，缺条件填0。",
            '{"注意":0,"2E":0,"边缘":0,"谱系":0,"读写":0,"天赋":0,"delta":@DELTA@}',
            "看下面两组，没列的未知。无不等于未知。分心指学习或生活分心。",
            "有(3、4)=" + ("、".join(yes) or "空"),
            "无(1、2)=" + ("、".join(no) or "空"),
            "注意：分心在有组或已核注意诊断=1才成立，明确排除优先。",
        ]
        ix = item.get("韦氏", [])
        if len(ix) == 1:
            gap = item["指数差"][0]
            mean = item["完整指数均值"][0]
            text.append(
                f"仅按同份指数。差{gap} {'≥' if gap >= 20 else '<'}20。2E只看差≥20。"
            )
            if mean is None:
                text.append("指数缺项，边缘填0。")
            else:
                text.append(
                    f"均值{mean}，最高{max(ix[0].values())}。边缘须均值<90且最高<100。天赋另查均值>130且差<20，两项缺一不可。"
                )
        elif ix:
            text.append("多份报告冲突，能力两项与天赋填0。")
        else:
            if "应用题" in item and ("数学档" in item or "数学小测" in item):
                text.append(
                    "2E路径①应用题在无组，并且数学档0或1或小测一半。应用题在有组时这条失败。"
                )
            if "逻辑兴趣" in item:
                text.append(
                    "2E路径②逻辑兴趣和应用题均在有组就成立。或逻辑兴趣、表达、听后处理全在有组。"
                )
            if "执行第二高减理解中位数" in item.get("项间差", {}):
                text.append(
                    "2E路径③任一科3档或逻辑兴趣有，同时执行差≥1、读写分心遗忘至少两项有且含读题或书写。"
                )
            if "语文档" in item and "计算" in item:
                text.append(
                    "边缘需计算概念应用题表达听后遗忘全有且非仅遗失，读或写有，逻辑兴趣无，语文0或1且数学0或1或小测一半。"
                )
        if "确诊 ASD／谱系" in item:
            text.append("谱系已有明确结论。")
        if "作品复杂和细节" in item:
            text.append("作品任一页结构或细节达到8分也支持谱系。")
        if any(k in item for k in ("书写", "兴趣专注", "勾选坚持原样")):
            text.append(
                "谱系路径①注意=1，同时满足任一：书写在无组且无书写障碍报告、兴趣专注在有组、勾选反复检查或重做难停。注意=0时此路失败。"
            )
        if "不参与游戏" in item:
            text.append(
                "谱系路径②不参与游戏有，另有坚持原样、校规、话题转换或反复投入（兴趣专注加反复做）之一。"
            )
        if "话题转换" in item:
            text.append(
                "谱系路径③话题转换有，互动弱（回应或协商无或勾转题后仍讲）、坚持原样伴纠正别人或校规或反复做、反复投入，三组取二。"
            )
        if any(k in item for k in ("确诊书写障碍", "读题", "书写")):
            text.append(
                "读写：书写障碍报告，或读题和书写全在有组，或读题有且勾≥2种，或书写有且兼字迹难辨和影响做题。"
            )
        if "数学档" in item and "语文档" in item:
            text.append(
                "天赋另一路需两科均3档，19项困难明确无，回应协商均有，前五项0。"
            )
        return "\n".join(text + ["指数差原样保留@DELTA@，不混用项间差。"]).replace(
            "@DELTA@", str(item["指数差"])
        )

    def active(key):
        return key[1:] not in item if key.startswith("!") else key in item

    # The prompts quote only numeric operands. Never pass text fields, labels or rule results.
    def values(keys):
        return [item[k] for k in keys.split() if type(item.get(k)) is int]

    rw = values("读题 书写")
    out = sorted(rw + values("学习分心 遗忘"))
    gap = item.get("项间差", {})
    broad = values("计算 概念 应用题 表达 听后处理 遗忘")
    weak = values(
        "计算 概念 应用题 读题 书写 听后处理 表达 遗忘 情绪 抵触 校规 坚持原样 学习启动 生活启动 学习分心 生活分心 学习收尾 生活收尾 话题转换"
    )
    scales = item.get("韦氏", [])
    stats = {
        "份": len(scales),
        "最高": max(scales[0].values()) if len(scales) == 1 and scales[0] else "未知",
        "最低": min(broad) if len(broad) == 6 else "未知",
        "执行": [gap.get("执行第二高减理解中位数"), max(rw), out[-2]]
        if len(out) == 4
        else "未知",
        "作品": max(
            (max(pair) for pair in item.get("作品复杂和细节", [])), default="未知"
        ),
        "读写": [min(rw), max(rw), gap.get("读写最低减听说最高", "未知")]
        if len(rw) == 2
        else "未知",
        "种": len(item.get("勾选读题", [])),
        "困难": max(weak) if len(weak) == 19 else "未知",
    }
    lines = []
    for line in template.splitlines():
        if not line.startswith("?"):
            lines.append(line)
            continue
        condition, text = line[1:].split("\t", 1)
        if any(
            all(active(k) for k in group.split("&")) for group in condition.split("|")
        ):
            lines.append(text.format_map(stats))
    return "\n".join(lines).replace("@DELTA@", str(item["指数差"]))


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
        and all(type(x) is int or (type(x) is float and x.is_integer()) for x in (low, high))
        and 30 <= low <= high <= 170
    ):
        return {lo: int(low), hi: int(high)}
    return {}


def complete(ix):
    return set(ix) in (set(W4), set(W5))


def index_signals(ix):
    """One comparable block only. A broad low profile requires complete indices."""
    high = max(ix.values())
    return high - min(ix.values()) >= 20, (
        complete(ix) and high < 100 and sum(ix.values()) < 90 * len(ix)
    )


def diagnosis_labels(answers, verified, *, reviewed_adhd=False):
    facts = stated_diagnoses(answers, verified)
    if reviewed_adhd and FLAGS[0] not in facts:
        facts.add(ADHD_DX)
    # Never promote a behaviour-based teaching direction, a filename, or a
    # parent's unverified manual score pair to a report finding.
    _, blocks = report_fields(verified)
    twice, borderline = index_signals(blocks[0]) if len(blocks) == 1 else (False, False)
    borderline = borderline or BORDERLINE_DX in facts
    labels = (
        ("ADHD", ADHD_DX in facts),
        ("非 ADHD", FLAGS[0] in facts),
        ("冲动多动", IMPULSE_DX in facts and ADHD_DX not in facts),
        ("谱系/ASD", FLAGS[1] in facts),
        ("发育迟缓", DELAY_DX in facts or borderline),
        ("对立违抗", ODD_DX in facts),
        ("2E", not borderline and (twice or TWICE_DX in facts)),
    )
    return [label for label, present in labels if present]


def packet(answers, reports=(), works=(), legacy=None):
    form = answers
    answers = analysis_fields(answers)
    flags, blocks = report_fields(reports)
    s = answers["scores"]
    out = {NAMES[k]: s[k] for k in ITEMS if type(s.get(k)) is int and 0 <= s[k] <= 10}
    for k, j in (("math", "数学档"), ("chinese", "语文档")):
        n = grade(answers, k)
        if n >= 0:
            out[j] = n
    if level := quiz_level(answers):
        out["数学小测"] = level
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
    if answers.get("scale") in ("four-v1", "four-v2"):
        joined = answers["scale"] == "four-v2"
        out["四档"] = 2 if joined else 1
        if joined:
            for key in TASKS:
                label = NAMES[key].removeprefix("学习")
                for part in (key, key + "Life"):
                    out.pop(NAMES[part], None)
                value = form["scores"][key]
                if value is not None:
                    out[label] = value
                    if value in (3, 4):
                        selected = form.get("detail", {}).get(key, [])
                        if selected:
                            out["勾选" + label] = [v for v in CONTEXTS if v in selected]
            for observation in (ATTENTION_PROBLEM, INTEREST_FOCUS):
                if any(observation in p.get("observations", ()) for p in reports):
                    out[observation] = 1
            if any(w.get("valid") is True and "重复单元" in w.get("features", []) for w in works):
                out["手工重复图案"] = 1
        stated = stated_diagnoses(answers, reports if joined else ())
        if FLAGS[1] in stated:
            flags.add(FLAGS[1])
        if ADHD_DX in stated:
            out["已核注意诊断"] = 1
        diff = differences(effective(s), joined=joined)
    else:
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
