"""从指定的本机话术库生成公开问答。只取入选的原文片段、编号和讲述人。"""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 问题和方向由编辑拟定。选段写编号，或写 (编号, 摘录起点, 摘录终点)，两端均包含。
# 前 21 个位置保留原来的方向和场景，历史结果按数组下标查找。新问题只在末尾追加。
PICKS = [
    ("2E", "孩子讲题时思路很清楚，为什么一落笔就跟不上了？",
     "LUX131", ("Q049-H1", "就像脑子里", "最终的笔试表现。")),
    ("2E", "孩子推算很拿手，读长题却很吃力。数学题都要降难度吗？",
     "LUX244", ("LUX253", None, "等差数列、等比数列等。")),
    ("2E", "题意听得懂，计算步骤一多就出错。能不能少写几步？",
     "LUX098", ("LUX276", None, "不需要列竖式。")),
    ("边缘智力", "昨天还会背平行线的定义，今天换了张图怎么就认不出来了？",
     ("Q067-H4", "比如问他平行线是什么", "再往高级一点的内容自然也不会。")),
    ("边缘智力", "老师说孩子理解慢，怎么分清他在哪一步慢下来？",
     "LUX194", ("Q067-H1", "比如直接问孩子", "一共是 5 个。")),
    ("ADHD", "书包放下半天都没打开。除了催他写作业，我还能怎么帮他开个头？",
     "Q046-H1", "LUX229"),
    ("ADHD", "拼机器人、写程序能坐很久，为什么做数学作业就坐不住？",
     "LUX289"),
    ("谱系", "临时换个安排孩子就急了。什么时候跟他商量改规矩？",
     ("Q041-H1", "很多事情都要提前跟他商定", None), "LUX227"),
    ("谱系", "孩子总讲自己喜欢的事，别人接不上话。我该观察什么？",
     ("LUX239", None, "他愿不愿意接受。"), "Q028-H1"),
    ("谱系", "孩子画了很久，除了夸好看，我还可以看什么、问什么？",
     ("LUX358", None, "每个空都填满了。"), ("LUX278", None, "他在想什么呢？”")),
    ("读写障碍", "单个字都认识，连成一道题就读不懂。我还要继续帮他读题吗？",
     "LUX174", "Q045-H1"),
    ("读写障碍", "竖式越写越歪，数字也总看错。先练字还是先练对齐？",
     "LUX198", "LUX150"),
    ("天赋", "校内数学学得轻松，开始学小奥就要加刷《高斯导引》吗？",
     "Q096-L1"),
    ("天赋", "孩子喜欢推理，简单的题一眼就能看出来。再往上可以挑战什么？",
     ("LUX038", None, "有意义的推理过程。"), ("Q035-H2", "我们可以给他做一些提前学", "应用到物理上。")),
    ("2E × 读写障碍", "明明会讲，七道题却总空两道。写字太累，数学作业要先改哪里？",
     ("Q044-H2", "举个例子，如果孩子现在", None), ("Q049-H1", "学数学时可以多靠口述", None)),
    ("谱系 × 读写障碍", "孩子反复翻题找条件，又觉得画图显得笨。能把画图定成规矩吗？",
     "LUX016", "LUX346"),
    ("边缘智力 × 读写障碍", "自己读不下来，听完题也写不出算式。第一次学线段图，做到哪一步就够了？",
     "LUX197", "LUX077"),
    ("谱系 × 2E", "孩子很会找规律，可一换方法就不肯试。怎么跟他讲新方法？",
     ("Q073-H1", "他学了一个方法", "熟悉的路径对他来说特别有安全感。"),
     ("Q083-H2", "跟这类孩子交流时", None),
     ("Q027-H1", "学新东西也一样", "效果才会更好。")),
    ("2E × 边缘智力", "抽象符号学得吃力，手工却做得很好。时间都用来补弱项吗？",
     ("Q017-H2", "把孩子发展好的优势领域优先拔高", None)),
    ("", "听课时老走神，读题也抓不住意思。要不要让孩子每次都圈关键词？",
     "LUX118", "Q104-H2"),
    ("", "作业没写完也要交吗？怎么让老师知道题量或难度不合适？",
     "LUX251"),
    ("ADHD", "只有写作业才拖，和穿衣、出门也拖，提醒的办法一样吗？",
     "Q086-H1"),
    ("ADHD", "刚开始写就问还要多久。中途一走神，我该停下来给他讲吗？",
     "Q104-H3"),
    ("读写障碍", "字一多就停笔，他是在走神，还是已经写累了？",
     "LUX181"),
    ("2E", "数独明明想好了，一填就忘。有没有办法不用全靠脑子记？",
     ("Q049-H2", "拿做数独之类的题目来说", None)),
    ("谱系", "孩子想加入别人的游戏，又怕被拒绝。在家怎么陪他演一遍？",
     "LUX045"),
    ("天赋", "限时计算做得很快，为什么碰到巧算还是只会列竖式？",
     "LUX134", "LUX207"),
    ("边缘智力", "题意没弄懂，计算又很吃力。两样要放在一道题里练吗？",
     "LUX294"),
    ("2E × 读写障碍", "分数会算，碰到“男生比女生多三分之一”就卡住。到底多了谁的三分之一？",
     ("LUX343", None, "往往是个大问号。"), "LUX255"),
    ("谱系 × 2E", "孩子对电梯的细节如数家珍，换个题材就没兴趣。总用电梯出题，会不会太单一？",
     ("Q027-H1", "他对某一个主题", "控制感。"), "Q029-H1"),
    ("边缘智力", "才做几分钟就坚持不下去了，要把时间一点点硬拉长吗？",
     "LUX165"),
    ("天赋", "孩子有喜欢的东西，怎么让爱好慢慢变成一项本领？",
     "LUX132"),
]


