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


def _read_synthetic_scan(monkeypatch, preview, *passes):
    monkeypatch.setattr(extract, "count", 0)
    monkeypatch.setattr(extract, "pages", 0)
    seen = []

    def ocr(data, language, *args, layout=6):
        assert language == "chi_sim+eng"
        if data.startswith(b"\xff\xd8"):
            return preview
        assert data.startswith(b"\x89PNG")
        seen.append(layout)
        return passes[len(seen) - 1]

    monkeypatch.setattr(extract, "_tesseract", ocr)
    image = io.BytesIO()
    Image.new("RGB", (200, 150), "white").save(image, "PNG")
    result = extract.scan(image.getvalue(), "png")[0]
    return result, seen


def test_plain_scan_does_not_promote_a_lossy_digit_error(monkeypatch):
    preview = "WISC-IV\n言语理解 110\n知觉推理 “100\n工作记忆 70\n加工速度 95\n待查ASD"
    clean = "WISC-IV\n言语理解 110\n知觉推理 100\n工作记忆 90\n加工速度 95"
    result, modes = _read_synthetic_scan(monkeypatch, preview, clean, clean, clean)
    assert result == {"indices": dict(zip(W4, [110, 100, 90, 95])), "flags": []}
    assert modes == [4, 6, 4]


def test_plain_scan_holds_conflict_even_with_two_agreeing_reads(monkeypatch):
    page = "WISC-IV\n工作记忆 90\n加工速度 95"
    result, _ = _read_synthetic_scan(
        monkeypatch, page, page, page.replace("90", "70"), page
    )
    assert result["indices"] == {"加工速度": 95}


def test_plain_scan_missing_value_is_not_a_second_vote(monkeypatch):
    page = "WISC-IV\n工作记忆 90\n加工速度 95"
    incomplete = "WISC-IV\n工作记忆 ?0\n加工速度 95"
    result, _ = _read_synthetic_scan(monkeypatch, page, page, incomplete, incomplete)
    assert result["indices"] == {"加工速度": 95}


def test_plain_scan_retries_split_columns_but_does_not_guess_order(monkeypatch):
    split = "WISC-IV\n言语理解\n知觉推理\n工作记忆\n加工速度\n98\n95\n90\n96"
    full = "WISC-IV\n言语理解 98\n知觉推理 95\n工作记忆 90\n加工速度 96"
    result, modes = _read_synthetic_scan(
        monkeypatch, full, split, full, split, full, full
    )
    assert result["indices"] == dict(zip(W4, [98, 95, 90, 96]))
    assert modes == [4, 6, 4, 6, 6]


@pytest.mark.parametrize(
    "page",
    [
        "韦氏儿童智力量表第四版\n评估报告",
        "WPPSI-IV\n工作记忆 90",
        "WISC-IV\n百分位\n工作记忆 90",
        "WISC-IV\n置信区间\n工作记忆 90",
        "WISC-IV\n指数 量表分总和 合成分数 百分等级\n言语理解 40 112 79",
        "临床诊断：孤独症谱系障碍",
    ],
)
def test_plain_scan_does_not_reprocess_other_layouts(monkeypatch, page):
    result, modes = _read_synthetic_scan(monkeypatch, page)
    assert modes == []
    assert result == extract.select(page)


def _synthetic_columns(n):
    pic = Image.new("L", (320, 80 * (n + 1)), 255)
    pen = ImageDraw.Draw(pic)
    pen.rectangle((10, 5, 160, 45), 0)
    for i in range(1, n + 1):
        y = i * 80
        pen.rectangle((10, y, 170, y + 40), 0)
        pen.rectangle((220, y, 272, y + 40), 0)
    return pic


@pytest.mark.parametrize("edition", [W4, W5])
def test_columns_use_actual_labels_and_reject_conflicts(monkeypatch, edition):
    # The physical order differs from the questionnaire, and one label is
    # unreadable on the first pass. Neither ordering nor a missing value is guessed.
    names = list(reversed(edition))
    scores = ["109", "90", "102", "98", "93"][: len(names)]
    runs = iter([[""] * len(names), names, scores, [scores[0], "70", "", *scores[3:]]])
    monkeypatch.setattr(extract, "_ocr_rows", lambda *args: next(runs))
    result = extract._plain_indices(_synthetic_columns(len(names)), set(edition))
    assert result == {
        name: int(x)
        for i, (name, x) in enumerate(zip(names, scores))
        if i not in (1, 2)
    }


