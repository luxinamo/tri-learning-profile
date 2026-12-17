"""Anonymous paired probes. Expected teaching signals never enter the blind packet."""

from rules import ITEMS, W4, W5, OPT, FLAGS


def cases():
    def make(
        name,
        want,
        *,
        marks=None,
        grades=(4, 4),
        report=None,
        flags=(),
        work=None,
        other=None,
        **scores,
    ):
        answers = {
            k: OPT[k][-1]
            for k in ("hand", "schoolType", "schoolLevel", "quiz", "attention")
        }
        answers.update(
            scores={**dict.fromkeys(ITEMS, None), **scores},
            math=OPT["grades"][grades[0]],
            chinese=OPT["grades"][grades[1]],
            accept=True,
            ai=False,
            detail=marks or {},
        )
        answers.update(other or {})
        row = {"key": name, "answers": answers}
        if report or flags:
            row["verifiedReports"] = [
                {"indices": p, "flags": list(flags)} for p in (report or [{}])
            ]
        if work:
            answers.update(artTime=work[2], solo=work[3])
            row["works"] = [{"valid": True, "complexity": work[0], "detail": work[1]}]
        return row, [int(k) for k in want]

    for n, values, signal in [
        ("同分", [90, 90], "000000"),
        ("相差19", [110, 91], "000000"),
        ("相差20", [110, 90], "010000"),
        ("最高100", [100, 82, 85, 85], "000000"),
        ("均值90", [87, 93, 95, 85], "000000"),
        ("五项低", [84, 83, 85, 86, 91], "001000"),
        ("缺一项", [84, 83, 85], "000000"),
        ("单项不能回退", [90], "000000"),
    ]:
        yield make(
            n,
            signal,
            report=[dict(zip(W5 if len(values) == 5 else W4, values, strict=False))],
            focus=0,
            logic=9,
            word=8,
        )
    yield make(
        "两份不拼",
        "100000",
        report=[
            dict(zip(W4, [110, 90], strict=False)),
            dict(zip(W4, [85, 89], strict=False)),
        ],
        focus=7,
    )
    yield make(
        "医院阳性无分心", "000000", focus=1, other={"attention": OPT["attention"][0]}
    )
    yield make("明确排除", "000000", focus=9, flags=[FLAGS[0]])
    yield make("已核谱系", "100100", focus=9, flags=[FLAGS[1]])
    yield make("已核书写", "100010", focus=9, flags=[FLAGS[2]])
    yield make(
        "有推理兴趣文字弱",
        "110000",
        focus=8,
        logic=9,
        word=8,
        marks={"word": ["文字多的题"], "logic": ["数独"]},
    )
    yield make(
        "仅有兴趣", "100000", focus=8, logic=9, word=5, marks={"logic": ["数独"]}
    )
    yield make("低成绩懂题", "110000", focus=8, word=2, grades=(1, 4))
    yield make("低成绩缺理解项", "100000", focus=8, grades=(1, 4))
    broad = dict(
        calc=8,
        concept=8,
        word=8,
        express=8,
        listen=8,
        forget=8,
        read=7,
        write=2,
        logic=2,
        grades=(0, 1),
        focus=8,
    )
    yield make("学习记忆弱", "101000", **broad, marks={"forget": ["常忘记所学"]})
    yield make("只丢物品", "100000", **broad, marks={"forget": ["遗失物品"]})
    yield make("单一漏读", "100000", focus=7, read=8, marks={"read": ["漏读"]})
    yield make("漏读猜读", "100010", focus=7, read=8, marks={"read": ["漏读", "猜读"]})
    yield make("字慢", "100000", focus=7, write=9, marks={"write": ["写字极慢"]})
    yield make(
        "字迹影响做题",
        "100010",
        focus=7,
        write=9,
        marks={"write": ["字迹难辨", "影响做题"]},
    )
    for support in (False, True):
        marks = {"read": ["漏读"]}
        if support:
            marks["write"] = ["影响做题"]
        yield make(
            "成对读写" if support else "未成对",
            "100010" if support else "100000",
            focus=8,
            read=5,
            write=5,
            express=2,
            marks=marks,
        )
    for switch in (False, True):
        yield make(
            "换题仍讲" if switch else "只有个人兴趣",
            "100100" if switch else "100000",
            focus=9,
            topic=8,
            rigid=8,
            marks={
                "topic": [ITEMS["topic"]["choices"][int(switch)]],
                "rigid": ["反复纠正别人"],
            },
        )
    yield make(
        "拒玩加校规",
        "100100",
        focus=8,
        refuse=9,
        school=8,
        mood=9,
        resist=9,
        marks={"resist": ["讲道理没用"], "school": ["排队"]},
    )
    yield make(
        "固执重复伴切换弱", "100100", focus=8, rigid=7, absorb=9, repeat=9, topic=8
    )
    for i, work in enumerate(
        [
            (8, 8, 30, "独立完成"),
            (8, 8, 29, "独立完成"),
            (8, 8, 40, "有人帮助"),
            (9, 7, 60, "独立完成"),
        ]
    ):
        yield make("作品条件" + str(i), "100000" if i else "100100", focus=8, work=work)
    mild = {**dict.fromkeys(ITEMS, 1), "logic": 9, "talk": 8, "negotiate": 8}
    yield make(
        "双科高且各项轻",
        "000001",
        grades=(3, 3),
        **mild,
        other={"quiz": OPT["quiz"][0]},
    )
    yield make("高分但困难未知", "000000", grades=(3, 3), focus=0)
    yield make(
        "高分执行反差",
        "110010",
        grades=(3, 2),
        write=9,
        read=5,
        focus=8,
        forget=4,
        calc=2,
        express=3,
        listen=4,
    )
    yield make(
        "后段下滑不算记忆弱",
        "100000",
        calc=8,
        focus=8,
        marks={"calc": ["前面算得好，后面正确率大幅下降"]},
    )

    for k in ("rigid", "topic", "school"):
        yield make("拒玩加" + k, "100100", focus=8, refuse=7, **{k: 7})
    yield make("拒玩无第二证据", "100000", focus=8, refuse=9, resist=9, mood=9)
    yield make("拒玩中分", "100000", focus=8, refuse=6, rigid=8)
    yield make("拒玩重复投入", "100100", focus=8, refuse=8, repeat=9, absorb=8)
    yield make("拒玩只专注", "100000", focus=8, refuse=8, absorb=10)
    half = {"quiz": OPT["quiz"][1]}
    yield make("半卷懂题", "110000", focus=8, word=2, other=half)
    yield make("半卷不知是否懂题", "100000", focus=8, other=half)
    yield make("有成绩优先", "100000", focus=8, word=2, grades=(2, 4), other=half)
    yield make("半卷全面困难", "101000", **{**broad, "grades": (4, 1)}, other=half)
    yield make(
        "做完不等于高分",
        "000000",
        grades=(4, 3),
        **mild,
        other={"quiz": OPT["quiz"][0]},
    )
    yield make(
        "半卷不能覆盖指数",
        "100000",
        focus=8,
        word=2,
        other=half,
        report=[dict(zip(W4, [91, 92, 93, 94], strict=True))],
    )