def excerpt(records, pick):
    key, start, end = (pick, None, None) if isinstance(pick, str) else pick
    row = records[key]
    if key.startswith("Q") and row.get("grade") != "green":
        raise ValueError(f"{key} 不在可选绿标内")
    raw = row["text"]
    first = raw.index(start) if start else 0
    last = raw.index(end, first) + len(end) if end else len(raw)
    quote = raw[first:last]
    if not quote.strip() or "\n" in quote or quote != quote.strip() or not row["speaker"]:
        raise ValueError(f"{key} 摘录边界或讲述人需复核")
    return key, row["speaker"], quote


def render(source):
    data = source.read_text(encoding="utf-8").split('id="library-data">', 1)[1].split("</script>", 1)[0]
    entries = [row for student in json.loads(data)["students"] for row in student["passages"]]
    records = {row["id"]: row for row in entries}
    if len(records) != len(entries):
        raise ValueError("话术库编号重复")
    rows = []
    doc = ["# 家长问答｜学习与日常表现",
           "问题按家长遇到的情境拟写，回答逐段摘自铁三角《话术库》整理稿。每段下方列出讲述人和原库编号。不同编号可能来自不同访谈。",
           "方向用于匹配教学问题。交叉问答把同一情境下的两种困难或优势放在一起讨论，不能据此推断原访谈学生的诊断。"]
    for label, question, *picks in PICKS:
        directions = label.split(" × ") if label else []
        ids, speakers, quotes = zip(*(excerpt(records, pick) for pick in picks))
        if len(directions) > 1 and not any(records[k]["secondaryTagIds"] for k in ids):
            raise ValueError(f"交叉问答缺少原库交叉标注 {question}")
        doc.append(f"## {label or '通用'}　{question}")
        for key, speaker, quote in zip(ids, speakers, quotes):
            doc.extend(["> " + quote, f"《话术库》 · {speaker} · {key}"])
        rows.append(dict(q=question, a="\n\n".join(quotes), refs=ids, speakers=speakers, **{"for": directions}))
    return {"static/qna.json": json.dumps(rows, ensure_ascii=False, indent=2) + "\n",
            "QNA.md": "\n\n".join(doc) + "\n"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="本机的 话术库.html")
    parser.add_argument("--check", action="store_true", help="只核对两个文件，不写入")
    args = parser.parse_args()
    for name, text in render(args.source).items():
        if args.check:
            if (ROOT / name).read_text(encoding="utf-8") != text:
                raise SystemExit(f"{name} 与选段不一致")
        else:
            (ROOT / name).write_text(text, encoding="utf-8")
        print(name, len(PICKS), "题，核对通过" if args.check else "题，已生成")
