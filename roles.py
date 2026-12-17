"""Presentation only. Project saved types in their original order, without exposing the key."""

from rules import A, E, B, S, R, G

ROLES = {
    A: (
        "猎人",
        "bow",
        "捕捉变化",
        "草丛里一声轻响，鸟群忽然转向，猎人已经停下脚步，循着动静寻找下一条线索。",
        "把一页练习分成几次小挑战。每完成一小段，就让孩子马上看到自己找对了什么。",
    ),
    S: (
        "祭司",
        "moon",
        "发现规律",
        "夜幕降临，祭司又来到同一块岩石旁。他记下月亮升起的位置，也把鹿角上细小的分岔画进岩壁。",
        "从孩子着迷的细节开始，请孩子说说今天和昨天有什么不同。要换任务时，提前说清接下来的安排。",
    ),
    E: (
        "驯兽师",
        "paw",
        "巧用规律",
        "驯兽师留意小兽听到不同声音时的反应，想出一套新手势。要让小兽听懂，还得把每个动作拆开，一步步试。",
        "遇到有意思的难题，先听孩子讲自己的办法。再把关键几步画下来，让好点子有机会变成完整的作品。",
    ),
    B: (
        "工匠",
        "hammer",
        "在实践中积累技艺",
        "工匠把石头放进掌心，试试轻重，再磨一磨边角。每试用一次，他就更清楚哪里还要调整，工具也越来越顺手。",
        "教新本领时，先做一遍，再让孩子跟着做。一次练好一个动作，让孩子亲手试出前后的差别。",
    ),
    R: (
        "探路者",
        "compass",
        "用空间和体验认识世界",
        "探路者记得河流在哪儿转弯，也认得山口那棵树。他在沙地上画出沿途的地标，伙伴们一眼就看懂了路线。",
        "遇到一大段文字，可以边听边画，把人物、数量和关系放到图上，再请孩子沿着图讲一遍。",
    ),
    G: (
        "战略家",
        "summit",
        "统筹全局",
        "出发之前，战略家把水源、天气和大家能走的路程放在一起考虑。他会先想好几条路线，还会想一想，下雨了怎么办？",
        "试着给孩子一个有多种解法的任务。请孩子比较不同方案，再换一个条件，看看原来的选择还合不合适。",
    ),
}


def cards(types):
    return [
        dict(name=name, scene=scene, theme=theme, story=story, practice=practice)
        for kind in dict.fromkeys(types)
        if kind in ROLES
        for name, scene, theme, story, practice in [ROLES[kind]]
    ]


def names(types):
    return [c["name"] for c in cards(types)]
