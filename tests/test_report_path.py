"""Synthetic fixtures only. These tests check extraction, not teaching classifications."""

import io
import zipfile

import pytest
from PIL import Image, ImageDraw

import extract
from rules import FLAGS, W4, W5


@pytest.mark.parametrize(
    "text",
    [
        "家长自述：确诊ASD",
        "家族史：\n诊断：\nASD",
        "不\n排除ADHD",
        "待查\n诊断：ASD",
        "诊断：ASD\n可能",
        "诊断：书写障碍\n待确认",
        "诊断：疑似书写障碍",
        "初步诊断：书写障碍",
        "书写障碍风险较高",
        "临床诊断：未见ASD、书写障碍",
        "孤独症谱系障碍评估量表",
        "诊断：ADHD，疑似 ASD",
        "本次未达到 ADHD 诊断标准",
        "未排除ADHD",
        "尚不能\n排除 ADHD",
        "ADHD筛查阴性",
        "无明确证据排除ADHD",
    ],
)
def test_inconclusive_or_attributed_findings(text):
    assert extract.select(text)["flags"] == []


@pytest.mark.parametrize(
    "text, expected",
    [
        ("诊断：明确排除注意缺陷/多动障碍（ADHD）。", [FLAGS[0]]),
        ("临床诊断：\n孤独症谱系障碍（ＡＳＤ）", [FLAGS[1]]),
        ("确诊：书写表达障碍", [FLAGS[2]]),
        ("最终诊断：ASD、书写障碍", sorted(FLAGS[1:])),
    ],
)
def test_explicit_conclusions(text, expected):
    assert extract.select(text)["flags"] == expected


@pytest.mark.parametrize(
    "text",
    [
        "韦氏成人智力量表",
        "韦氏幼儿智力量表",
        "WPPSI-IV",
        "韦氏儿童智力量表第三版",
        "WISC-III",
        "WISC-VI",
        "WISC-IV\nWISC-V",
        "WISC-IV\nWAIS-IV",
    ],
)
def test_reject_unsupported_or_mixed_scales(text):
    assert extract.select(text + "\n言语理解: 119\n工作记忆: 78")["indices"] == {}


def test_multiple_numbers_disagreement_and_abbreviation_mismatch():
    assert not extract.select("WISC-IV\n言语理解\n39\n118\n88\n110-125")["indices"]
    assert not extract.select("WISC-IV\n言语理解（WMI）: 118\nWMI:91\n工作记忆:96")[
        "indices"
    ]
    assert not extract.select("WISC-IV\nVSI:134\nFRI:106\n总智商:122")["indices"]
    assert not extract.select("WISC-V\nPRI:123\n言语理解百分等级:99")["indices"]
    assert extract.select("WISC-Ⅳ\nVCI:120，PRI:105，WMI:97，PSI:71。")[
        "indices"
    ] == dict(zip(W4, [120, 105, 97, 71]))


def test_english_composites_and_nonmatching_percentiles():
    table = """WISC-V is administered.
Composite Score Percentile Range
Verbal Comprehension 100 50 Average
Visual Spatial 115 84 High Average
Fluid Reasoning 130 98 Extremely High
Working Memory 85 16 Low Average
Processing Speed 70 2 Very Low
Full Scale IQ 90 25 Average
"""
    assert extract.select(table)["indices"] == dict(zip(W5, [100, 115, 130, 85, 70]))
    assert "视觉空间" not in extract.select(table.replace("115 84", "115 1"))["indices"]
    assert not extract.select(table.replace("Composite Score", "Scaled Score"))[
        "indices"
    ]


def test_captioned_table_requires_an_independent_check():
    table = """韦氏儿童智力量表第四版
量表分 合成分数 百分等级 95%置信区间
言语理解： 40 115 84 107-123
知觉推理： 55 80 84 107-123
工作记忆： 15 70 2 61-79
加工速度： 10 6 3 61-84
全量表： 120 100 50 96-104
"""
    assert extract.select(table)["indices"] == {"言语理解": 115, "工作记忆": 70}


def test_rendered_grid_uses_named_cells_and_independent_evidence(monkeypatch):
    page = Image.new("L", (500, 720), 255)
    pen = ImageDraw.Draw(page)
    for x in [30, 70, 100, 166, 196, 230]:
        pen.line((x, 461, x, 540), fill=0, width=2)
    for y in [461, 480, 492, 504, 516, 528, 540]:
        pen.line((30, y, 230, y), fill=0, width=2)

    def synth_ocr(im, language, n):
        if n == 5:
            return [k + "指数" for k in W4] + ["总智商"]
        return [
            "102",
            "116",
            "99",
            "91",
            "120",
            "55",
            "86",
            "1",
            "27",
            "91",
            "95-109",
            "106-122",
            "40-55",
            "85-98",
            "107-130",
        ]

    monkeypatch.setattr(extract, "_ocr_rows", synth_ocr)
    assert extract._grid_scores(page) == {
        "言语理解": 102,
        "知觉推理": 116,
        "加工速度": 91,
    }
    assert extract._with_grid(page, "WPPSI-IV") == "WPPSI-IV"


def test_embedded_image_must_not_borrow_main_document_heading(monkeypatch):
    monkeypatch.setattr(extract, "count", 0)
    monkeypatch.setattr(extract, "size", 0)
    monkeypatch.setattr(extract, "sample", lambda im, art: "工作记忆: 64")
    png = io.BytesIO()
    Image.new("L", (10, 10)).save(png, "PNG")
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr("word/document.xml", "<doc><p>WISC-IV</p><p>言语理解: 130</p></doc>")
        z.writestr("word/media/test.png", png.getvalue())
    assert extract.scan(data.getvalue(), "docx") == [
        {"indices": {"言语理解": 130}, "flags": []}
    ]


def test_zip_preserves_report_boundaries(monkeypatch):
    monkeypatch.setattr(extract, "count", 0)
    monkeypatch.setattr(extract, "size", 0)
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        for n, text in enumerate(("知觉推理: 116", "加工速度: 74")):
            doc = io.BytesIO()
            with zipfile.ZipFile(doc, "w") as nested:
                nested.writestr(
                    "word/document.xml", f"<doc><p>WISC-IV</p><p>{text}</p></doc>"
                )
            z.writestr(f"{n}.docx", doc.getvalue())
    assert extract.scan(data.getvalue(), "zip") == [
        {"indices": {"知觉推理": 116}, "flags": []},
        {"indices": {"加工速度": 74}, "flags": []},
    ]


def test_font_radicals_and_roman_numeral_heading():
    assert extract.select("⻙⽒⼉童智⼒量表-第四版\n⾔语理解:116\n⼯作记忆:95")[
        "indices"
    ] == {"言语理解": 116, "工作记忆": 95}
    assert extract.select("WISC–Ⅲ\n知觉推理:128")["indices"] == {}


@pytest.mark.parametrize("caption", ["WISC-I", "WISC-VII", "WISC-Ⅵ", "韦氏儿童第七版"])
def test_other_edition_not_silently_accepted(caption):
    assert not extract.select(caption + "\n工作记忆:92\n加工速度:115")["indices"]


@pytest.mark.parametrize("negation", ["无", "未发现", "并非", "否认", "不支持", "不是"])
def test_negation_scopes_an_entire_diagnostic_list(negation):
    assert not extract.select("临床诊断：" + negation + "ASD、书写障碍")["flags"]
