"""用本机话术库核验选段。公开问答和内部核对表分开生成。"""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 问题和方向由编辑拟定。选段写编号，或写 (编号, 摘录起点, 摘录终点)，两端均包含。
# 前 21 个位置保留原来的方向和场景，历史结果按数组下标查找。新问题只在末尾追加。
PICKS = [
    ("2E", "孩子讲题时思路很清楚，怎么一动笔就卡住了？",
     "LUX131", ("Q049-H1", "就像脑子里", "最终的笔试表现。")),
    ("2E", "孩子很会推算，却读不懂长题。所有数学题都要降难度吗？",
     "LUX244", ("LUX253", None, "等差数列、等比数列等。")),
    ("2E", "题意听得懂，计算步骤一多就出错，怎么帮他少算几步？",
     "LUX098", ("LUX276", None, "不需要列竖式。")),
    ("边缘智力", "昨天还会背平行线的定义，今天换张图怎么就认不出来了？",
     ("Q067-H4", "比如问他平行线是什么", "再往高级一点的内容自然也不会。")),
    ("边缘智力", "老师说孩子理解慢，我怎么知道他慢在哪儿？",
     "LUX194", ("Q067-H1", "比如直接问孩子", "一共是 5 个。")),
    ("ADHD", "书包放下半天都没打开，除了催作业，我还能说什么？",
     "Q046-H1", "LUX229"),
    ("ADHD", "拼机器人、写程序能坐很久，为什么做数学作业就坐不住？",
     "LUX289"),
    ("谱系", "一改安排孩子就急。什么时候跟他商量改规矩？",
     ("Q041-H1", "很多事情都要提前跟他商定", None), "LUX227"),
    ("谱系", "孩子总讲自己喜欢的事，别人插不上话。我该观察什么？",
     ("LUX239", None, "他愿不愿意接受。"), "Q028-H1"),
    ("谱系", "孩子画了很久，除了夸好看，我还能跟他聊什么？",
     ("LUX358", None, "每个空都填满了。"), ("LUX278", None, "他在想什么呢？”")),
    ("读写障碍", "单个字都认识，连成一道题就读不懂。我还要帮他读吗？",
     "LUX174", "Q045-H1"),
    ("读写障碍", "竖式越写越歪，数字也总看错。先练字还是先练对齐？",
     "LUX198", "LUX150"),
    ("天赋", "校内数学学得轻松，刚开始学奥数就要做《高斯导引》吗？",
     "Q096-L1"),
    ("天赋", "简单的推理题一眼就看出答案了，接下来可以挑战什么？",
     ("LUX038", None, "有意义的推理过程。"), ("Q035-H2", "我们可以给他做一些提前学", "应用到物理上。")),
    ("2E × 读写障碍", "孩子明明会讲，七道题却总空两道。写字太累，作业怎么改？",
     ("Q044-H2", "举个例子，如果孩子现在", None), ("Q049-H1", "学数学时可以多靠口述", None)),
    ("谱系 × 读写障碍", "孩子来回翻题找条件，又觉得画图显得笨，怎么办？",
     "LUX016", "LUX346"),
    ("边缘智力 × 读写障碍", "孩子自己读不下题，听完也列不出算式。线段图先学到哪一步？",
     "LUX197", "LUX077"),
    ("谱系 × 2E", "孩子很会找规律，却只肯用一种解法，怎么教他新方法？",
     ("Q073-H1", "他学了一个方法", "熟悉的路径对他来说特别有安全感。"),
     ("Q083-H2", "跟这类孩子交流时", None),
     ("Q027-H1", "学新东西也一样", "效果才会更好。")),
    ("2E × 边缘智力", "数学符号学得吃力，手工却做得很好。要把时间都用来补数学吗？",
     ("Q017-H2", "把孩子发展好的优势领域优先拔高", None)),
    ("", "一读题就走神，要不要让孩子每次都圈关键词？",
     "LUX118", "Q104-H2"),
    ("", "作业没写完也要交吗？怎么让老师知道题量或难度不合适？",
     "LUX251"),
    ("ADHD", "只有写作业才拖，和穿衣、出门也拖，提醒的办法一样吗？",
     "Q086-H1"),
    ("ADHD", "刚坐下就问还要写多久。中途一走神，我要马上停下来讲吗？",
     "Q104-H3"),
    ("读写障碍", "字一多就停笔，是走神了，还是写累了？",
     "LUX181"),
    ("2E", "做数独时明明想好了，一填就忘，怎么少靠记忆？",
     ("Q049-H2", "拿做数独之类的题目来说", None)),
    ("谱系", "孩子想加入别人的游戏，又怕被拒绝。在家怎么陪他练？",
     "LUX045"),
    ("天赋", "限时计算做得很快，碰到巧算怎么还是只会列竖式？",
     "LUX134", "LUX207"),
    ("边缘智力", "题意没弄懂，计算又很吃力，要放在一道题里一起练吗？",
     "LUX294"),
    ("2E × 读写障碍", "“男生比女生多三分之一”，到底多了谁的三分之一？",
     ("LUX343", None, "往往是个大问号。"), "LUX255"),
    ("谱系 × 2E", "孩子一说电梯就来劲，换个题材就没兴趣。总用电梯出题，会不会太单一？",
     ("Q027-H1", "他对某一个主题", "控制感。"), "Q029-H1"),
    ("边缘智力", "做题几分钟就坚持不下去，要一点点把时间拉长吗？",
     "LUX165"),
    ("天赋", "怎么把孩子的爱好变成一门本领？",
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


def read_copy():
    text = (ROOT / "QNA.md").read_text(encoding="utf-8")
    title, *sections = text.strip().split("\n## ")
    if title.strip() != "# 家长问答" or len(sections) != len(PICKS):
        raise ValueError("请核对问答标题和数量")
    result = []
    for section, (label, question, *_picks) in zip(sections, PICKS):
        q, answer = section.strip().split("\n\n", 1)
        if q != question or not answer.strip():
            raise ValueError(f"问题与内部核对表不一致 {question}")
        result.append({"q": q, "a": answer, "for": label.split(" × ") if label else []})
    return result


def render(source):
    data = source.read_text(encoding="utf-8").split('id="library-data">', 1)[1].split("</script>", 1)[0]
    entries = [row for student in json.loads(data)["students"] for row in student["passages"]]
    records = {row["id"]: row for row in entries}
    if len(records) != len(entries):
        raise ValueError("话术库编号重复")
    rows = read_copy()
    internal = []
    for row, (_, question, *picks) in zip(rows, PICKS):
        if not picks:
            raise ValueError(f"缺少选段 {question}")
        sources = []
        for pick in picks:
            key, speaker, quote = excerpt(records, pick)
            sources.append({"id": key, "speaker": speaker,
                            "sha256": hashlib.sha256(quote.encode()).hexdigest()})
        if len(row["for"]) > 1 and not any(records[s["id"]]["secondaryTagIds"] for s in sources):
            raise ValueError(f"交叉问答缺少原库交叉标注 {question}")
        internal.append({"question": question, "sources": sources})
    return {name: json.dumps(value, ensure_ascii=False, indent=2) + "\n"
            for name, value in [("static/qna.json", rows), ("tools/qna_sources.json", internal)]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="本机的 话术库.html")
    parser.add_argument("--check", action="store_true", help="只核对，不写入")
    args = parser.parse_args()
    for name, text in render(args.source).items():
        if args.check:
            if (ROOT / name).read_text(encoding="utf-8") != text:
                raise SystemExit(f"{name} 与选段或家长稿不一致")
        else:
            (ROOT / name).write_text(text, encoding="utf-8")
        print(name, len(PICKS), "题，核对通过" if args.check else "题，已生成")