def test_columns_reject_anonymous_rows_and_extra_cells(monkeypatch):
    pic = _synthetic_columns(len(W4))
    monkeypatch.setattr(extract, "_ocr_rows", lambda *args: ["工作记忆"] * len(W4))
    assert extract._score_columns(pic, set(W4)) is None
    monkeypatch.setattr(extract, "_ocr_rows", lambda *args: pytest.fail("invalid grid"))
    ImageDraw.Draw(pic).rectangle((300, 80, 317, 110), 0)
    assert extract._score_columns(pic, set(W4)) is None
    assert extract._score_columns(pic, set(W5)) is None
    assert extract._score_columns(pic, set(W4 + W5)) is None


@pytest.mark.parametrize(
    "heading",
    [
        "百分等级",
        "百分位",
        "原始分",
        "置信区间",
        "总分",
        "分测验原始总分",
        "量表分之和",
    ],
)
def test_non_composite_headers_block_both_inline_and_detached_numbers(heading):
    body = f"WISC-IV\n指数 | {heading}\n言语理解 | 84\n知觉推理 | 50"
    assert extract.select(body)["indices"] == {}
    assert extract.select(f"WISC-V\n{heading}\n加工速度\n70")["indices"] == {}


def test_missing_composite_cell_does_not_shift_percentile_left():
    text = "WISC-IV\n指数 | 合成分数 | 百分等级\n言语理解 | | 84\n加工速度 | 85 | 16"
    assert extract.select(text)["indices"] == {"加工速度": 85}


def test_later_note_does_not_hide_named_indices():
    text = (
        "WISC-IV\n言语理解指数:115\n加工速度指数:89\n备注：百分等级与原始分不能互换。"
    )
    assert extract.select(text)["indices"] == {"言语理解": 115, "加工速度": 89}


@pytest.mark.parametrize(
    "text",
    [
        "家长反映：\n诊断：ASD",
        "初步诊断：\n诊断：书写障碍",
        "家长自述：\n\n诊断：ASD",
        "诊断：ASD\n\n待排",
        "确诊：书写障碍\n\n尚未确诊",
        "临床诊断：注意缺陷/多动障碍（ADHD）",
        "临床诊断：ADHD，排除ADHD",
    ],
)
def test_ineligible_statement_boundaries(text):
    assert not extract.select(text)["flags"]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("明确诊断：排除ADHD", [FLAGS[0]]),
        ("诊断：ASD，排除ADHD", sorted(FLAGS[:2])),
        ("确诊：孤独症谱系障碍（ASD），确诊书写障碍", sorted(FLAGS[1:])),
        ("临床诊断：ASD，未确诊书写障碍", [FLAGS[1]]),
    ],
)
def test_separate_explicit_diagnostic_clauses(text, expected):
    assert extract.select(text)["flags"] == expected


def test_retry_damaged_diagnostic_needs_agreement_and_preserves_raw_score_layout(
    monkeypatch,
):
    page = Image.new("L", (320, 320), 255)
    original = "评估结论\n诊断：孤独证谱系障碍\n言语理解 40 115 84 107-123"
    clear = original.replace("证", "症")
    passes = iter([clear, original, clear, clear])
    monkeypatch.setattr(extract, "_tesseract", lambda *args: next(passes))
    assert extract._check_diagnostic_lines(page, original) == original
    checked = extract._check_diagnostic_lines(page, original)
    assert checked.splitlines()[-1] == original.splitlines()[-1]
    assert extract.select(checked)["flags"] == [FLAGS[1]]
    for prefix in ("家长自述", "初步诊断", "建议", "待查", "不能排除", "疑似"):
        suspect = prefix + "\n" + original
        assert extract._check_diagnostic_lines(page, suspect) == suspect


def test_grid_recovery_requires_a_named_row_and_repeated_digits(monkeypatch):
    image = Image.new("L", (1110, 325), 255)
    monkeypatch.setattr(extract, "_perspective_grid", lambda im: image)
    labels = [k + "指数" for k in W4] + ["总智商"]
    digits = [
        "100",
        "115",
        "70",
        "85",
        "120",
        "50",
        "84",
        "2",
        "16",
        "91",
        "92-108",
        "107-123",
        "61-79",
        "77-93",
        "111-129",
    ]
    # One conflicting value, one single observation, one displaced label.
    bad = digits.copy()
    bad[1] = "95"
    missing = digits.copy()
    missing[2] = ""
    labels[3] = "全量表"
    reads = iter([labels, labels, digits, missing, missing, bad[:2] + missing[2:]])
    monkeypatch.setattr(extract, "_ocr_rows", lambda *args: next(reads))
    assert extract._recover_grid(image) == {"言语理解": 100}