def extra_cases():
    """Fresh checks after prompt selection. These rows are never mixed into the original 50."""
    from copy import deepcopy

    src = {r["key"]: r for r, _ in cases()}

    def variant(key, parent, expected, **scores):
        r = deepcopy(src[parent])
        r["key"] = key
        r["answers"]["scores"].update(scores)
        return r, list(map(int, expected))

    for n in (2, 3, 9):
        yield variant(
            f"仅生活分心{n}",
            "低成绩缺理解项",
            "100000" if n >= 3 else "000000",
            focus=None,
            focusLife=n,
        )
    yield variant("学习高生活低", "低成绩缺理解项", "100000", focus=7, focusLife=1)
    yield variant("学习低生活高", "低成绩缺理解项", "100000", focus=1, focusLife=7)
    yield variant("未评注意有他评", "低成绩缺理解项", "100000", focus=None, finish=5)
    yield variant("未评注意无他评", "低成绩缺理解项", "000000", focus=None)
    yield variant("排除且生活分心", "明确排除", "000000", focus=None, focusLife=9)
    yield variant("拒玩仅反复做", "拒玩无第二证据", "100000", repeat=10)
    yield variant("拒玩两项刚好8", "拒玩无第二证据", "100100", absorb=8, repeat=8)
    yield variant("拒玩校规不足", "拒玩无第二证据", "100000", school=6)
    yield variant("拒玩低固执高", "拒玩无第二证据", "100000", refuse=5, rigid=9)
    yield variant("半卷理解边界", "半卷懂题", "110000", word=3)
    yield variant("半卷理解过界", "半卷懂题", "100000", word=4)
    yield variant("半卷有逻辑强项", "半卷全面困难", "110000", logic=8)
    yield variant("半卷强弱不足", "半卷全面困难", "100000", logic=5)
    yield variant("强阅读差", "高分执行反差", "110010", read=9, write=8)
    yield variant("半卷写强只听弱", "半卷全面困难", "100000", express=2)
    yield variant("单任务前后", "低成绩缺理解项", "100000", start=9, finish=8)
    yield variant(
        "双域前后",
        "低成绩缺理解项",
        "100000",
        start=9,
        finish=8,
        startLife=9,
        finishLife=9,
    )