@pytest.mark.parametrize("edition", [W4, W5])
def test_printed_table_checks_actual_header_and_cross_checks_rows(monkeypatch, edition):
    image = Image.new("L", (700, 900), 255)
    pen = ImageDraw.Draw(image)
    for i in range(len(edition) + 3):
        y = 100 + i * 70
        pen.line((30, y, 670, y), fill=0, width=3)
    for x in [30, 140, 280, 400, 560, 670]:
        pen.line((x, 100, x, 100 + (len(edition) + 2) * 70), fill=0, width=3)
    title = "WISC-IV" if edition == W4 else "WISC-V"
    content = title + "\n指数 量表分 合成分数 百分等级 置信区间\n"
    content += "言语理解指数 35 100 50 93-107\n"
    content += edition[1] + "指数 30 85 84 77-93\n"
    content += edition[2] + "指数 24 115 84 92-108\n"
    content += "总智商 80 100 50 95-105"
    monkeypatch.setattr(extract, "_tesseract", lambda *args: content)
    assert extract._printed_table(image, title, set(edition)) == (
        title,
        {"言语理解": 100},
    )
    monkeypatch.setattr(
        extract, "_tesseract", lambda *args: content.replace("合成分数", "其他")
    )
    assert extract._printed_table(image, title, set(edition)) == (title, {})


def test_no_composite_score_column_even_if_raw_total_is_a_plausible_index():
    text = """儿童韦氏第五版 WISC-V
项目 | 原始分合计 | 百分位 | 90%置信区间 | 等级
言语理解 | 93 | 89 | 110-125 | 较高
加工速度 | 69 | 42 | 90-103 | 一般
工作记忆 | 84 | 65 | 95-110 | 一般
"""
    assert extract.select(text)["indices"] == {}


def _printed_cells(monkeypatch, reads):
    gray = Image.new("L", (700, 800), 255)
    rows = [(80 * i, 80 * i + 2) for i in range(8)]
    cols = [(130 * i, 130 * i + 2) for i in range(6)]
    it = iter(reads)
    monkeypatch.setattr(extract, "_ocr_rows", lambda *args: next(it))
    return extract._headed_cells(gray, rows, cols, set(W5))


def test_ignore_two_line_raw_score_table(monkeypatch):
    header = ["项目", "原始分合计", "百分位", "90%置信区间", "等级"]
    assert _printed_cells(monkeypatch, [header]) == {}


def test_two_line_actual_score_header_and_physical_row_cross_checks(monkeypatch):
    header = ["指数名称", "合成分百分等级", "量表分", "主指数合成分", "95%置信区间"]
    names = ["视觉空间", "言语理解", "工作记忆", "加工速度", "总智商", "流体推理"]
    scores = ["115", "100", "85", "70", "90", "130"]
    percentile = ["84", "50", "16", "2", "25", "98"]
    interval = ["107-123", "92-108", "77-93", "62-78", "83-97", "122-138"]
    digits = scores + percentile + interval
    assert _printed_cells(monkeypatch, [header, names, digits, digits]) == {
        "视觉空间": 115,
        "言语理解": 100,
        "工作记忆": 85,
        "加工速度": 70,
        "流体推理": 130,
    }
    # The same physical row must agree twice, with both cross-checks intact.
    damaged = digits.copy()
    damaged[6 + 1] = "18"
    damaged[12 + 2] = "90-105"
    second = damaged.copy()
    second[3] = "90"
    assert _printed_cells(monkeypatch, [header, names, damaged, second]) == {
        "视觉空间": 115,
        "流体推理": 130,
    }


def test_report_previews_use_corresponding_original_page_only(monkeypatch):
    import base64

    stream = io.BytesIO()
    pages = [Image.new("RGB", (170, 200), color) for color in ("white", "red", "blue")]
    pages[0].save(stream, "PDF", save_all=True, append_images=pages[1:])
    lines = iter(("家长转述：ADHD", "诊断：ADHD", "WISC-IV\n言语理解 108\n加工速度 85"))
    monkeypatch.setattr(extract, "sample", lambda im, art: next(lines))
    views = []
    records = extract.scan(stream.getvalue(), "pdf", views=views)
    assert [v["page"] for v in views] == [2, 3]
    assert views[0]["flags"] == ["明确诊断 ADHD"] and not views[0]["indices"]
    assert views[1]["indices"] == {"言语理解": 108, "加工速度": 85}
    assert records == [{"flags": [], "indices": views[1]["indices"]}]
    for v, channel in zip(views, (0, 2)):
        with Image.open(io.BytesIO(base64.b64decode(v["image"]))) as image:
            assert image.getpixel((10, 10))[channel] > 245
            assert image.getpixel((10, 10))[2 - channel] < 10


@pytest.mark.parametrize(
    "text,diagnosis,symptoms,interest",
    [
        ("门诊诊断：1.注意缺陷与多动障碍；2.广泛性发育障碍？", True, False, False),
        ("疾病诊断：\n1、睡眠障碍\n2、ADHD", True, False, False),
        ("临床诊断：注意力障碍", False, True, False),
        ("诊断：\n1.注意力问题；2.多动", False, True, False),
        ("综合注意力重度异常", False, True, False),
        ("老师反馈：上课时经常注意力不集中。", False, True, False),
        ("现病史：进行喜爱活动时非常专注。", False, False, True),
        ("诊断：ADHD\n对自己喜欢的事情注意力特别集中。", True, False, True),
        ("临床诊断：ADHD待查", False, False, False),
        ("家族史：\n诊断：1.失眠\n2.ADHD", False, False, False),
        ("否认：\n对自己喜欢的事情注意力特别集中。", False, False, False),
        ("综合注意力中度异常\n待确认", False, False, False),
        ("家族史：\n临床诊断：ADHD", False, False, False),
        ("没有对感兴趣的事高度专注。", False, False, False),
        ("注意力测试量表\nADHD阳性\n分心 8 分", False, False, False),
        ("建议检查是否有注意力问题。", False, False, False),
        ("诊断：疑似注意力问题", False, False, False),
        ("可能在喜欢的活动中高度专注", False, False, False),
    ],
)
def test_current_report_distinguishes_diagnosis_and_observations(text, diagnosis, symptoms, interest):
    from rules import ADHD_DX, ATTENTION_PROBLEM, INTEREST_FOCUS

    part = extract.current_report(text, extract.select(text))
    assert (ADHD_DX in part["flags"]) is diagnosis
    assert (ATTENTION_PROBLEM in part.get("observations", [])) is symptoms
    assert (INTEREST_FOCUS in part.get("observations", [])) is interest
    assert not set(part["flags"]) & {ATTENTION_PROBLEM, INTEREST_FOCUS}


def test_raster_page_with_long_header_still_reads_visible_content(monkeypatch):
    import pypdfium2 as pdf
    from rules import ADHD_DX

    header = "综合评估中心出具的评估报告文件，本页由医院统一打印并加盖专用印章。"

    class Page:
        def get_textpage(self):
            return self

        def get_text_bounded(self):
            return header

        def get_objects(self, filter):
            assert filter == [pdf.raw.FPDF_PAGEOBJ_IMAGE]
            return iter([object()])

    monkeypatch.setattr(extract, "pdf_image", lambda *args: "pixels")
    monkeypatch.setattr(extract, "sample", lambda img, art: ("诊断：ADHD", {W5[1]: 109}))
    text, scores = extract.pdf_report_page(Page())
    assert header in text and scores == {W5[1]: 109}
    assert ADHD_DX in extract.current_report(text, {"flags": []})["flags"]


@pytest.mark.parametrize("bad", [0, -1, float("nan"), float("inf")])
def test_pdf_page_dimensions_before_render(bad):
    class Page:
        def get_size(self):
            return (200, bad)

    with pytest.raises(ValueError):
        extract.pdf_image(Page(), 320)


def test_zip_ignores_companion_text_but_not_other_extensionless_files(monkeypatch):
    monkeypatch.setattr(extract, "count", 0)
    picture = io.BytesIO()
    Image.new("RGB", (120, 120)).save(picture, "PNG")

    def archive(note, include_picture=True):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as z:
            z.writestr("说明/README", note)
            if include_picture:
                z.writestr("a.png", picture.getvalue())
        return stream.getvalue()

    assert len(extract.scan(archive("说明"), "zip", True, current=True)) == 1
    for src in (archive("说明", False), archive(b"\x00"), archive(b"\xff"), archive(b"x"*65537)):
        with pytest.raises(ValueError):
            extract.scan(src, "zip", True, current=True)
