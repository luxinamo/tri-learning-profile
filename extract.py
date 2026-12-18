"""Bounded offline file extraction in a short-lived child with no credentials."""

import base64
import io
import itertools
import json
import math
import re
import resource
import stat
import subprocess
import sys
import unicodedata
import zipfile
from pathlib import PurePosixPath

from defusedxml.ElementTree import fromstring
from PIL import Image, ImageChops, ImageFilter, ImageOps
from pillow_heif import register_heif_opener

from rules import (
    ADHD_DX, ATTENTION_PROBLEM, BORDERLINE_DX, DELAY_DX, FLAGS, IMPULSE_DX,
    INTEREST_FOCUS, ODD_DX, REPORT_FLAGS, TWICE_DX, W4, W5,
)

M = 1024 * 1024
register_heif_opener()
Image.MAX_IMAGE_PIXELS = 30000000
IMAGES = {
    "jpg": "JPEG",
    "jpeg": "JPEG",
    "png": "PNG",
    "heic": "HEIF",
    "heif": "HEIF",
    "webp": "WEBP",
    "bmp": "BMP",
    "tiff": "TIFF",
    "tif": "TIFF",
}
count = 0
pages = 0
size = 0


def archive(data, office):
    global size
    z = zipfile.ZipFile(io.BytesIO(data))
    if len(z.infolist()) > (300 if office else 50):
        raise ValueError
    seen = set()
    for f in z.infolist():
        path = PurePosixPath(f.filename)
        if (
            f.flag_bits & 1
            or path.is_absolute()
            or ".." in path.parts
            or "\\" in f.filename
            or ":" in f.filename
            or stat.S_ISLNK(f.external_attr >> 16)
            or f.filename in seen
            or f.file_size > 32 * M
            or f.file_size > max(3 * M, 200 * f.compress_size)
        ):
            raise ValueError
        seen.add(f.filename)
        size += f.file_size
        if size > 80 * M:
            raise ValueError
        if "vbaproject" in f.filename.lower() or "/embeddings/" in f.filename.lower():
            raise ValueError
    return z


def sample(im, art):
    global pages
    pages += 1
    if pages > 32:
        raise ValueError
    if im.width * im.height > 30000000:
        raise ValueError
    im.thumbnail((1200, 1200) if art else (2100, 2100))
    im = ImageOps.exif_transpose(im).convert("RGB")
    out = io.BytesIO()
    im.save(out, "JPEG", quality=86)
    if art:
        return base64.b64encode(out.getvalue()).decode()
    text = _tesseract(out.getvalue(), "chi_sim+eng")
    text = _check_diagnostic_lines(im, text)
    page = _with_grid(im, text)
    # Keep the independent table checks. For plain score rows the lossy page
    # preview locates the scale only: even a legible 90 can become 70 here.
    heading = _compact(text)
    allowed = _version(heading)
    if (
        page != text
        or not allowed
        or re.search(
            r"合成分数|置信区间|百分等级|百分位|原始分|量表分|COMPOSITESCORE|CONFIDENCEINTERVAL|PERCENTILE|RAWSCORE|SCALEDSCORE",
            heading,
        )
        or not select(text)["indices"]
    ):
        return page
    return page, _plain_indices(im, allowed)


def _bands(projection):
    parts = []
    for x, ink in enumerate(projection):
        if not ink:
            continue
        if not parts or x - parts[-1][1] > 2:
            parts.append([x, x + 1])
        else:
            parts[-1][1] = x + 1
    return parts


def _score_columns(gray, allowed):
    """Only simple two-column sheets with one heading and the exact set of index labels."""
    if allowed not in (set(W4), set(W5)):
        return None
    ink = gray.point(lambda v: 255 if v < 140 else 0)
    bands = _bands(ink.getprojection()[1])
    if len(bands) != len(allowed) + 1:
        return None
    names = [Image.new("L", (420, len(allowed) * 80), 255) for _ in range(2)]
    digits = [Image.new("L", (192, len(allowed) * 80), 255) for _ in range(2)]
    for i, (y0, y1) in enumerate(bands[1:]):
        row = ink.crop((0, y0, ink.width, y1))
        h = y1 - y0
        pieces = _bands(row.getprojection()[0])
        gaps = [
            (a[1], b[0])
            for a, b in itertools.pairwise(pieces)
            if b[0] - a[1] >= h * 0.42
        ]
        if h < 15 or len(gaps) != 1:
            return None
        l, r = gaps[0]
        cells = [
            row.crop((0, 0, l, h)).getbbox(),
            row.crop((r, 0, row.width, h)).getbbox(),
        ]
        if not all(cells):
            return None
        for j, (a, b, c, d) in enumerate(cells):
            offset = 0 if j == 0 else r
            part = gray.crop((offset + a, y0 + b, offset + c, y0 + d))
            aspect = part.width / part.height
            if not (2.7 <= aspect <= 6.7 if not j else 0.65 <= aspect <= 2.75):
                return None
            targets = (
                [(names[0], 52), (names[1], 44)]
                if not j
                else [(digits[0], 40), (digits[1], 53)]
            )
            for canvas, height in targets:
                im = part.resize(
                    (round(aspect * height), height), Image.Resampling.LANCZOS
                )
                canvas.paste(
                    im, ((canvas.width - im.width) // 2, 80 * i + (80 - height) // 2)
                )
    for panel in names:
        keys = [_compact(k) for k in _ocr_rows(panel, "chi_sim", len(allowed))]
        if set(keys) == allowed:
            break
    else:
        return None
    # Two numeric readings must agree on the same physical row. A blank or
    # disagreement is final here, not permission to fill it from general OCR.
    passes = [_ocr_rows(im, "eng", len(allowed)) for im in digits]
    return {
        k: int(a)
        for k, a, b in zip(keys, *passes)
        if a == b and re.fullmatch(r"[0-9]{2,3}", a) and 30 <= int(a) <= 170
    }


def _plain_indices(im, allowed):
    """Require two lossless same-page reads to agree, with no competing value."""
    gray = im.convert("L")
    columns = _score_columns(gray, allowed)
    if columns is not None:
        return columns
    readings = []
    for scale, layout in ((1, 4), (0.67, 6), (0.5, 4), (0.78, 6), (0.57, 6)):
        # Retry if single-column segmentation separated labels from scores.
        if len(readings) == 3 and sum(map(bool, readings)) >= 2:
            break
        view = gray.resize(
            (max(1, round(gray.width * scale)), max(1, round(gray.height * scale))),
            Image.Resampling.LANCZOS,
        )
        buf = io.BytesIO()
        view.save(buf, "PNG")
        observed = _tesseract(buf.getvalue(), "chi_sim+eng", layout=layout)
        if _UNSUPPORTED.search(_compact(observed)):
            return {}
        readings.append(select(observed)["indices"])
    confirmed = {}
    for key in dict.fromkeys(W4 + W5):
        if key not in allowed:
            continue
        values = [ix[key] for ix in readings if key in ix]
        if len(values) >= 2 and len(set(values)) == 1:
            confirmed[key] = values[0]
    return confirmed


def _grid(im):
    """Find six equally spaced rules and the column edges on a WISC-IV conversion grid."""
    w, h = im.size
    if not (280 <= w and 0.65 <= h / w <= 2.5):
        return
    reduced = im.resize((500, round(500 * h / w))).convert("L")
    threshold = ImageChops.subtract(
        reduced, reduced.filter(ImageFilter.BoxBlur(10)), offset=128
    ).point(lambda k: 0 if k < 110 else 255)
    top = int(reduced.height * 0.43)
    best = 0
    table = None
    for x0, x1, mind, maxd in [(20, 225, 8, 17), (55, 405, 16, 34)]:
        c = threshold.crop((x0, top, x1, int(reduced.height * 0.96)))
        for deg in range(-8, 9):
            a = deg / 100
            r = c.transform(
                c.size,
                Image.Transform.AFFINE,
                (1, 0, 0, a, 1, -a * c.width * 0.5),
                fillcolor=255,
            )
            y = [
                255 - v for v in r.resize((1, r.height), Image.Resampling.BOX).tobytes()
            ]
            peaks = [
                k
                for k in range(1, len(y) - 1)
                if y[k] > 90 and y[k] >= y[k - 1] and y[k] > y[k + 1]
            ]
            if not 6 <= len(peaks) <= 100:
                continue
            for y0 in peaks:
                if y0 < maxd * 2:
                    continue
                for yn in peaks:
                    gap = (yn - y0) / 5
                    if not mind <= gap <= maxd:
                        continue
                    points = [round(y0 + t * gap) for t in [-1.55, 0, 1, 2, 3, 4, 5]]
                    values = [max(y[pt - 2 : pt + 3]) for pt in points]
                    strength = sum(values)
                    if min(values[1:]) < 60 or strength < max(800, best):
                        continue
                    band = threshold.crop((0, top + y0, 500, top + yn))
                    profile = [
                        255 - v
                        for v in band.resize((500, 1), Image.Resampling.BOX).tobytes()
                    ]
                    edges = [
                        i
                        for i, v in enumerate(profile)
                        if v > 85 and v == max(profile[max(0, i - 3) : i + 4])
                    ]
                    if not 4 <= len(edges) <= 55:
                        continue
                    alignment = 0
                    for l in edges:
                        if l > 90:
                            break
                        for rr in reversed(edges):
                            span = rr - l
                            if not 14.3 < span / gap < 20.5:
                                continue
                            vertical = [
                                max(
                                    profile[
                                        int(l + q * span) - 4 : int(l + q * span) + 5
                                    ]
                                )
                                for q in [0.20, 0.35, 0.68, 0.83]
                            ]
                            score = sum(vertical) + profile[l] + profile[rr]
                            if sum(v > 80 for v in vertical) >= 3 and score > alignment:
                                alignment = score
                                best = strength
                                table = (l, span, top + y0, gap, a, (x0 + x1) / 2)
    if table:
        l, span, y, gap, a, mid = table
        f = w / 500
        width = round(span / gap * 65)
        data = (
            span * f / width,
            0,
            f * l,
            a * span * f / width,
            gap * f / 65,
            f * (y + a * (l - mid)),
        )
        return im.convert("L").transform(
            (width, 325),
            Image.Transform.AFFINE,
            data,
            resample=Image.Resampling.BICUBIC,
            fillcolor=255,
        )


def _perspective_grid(im):
    """Recover a tilted WISC-IV conversion table from the printed rules."""
    w, h = im.size
    if w < 280 or not 0.65 <= h / w <= 2.5:
        return
    small = im.resize((650, round(650 * h / w)), Image.Resampling.BILINEAR).convert("L")
    ink = ImageChops.subtract(
        small.filter(ImageFilter.BoxBlur(9)), small, offset=128
    ).point(lambda k: 255 if k >= 146 else 0)
    top = round(ink.height * 0.4)
    best = 0
    # Bound the expensive perspective search even on dense or noisy grids.
    candidates = 0
    geometry = None
    for left, right, low, high in ((30, 290, 10, 21), (60, 560, 23, 39)):
        middle = (left + right) / 2
        strip = ink.crop((left, top, right, ink.height))
        for step in range(-10, 11):
            slope = step / 100
            straight = strip.transform(
                strip.size,
                Image.Transform.AFFINE,
                (1, 0, 0, slope, 1, -slope * strip.width / 2),
            )
            ys = straight.resize((1, strip.height), Image.Resampling.BOX).tobytes()
            peaks = [
                i
                for i in range(18, len(ys) - 2)
                if ys[i] > 82 and ys[i] >= ys[i - 1] and ys[i] > ys[i + 1]
            ]
            if not 6 <= len(peaks) <= 90:
                continue
            for i, y in enumerate(peaks):
                for end in peaks[i + 1 :]:
                    gap = (end - y) / 5
                    if gap < low:
                        continue
                    if gap > high:
                        break
                    # The header is one and a half rows high, followed by
                    # exactly four indices and a fifth (FSIQ) line.
                    points = [round(y + k * gap) for k in (-1.52, 0, 1, 2, 3, 4, 5)]
                    if points[0] < 2:
                        continue
                    band = [max(ys[k - 2 : k + 3]) for k in points]
                    if min(band) < 82 or sum(band) < 840 or sum(band) + 3825 <= best:
                        continue
                    candidates += 1
                    if candidates > 180:
                        return
                    area = ink.transform(
                        (650 if low > 20 else 435, end - y),
                        Image.Transform.AFFINE,
                        (1, 0, 0, slope, 1, top + y - slope * middle),
                    )
                    # A phone camera often tilts the vertical and horizontal
                    # rules independently. Align both before cutting cells.
                    columns = []
                    for slant in range(-14, 15, 2):
                        a = slant / 100
                        view = area.transform(
                            area.size,
                            Image.Transform.AFFINE,
                            (1, a, -a * area.height / 2, 0, 1, 0),
                        )
                        columns.append(
                            view.resize((area.width, 1), Image.Resampling.BOX).tobytes()
                        )
                    vertical = list(map(max, zip(*columns)))
                    edges = [
                        j
                        for j in range(1, len(vertical) - 1)
                        if vertical[j] >= 104
                        and vertical[j] == max(vertical[max(0, j - 3) : j + 4])
                    ]
                    if not 5 <= len(edges) <= 48:
                        continue
                    # Use the right border and four internal rules. The far
                    # left edge of the label column can be outside a photograph.
                    for second in edges:
                        if second > 245:
                            break
                        for last in reversed(edges):
                            span = (last - second) / 0.8
                            if not 14.9 < span / gap < 20:
                                continue
                            start = last - span
                            if not -35 <= start <= 145:
                                continue
                            pos = [
                                round(start + k * span)
                                for k in (0, 0.2, 0.35, 0.68, 0.83, 1)
                            ]
                            strength = [
                                max(vertical[j - 4 : j + 5]) if j >= 4 else 0
                                for j in pos
                            ]
                            if min(strength[1:]) < 124:
                                continue
                            score = (
                                sum(band)
                                + 2.5 * sum(strength)
                                - 150 * abs(17.15 - span / gap)
                            )
                            if score <= best:
                                continue
                            shifts = [
                                max(
                                    range(15),
                                    key=lambda v: max(columns[v][j - 4 : j + 5]),
                                )
                                for j in pos[1:]
                            ]
                            lean = (2 * sorted(shifts)[2] - 14) / 100
                            best = score
                            geometry = start, span, y + top, gap, slope, middle, lean
    if geometry:
        left, span, y, gap, slope, middle, lean = geometry
        scale = w / 650
        transform = (
            span * scale / 1110,
            lean * gap * scale / 65,
            (left - lean * gap * 2.5) * scale,
            slope * span * scale / 1110,
            gap * scale / 65,
            (y + slope * (left - middle)) * scale,
        )
        return im.convert("L").transform(
            (1110, 325),
            Image.Transform.AFFINE,
            transform,
            Image.Resampling.BICUBIC,
            fillcolor=255,
        )


def _cell_panels(table, height):
    labels = Image.new("L", (460, 400), 255)
    digits = Image.new("L", (260, 1200), 255)
    for row in range(5):
        for col, (a, b) in enumerate(
            [
                (0.018, 0.184),
                (0.358, 0.569),
                (0.578, 0.665),
                (0.696, 0.813),
                (0.842, 0.988),
            ]
        ):
            cell = table.crop(
                (
                    int(a * table.width),
                    row * 65 + 9,
                    int(b * table.width),
                    row * 65 + 57,
                )
            )
            cell = ImageOps.autocontrast(cell, cutoff=(2, 6))
            box = cell.point(lambda value: 255 if value < 138 else 0).getbbox()
            if not box:
                continue
            cell = cell.crop(box)
            ratio = cell.width / cell.height
            h = min(height, round((178, 244, 180, 180, 240)[col] / ratio))
            if h < 12:
                continue
            glyph = cell.resize((round(h * ratio), h), Image.Resampling.LANCZOS)
            y = 80 * row + (80 - h) // 2
            if col < 2:
                labels.paste(glyph, (8 + col * 196, y))
            else:
                digits.paste(glyph, ((260 - glyph.width) // 2, y + 400 * (col - 2)))
    return labels, digits


def _recover_grid(im):
    table = _perspective_grid(im)
    if table is None:
        return {}
    names, digits = _cell_panels(table, 38)
    large_names, large_digits = _cell_panels(table, 46)
    labels = [_ocr_rows(x, "chi_sim", 5) for x in (names, large_names)]
    valid = []
    for i, k in enumerate(W4):
        candidates = [line[i] for line in labels]
        if any(k in x for x in candidates) and not any(
            other in x for x in candidates for other in W4 if other != k
        ):
            valid.append(i)
    if len(valid) < 2 or not any("指数" in x for lines in labels for x in lines):
        return {}
    runs = [
        _ocr_rows(digits, "eng", 15),
        _ocr_rows(large_digits, "eng", 15),
        _ocr_rows(digits.point(lambda k: 255 if k > 140 else 0), "eng", 15),
        _ocr_rows(digits, "chi_sim", 15),
    ]
    recovered = {}
    for i in valid:
        options = {
            int(x[i])
            for x in runs
            if re.fullmatch(r"[0-9]{2,3}", x[i]) and 30 <= int(x[i]) <= 170
        }
        if len(options) != 1:
            continue
        n = options.pop()
        if sum(x[i] == str(n) for x in runs) >= 2 and any(
            _checked(n, x[i + 5], x[i + 10]) for x in runs
        ):
            recovered[W4[i]] = n
    return recovered


def _ocr_rows(im, language, n):
    """Keep physical rows even if Tesseract omits an illegible cell."""
    out = io.BytesIO()
    im.save(out, "PNG")
    options = ["-c", "tessedit_char_whitelist=0123456789.-"] if n > 6 else []
    lines = _tesseract(
        out.getvalue(), language, *options, "-c", "tessedit_create_tsv=1"
    )
    rows = [""] * n
    for ln in lines.splitlines()[1:]:
        cols = ln.split("\t", 11)
        if len(cols) != 12 or cols[0] != "5":
            continue
        y = (int(cols[7]) + int(cols[9]) // 2) // 80
        if 0 <= y < n:
            rows[y] += cols[11].strip()
    return rows


def _grid_scores(im):
    m = _grid(im)
    if m is None:
        return {}
    labels = Image.new("L", (530, 400), 255)
    digits = Image.new("L", (230, 1200), 255)
    for row in range(5):
        for j, (a, b) in enumerate(
            [
                (0.015, 0.185),
                (0.365, 0.555),
                (0.575, 0.662),
                (0.697, 0.812),
                (0.84, 0.99),
            ]
        ):
            cell = m.crop(
                (int(a * m.width), row * 65 + 11, int(b * m.width), row * 65 + 58)
            )
            cell = ImageOps.autocontrast(cell, cutoff=(3, 6))
            if j < 2:
                labels.paste(cell, (10 + j * 245, 80 * row + 15))
            else:
                digits.paste(
                    cell, ((230 - cell.width) // 2, 80 * (row + 5 * (j - 2)) + 15)
                )
    rows = _ocr_rows(labels, "chi_sim", 5)
    if sum(k in s for s, k in zip(rows, W4)) < 2 or not any("指数" in s for s in rows):
        return {}
    # Each score needs a separate cross-check. Never reconstruct one from a percentile or range.
    passes = [
        _ocr_rows(digits, "eng", 15),
        _ocr_rows(digits.point(lambda k: 255 if k > 140 else 0), "eng", 15),
        _ocr_rows(digits, "chi_sim", 15),
    ]
    result = {}
    for i, k in enumerate(W4):
        if k not in rows[i] or any(other in rows[i] for other in W4 if other != k):
            continue
        options = {
            int(x[i])
            for x in passes
            if re.fullmatch(r"\d{2,3}", x[i]) and 30 <= int(x[i]) <= 170
        }
        valid = {
            n for n in options if any(_checked(n, x[i + 5], x[i + 10]) for x in passes)
        }
        if len(valid) == 1:
            result[k] = valid.pop()
    return result


def _checked(n, pct, interval):
    m = re.fullmatch(r"(\d{2,3})-(\d{2,3})", interval)
    if m and int(m[1]) < n < int(m[2]) and 6 <= int(m[2]) - int(m[1]) <= 24:
        return True
    expected = 50 * (1 + math.erf((n - 100) / (15 * math.sqrt(2))))
    return bool(
        re.fullmatch(r"\d{1,2}(?:\.\d)?", pct) and abs(float(pct) - expected) < 0.52
    )


def _tesseract(data, language, *args, layout=6):
    try:
        return subprocess.run(
            [
                "tesseract",
                "stdin",
                "stdout",
                "-l",
                language,
                "--psm",
                str(layout),
                *args,
            ],
            input=data,
            capture_output=True,
            timeout=10,
            check=True,
        ).stdout.decode()[:30000]
    except (subprocess.SubprocessError, OSError, UnicodeError):
        return ""


# Different versions have different primary indices. Do not mix them within a file.
_UNSUPPORTED = re.compile(
    r"WPPSI|WAIS|成人韦氏|幼儿韦氏|学前韦氏|韦氏(?:成人|幼儿|学前)|"
    r"WISC-?(?:I{1,3}(?![A-Z])|VI|IX|X|[01236-9])|韦氏[^。\n]{0,12}第[一二三六七八九1236789]版"
)
_CHILD = re.compile(r"韦氏|韦茨|WISC")
_UNCERTAIN = re.compile(
    r"疑似|可能|待查|待排|不能排除|不排除|尚未|未排除|无法排除|建议|倾向|风险|家长|病史|"
    r"家族|筛查|问卷|不除外|待定|初步|未确诊|待确诊|需排除|拟诊|待明确|待评估|[?？]"
)
_ADHD = r"(?:ADHD|注意缺陷[/-]?多动障碍(?:\(ADHD\))?|注意力缺陷多动障碍|多动症)"
_EXCLUDE = re.compile(
    r"(?:诊断|评估结论|报告结论|结论|临床诊断|诊断意见|最终诊断|明确诊断)?[：:]?"
    rf"(?:(?:明确)?(?:已排除|排除|不符合|非|无){_ADHD}(?:诊断)?|{_ADHD}[：:]?(?:已排除|明确排除))"
)
_ASD = re.compile(
    r"(?:ASD|谱系障碍|孤独症谱系障碍|自闭症谱系障碍|儿童孤独症|孤独症|自闭症)(?:\(ASD\))?"
)
_DIAGNOSES = {
    "谱系/ASD": FLAGS[1], "ASD/谱系": FLAGS[1], "谱系": FLAGS[1],
    "冲动多动": IMPULSE_DX, "多动冲动": IMPULSE_DX,
    "发育迟缓": DELAY_DX, "全面发育迟缓": DELAY_DX, "全面性发育迟缓": DELAY_DX,
    "边缘智力": BORDERLINE_DX, "边缘性智力": BORDERLINE_DX, "边缘智力功能": BORDERLINE_DX,
    "对立违抗": ODD_DX, "对立违抗障碍": ODD_DX, "对立违抗障碍(ODD)": ODD_DX, "ODD": ODD_DX,
    "2E": TWICE_DX, "双重特殊(2E)": TWICE_DX,
}
_ENGLISH = dict(
    zip(
        [
            "VERBALCOMPREHENSION",
            "VISUALSPATIAL",
            "FLUIDREASONING",
            "WORKINGMEMORY",
            "PROCESSINGSPEED",
        ],
        W5,
    )
)
_ENGLISH["PERCEPTUALREASONING"] = W4[1]


def _flags(lines, *, include_attention=False):
    lines = [line for line in lines if line]
    flags = set()
    # In symptom tables a negative cell may apply only to hyperactivity.
    # Keep separately headed clinical conclusions, not isolated cell labels.
    context = "".join(lines)
    subscale = "注意力不集中" in context and re.search(
        r"多动[、,，和与/ ]*冲动", context
    )
    for i, line in enumerate(lines):
        # Avoid joining unrelated findings, but recognize explicit continuations of a header.
        prior = lines[i - 1] if i else ""
        following = lines[i + 1] if i + 1 < len(lines) else ""
        if re.fullmatch(r"(?:最终诊断|临床诊断|诊断|确诊|诊断意见|明确诊断):", prior):
            line = prior + line
            prior = lines[i - 2] if i >= 2 else ""
        if re.search(
            r"(?:疑似|可能|家长(?:自述|报告|反映|反应|反馈|主诉|描述|提供|转述)?|初步诊断|家族史|病史|无法|不能|不|未|待|建议|无需|尚未|拟|初步|需|待查|尚不能|否认|应|有待|拟行)[:，,]?$",
            prior,
        ) or re.match(
            r"(?:可能|待查|待排|待确认|待评估|倾向|风险|筛查|[?？]|未确诊|不确定|不能确定|尚未确诊|疑似)",
            following,
        ):
            continue
        for fragment in re.split("[。;；]", line):
            if _UNCERTAIN.search(fragment):
                # A separately qualified diagnosis does not retract a preceding
                # explicit one. Keep joint or unspecified uncertainty unresolved.
                fragment = re.split(
                    r",未确诊(?=书写(?:表达)?障碍|孤独症|自闭症|ASD)", fragment
                )[0]
                if _UNCERTAIN.search(fragment):
                    continue
            if _EXCLUDE.fullmatch(fragment):
                if subscale and not re.match(
                    r"^(?:诊断|评估结论|报告结论|结论|临床诊断|诊断意见|最终诊断|明确诊断)",
                    fragment,
                ):
                    continue
                flags.add(FLAGS[0])
                continue
            m = re.fullmatch(
                r"(?:确诊为?|诊断为?|临床诊断|最终诊断|明确诊断|诊断意见):?(.+)",
                fragment,
            )
            if not m:
                continue
            # A trailing exclusion can be separate from another diagnosis.
            # Preserve a leading negation across the entire list.
            terms = re.split(r"[,、＋+]", m[1])
            if len(terms) > 1 and _EXCLUDE.fullmatch(terms[-1]):
                if not any(re.fullmatch(_ADHD, term) for term in terms[:-1]):
                    flags.add(FLAGS[0])
                terms.pop()
            if re.search(
                r"否认|排除|未见|不符合|未发现|并非|没有|不能|无|待核|仅供|非|不支持|予以否定|不是",
                ",".join(terms),
            ):
                continue
            for term in terms:
                term = re.sub(r"^(?:确诊为?|明确诊断|诊断为?):?", "", term)
                if _ASD.fullmatch(term):
                    flags.add(FLAGS[1])
                elif include_attention and re.fullmatch(_ADHD, term):
                    flags.add(ADHD_DX)
                elif include_attention and term in _DIAGNOSES:
                    flags.add(_DIAGNOSES[term])
                elif include_attention and term in (
                    "注意力问题", "注意力不集中", "注意力障碍", "注意力缺陷", "注意缺陷"
                ):
                    flags.add(ATTENTION_PROBLEM)
                elif term in ("书写障碍", "书写表达障碍"):
                    flags.add(FLAGS[2])
    return sorted(flags)


def _check_diagnostic_lines(im, text):
    # Only an isolated diagnostic statement with a damaged term may be
    # retried. Never repair a character by approximate spelling or drop a
    # qualifier. Require two identical lines read from the original pixels.
    raw_lines = text.splitlines()
    positions = [i for i, line in enumerate(raw_lines) if line.strip()]
    lines = [_compact(raw_lines[i]) for i in positions]
    if _UNCERTAIN.search("".join(lines)) or re.search(
        r"否认|不|非|无|未|排除(?!ADHD)|待|阴性|父母|病史", "".join(lines)
    ):
        return text
    pending = [
        i
        for i, line in enumerate(lines)
        if re.fullmatch(r"(?:确诊|诊断|临床诊断|最终诊断):[一-鿿]{2,8}障碍", line)
        and not _flags([line])
    ]
    if not pending:
        return text
    scans = []
    for scale in (1, 0.8):
        source = io.BytesIO()
        view = im.resize(
            (max(1, round(im.width * scale)), max(1, round(im.height * scale))),
            Image.Resampling.LANCZOS,
        )
        view.save(source, "PNG")
        read = _tesseract(source.getvalue(), "chi_sim+eng")
        other = [_compact(x) for x in read.splitlines() if x.strip()]
        if len(other) != len(lines) or _UNCERTAIN.search("".join(other)):
            return text
        scans.append(other)
    for i in pending:
        line = scans[0][i]
        if (
            line == scans[1][i]
            and len(line) == len(lines[i])
            and line.partition(":")[0] == lines[i].partition(":")[0]
            and _flags([line])
            and all(_flags([line])[0] in _flags(scan) for scan in scans)
        ):
            raw_lines[positions[i]] = line
    return "\n".join(raw_lines)


def _version(heading):
    if _UNSUPPORTED.search(heading) or not _CHILD.search(heading):
        return set()
    four = bool(re.search(r"WISC-?(?:IV|4)|韦氏[^。\n]{0,12}第[四4]版", heading))
    five = bool(re.search(r"WISC-?(?:V(?!I)|5)|韦氏[^。\n]{0,12}第[五5]版", heading))
    if four and five:
        return set()
    if four:
        return set(W4)
    if five:
        return set(W5)
    if re.search(r"WISC-[A-Z0-9]", heading):
        return set()
    return set(W4 + W5)


def _compact(text):
    # Embedded CJK fonts may encode 韦 as the radical ⻙ (not folded by NFKC).
    normalized = unicodedata.normalize("NFKC", text).replace("⻙", "韦")
    normalized = re.sub("[‐‑‒–—−]", "-", normalized)
    # Retain the boundary in e.g. "WISC-V is" or a title above "VCI".
    normalized = re.sub(
        r"(WISC-?(?:[IVX]+|[0-9]+))(?=\s+[A-Z])",
        r"\1.",
        normalized,
        flags=re.IGNORECASE,
    )
    return re.sub(r"[\s　]+", "", normalized).upper()


def _headed_cells(gray, rows, cols, allowed):
    """Read wrapped column headers within the printed cell boundaries."""

    def panel(cells):
        strip = Image.new("L", (320, 80 * len(cells)), 255)
        for i, (r, c) in enumerate(cells):
            cell = gray.crop(
                (cols[c][1] + 3, rows[r][1] + 3, cols[c + 1][0] - 2, rows[r + 1][0] - 2)
            )
            cell.thumbnail((315, 78))
            strip.paste(
                cell, ((320 - cell.width) // 2, 80 * i + (80 - cell.height) // 2)
            )
        return strip

    headings = _ocr_rows(panel([(0, c) for c in range(5)]), "chi_sim", 5)
    score = [
        j for j, v in enumerate(headings) if v in ("主指数合成分", "主指数合成分数")
    ]
    if not score:
        return {}
    pct = [j for j, v in enumerate(headings) if v.endswith(("百分等级", "百分位"))]
    interval = [j for j, v in enumerate(headings) if v.endswith("置信区间")]
    if headings[0] not in ("指数名称", "指数", "项目") or any(
        len(x) != 1 for x in (score, pct, interval)
    ):
        return {}
    body = range(1, len(rows) - 1)
    n = len(body)
    names = _ocr_rows(panel([(r, 0) for r in body]), "chi_sim", n)
    names = [v.removesuffix("指数") for v in names]
    numbers = panel([(r, c) for c in (score[0], pct[0], interval[0]) for r in body])
    clear = _ocr_rows(numbers, "eng", 3 * n)
    binary = _ocr_rows(numbers.point(lambda v: 255 if v > 140 else 0), "eng", 3 * n)
    result = {}
    for i, k in enumerate(names):
        if k not in allowed or names.count(k) != 1 or clear[i] != binary[i]:
            continue
        if not re.fullmatch("[0-9]{2,3}", clear[i]):
            continue
        v = int(clear[i])
        if (
            30 <= v <= 170
            and _checked(v, clear[i + n], "")
            and _checked(v, "", clear[i + 2 * n])
        ):
            result[k] = v
    return result


def _printed_table(im, text, allowed):
    """Remove ruling only from a regular five-column composite table."""
    ink = im.convert("L").point(lambda v: 255 if v < 145 else 0)
    rows = _bands(
        [v >= 162 for v in ink.resize((1, im.height), Image.Resampling.BOX).tobytes()]
    )
    if len(rows) not in (len(allowed) + 2, len(allowed) + 3, len(allowed) + 4):
        return
    top, bottom = rows[0][0], rows[-1][1]
    cols = _bands(
        [
            v >= 195
            for v in ink.crop((0, top, im.width, bottom))
            .resize((im.width, 1), Image.Resampling.BOX)
            .tobytes()
        ]
    )
    if len(cols) != 6:
        return
    gaps = [b[0] - a[1] for a, b in itertools.pairwise(rows)]
    if min(gaps) < 15 or min(b[0] - a[1] for a, b in itertools.pairwise(cols)) < 15:
        return
    gray = im.convert("L")
    # A separator above the table can bound a short blank band. Skip it
    # only if the entire first cell is visibly blank.
    if gaps[0] < 0.65 * min(gaps[1:]) and len(rows) in (
        len(allowed) + 3,
        len(allowed) + 4,
    ):
        blank = ink.crop(
            (cols[0][1] + 3, rows[0][1] + 3, cols[1][0] - 2, rows[1][0] - 2)
        )
        if not blank.getbbox() and max(gaps[1:]) <= min(gaps[1:]) * 1.8:
            return text, _headed_cells(gray, rows[1:], cols, allowed)
    if max(gaps) > min(gaps) * 1.8 or len(rows) > len(allowed) + 3:
        return
    if re.search("主指数合成分|合成分转换表", _compact(text)):
        return text, _headed_cells(gray, rows, cols, allowed)
    for a, b in rows:
        gray.paste(255, (0, a - 3, im.width, b + 4))
    for a, b in cols:
        gray.paste(255, (a - 3, top - 3, b + 4, bottom + 4))
    # Preserve the title and read the printed grid only. Require two
    # independent cross-checks on the explicit composite column.
    found = {}
    conflict = set()
    for scale in (1, 0.86, 0.69):
        view = gray.resize(
            (int(gray.width * scale), int(gray.height * scale)),
            Image.Resampling.LANCZOS,
        )
        b = io.BytesIO()
        view.save(b, "PNG")
        content = _tesseract(b.getvalue(), "chi_sim+eng")
        if _version(_compact(content)) != allowed:
            continue
        for k, v in select(content, checked_table=True)["indices"].items():
            if found.setdefault(k, v) != v:
                conflict.add(k)
        if set(found) == allowed:
            break
    return text, {k: v for k, v in found.items() if k not in conflict}


def _with_grid(im, text):
    heading = _compact(text)
    allowed = _version(heading)
    if _UNSUPPORTED.search(heading) or (_CHILD.search(heading) and not allowed):
        return text
    if allowed in (set(W4), set(W5)) and ("合成分" in heading or allowed == set(W5)):
        printed = _printed_table(im, text, allowed)
        if printed is not None:
            return printed
        if (
            "百分等级" in heading
            and "置信区间" in heading
            and all(k in heading for k in allowed)
        ):
            # A borderless score table must provide its own header, score,
            # percentile and interval on this page.
            primary = select(text, checked_table=True)["indices"]
            if primary and len(primary) < len(allowed):
                source = io.BytesIO()
                im.convert("L").resize(
                    (max(1, int(im.width * 0.86)), max(1, int(im.height * 0.86))),
                    Image.Resampling.LANCZOS,
                ).save(source, "PNG")
                content = _tesseract(source.getvalue(), "chi_sim+eng")
                if _version(_compact(content)) == allowed:
                    for k, v in select(content, checked_table=True)["indices"].items():
                        if primary.setdefault(k, v) != v:
                            del primary[k]
                    return text, primary
    if allowed == set(W5):
        return text
    # A second pass can restore a missing scale title only.
    if not re.search(r"韦氏|韦茨|WISC|儿童|PEARSON", heading) and "量表分数" in heading:
        source = io.BytesIO()
        im.convert("L").save(source, "PNG")
        title = _compact(_tesseract(source.getvalue(), "chi_sim"))
        if _UNSUPPORTED.search(title) or _version(title) != set(W4):
            return text
        heading = title
    # OCR sometimes misses the publisher's heading. Require a child-scale heading or
    # the publisher plus a composite conversion heading and exact labels in the grid.
    if not (
        _CHILD.search(heading)
        or re.search(r"儿童|PEARSON", heading)
        and re.search(r"量表分数|合成分数|指数|加工速", heading)
    ):
        return text
    scores = _grid_scores(im)
    if len(scores) < 4:
        extra = _recover_grid(im)
        for key, value in extra.items():
            if scores.setdefault(key, value) != value:
                del scores[key]
    if not scores:
        return text
    return text, scores


def _pdf_index_rows(textpage):
    """Read horizontally aligned fill-ins even if the PDF stores values at the end."""
    search = textpage.search("指数")
    rows = []
    for _ in range(40):
        match = search.get_next()
        if not match:
            break
        i, n = match
        _, bottom, right, top = textpage.get_charbox(i + n - 1)
        h = top - bottom
        if not 3 < h < 45:
            continue
        line = unicodedata.normalize(
            "NFKC",
            textpage.get_text_bounded(
                right - 7 * h, bottom - 1, right + 16 * h, top + 1
            ),
        ).strip()
        m = re.fullmatch(
            r"("
            + "|".join(W4)
            + r")指数:\s*(\d{2,3})\s+(\d{1,2}(?:\.\d)?)\s+(\d{2,3}-\d{2,3})",
            line,
        )
        if m and _checked(int(m[2]), m[3], "") and _checked(int(m[2]), "", m[4]):
            rows.append(f"{m[1]}:{m[2]}")
    return rows


def select(text, *, checked_table=False):
    idx = {}
    seen = set()
    alias = dict(zip(["VCI", "PRI", "WMI", "PSI", "VSI", "FRI"], W4 + W5[1:3]))
    alias.update({"语言理解": "言语理解", "处理速度": "加工速度"})
    names = "|".join(list(dict.fromkeys(W4 + W5)) + list(alias))
    label = rf"({names})(?:指数)?(?:\(([A-Z]{{3}})\))?"
    lines = [_compact(line) for line in text.splitlines()]
    allowed = _version(_compact(text))

    def record(name, abbr, value):
        key = alias.get(name, name)
        if (
            key not in allowed
            or (abbr and alias.get(abbr) != key)
            or not 30 <= int(value) <= 170
        ):
            return
        if key in idx and idx[key] != int(value):
            seen.add(key)
        idx[key] = int(value)

    # Require a named composite column. Scale sums, percentiles, confidence bands,
    # subtests and FSIQ are deliberately excluded.
    column = None
    column_count = 0
    english = False
    scale_rows = 0
    extra = []
    # Before the first table header a standalone score is admissible.
    # Inside tables only a named composite column can supply a score.
    end_of_plain_rows = 0 if checked_table else len(lines)
    for row, (raw, line) in enumerate(zip(text.splitlines(), lines)):
        cells = (
            [_compact(x) for x in re.split("[|｜]", raw.strip().strip("|｜"))]
            if "|" in raw or "｜" in raw
            else [_compact(x) for x in raw.split()]
        )
        if not cells:
            continue
        if re.search(
            r"原始分|量表分|百分等级|百分位|置信区间|总分|PERCENTILE|CONFIDENCEINTERVAL|RAWSCORE|SCALEDSCORE",
            line,
        ):
            end_of_plain_rows = min(end_of_plain_rows, row)
        if re.search("量表分.{0,3}合成分数.{0,3}百分等级", line):
            scale_rows = min(5, len(allowed))
        elif scale_rows:
            scale_rows -= 1
            # Some reports omit the "index" heading above the row labels.
            m = re.fullmatch(
                label
                + r"[^0-9]{0,2}\s*(\d{1,2})\s+(\d{2,3})\s+(\d{1,2}(?:\.\d)?)\s+(\d{2,3}-\d{2,3})[^0-9]{0,2}",
                unicodedata.normalize("NFKC", raw).strip(),
            )
            if m and _checked(int(m[4]), m[5], "") and _checked(int(m[4]), "", m[6]):
                record(m[1], m[2], m[4])
        if checked_table:
            continue
        if line.startswith("COMPOSITESCORE") and "PERCENTILE" in line:
            english = True
            continue
        if english:
            match = re.fullmatch(
                r"("
                + "|".join(_ENGLISH)
                + r")\s+(\d{2,3})\s+(\d{1,2}(?:\.\d)?)(?:\s+[A-Z -]+)?",
                re.sub(r"(?<=[A-Z])\s+(?=[A-Z])", "", raw.strip().upper()),
            )
            if match:
                name, x, pct = match.groups()
                if _checked(int(x), pct, ""):
                    record(_ENGLISH[name], None, x)
                continue
            english = False
        if cells[0] in ("指数", "项目", "量表", "指数名称", "分量表", "合成分数名称"):
            target = [
                i
                for i, c in enumerate(cells)
                if c
                in (
                    "指数分",
                    "指数分数",
                    "主指数合成分",
                    "主指数合成分数",
                    "合成分",
                    "合成分数",
                    "标准分",
                    "综合分数",
                )
            ]
            column = target[0] if len(target) == 1 else None
            column_count = len(cells)
            end_of_plain_rows = min(end_of_plain_rows, row)
        elif (
            column
            and len(cells) == column_count
            and (m := re.fullmatch(label, cells[0]))
        ):
            if re.fullmatch(r"[0-9]{2,3}", cells[column]) and all(
                re.fullmatch(r"[0-9]{1,3}", c) for c in cells[1:column]
            ):
                record(m[1], m[2], cells[column])
        else:
            column = None

    # An isolated label and value is permitted, but not a flattened table or
    # an unnamed column of numbers on the next line.
    lines_for_scores = lines[:end_of_plain_rows]
    for i, (a, b) in enumerate(itertools.pairwise(lines_for_scores)):
        if not re.fullmatch(label, a) or not re.fullmatch(r"[0-9]{2,3}", b):
            continue
        if i + 2 < len(lines) and re.match(r"^[\d%]", lines[i + 2]):
            continue
        if any(
            re.search(r"量表分|原始分|百分等级|置信区间|标准分", s)
            for s in lines[max(i - 4, 0) : i]
        ):
            continue
        extra.append(a + ":" + b)
    for line in lines_for_scores + extra:
        if line.count("|") > 1 and re.search(r"[|]\d+[|]\d", line):
            continue
        for name, abbr, value in re.findall(
            r"(?:^|[,;|、])" + label + r"[:=|]?(\d{2,3})(?=分?(?:$|[,;|、。]))", line
        ):
            record(name, abbr, value)
    if W4[1] in idx and set(W5[1:3]) & idx.keys():
        idx.clear()
    return {
        "indices": {k: v for k, v in idx.items() if k not in seen},
        "flags": _flags(lines),
    }


def preview_findings(text):
    """Recognize explicit conclusions independently of questionnaire scores."""
    lines = [_compact(line) for line in text.splitlines()]
    # Some hospital forms put an enumerated diagnosis below the heading.
    clean = []
    numbered = False
    for line in lines:
        if not line:
            continue
        line = re.sub(
            r"^(临床诊断|门诊诊断|诊断结论|出院诊断|最终诊断|诊断信息|疾病诊断):",
            "诊断:", line,
        )
        if line.startswith("诊断:") or (clean and clean[-1] == "诊断:"):
            numbered = bool(re.match(r"^(诊断:)?1[.、]", line))
            line = re.sub(r"^(诊断:)?1[.、]", r"\g<1>", line)
        elif numbered and re.match(r"^[2-9][.、]", line):
            # Keep attribution such as 家族史 above the whole numbered block.
            line = clean.pop() + ";诊断:" + line[2:]
        else:
            numbered = False
        if numbered:
            # Only expand numbered findings under a diagnosis heading.
            line = re.sub(r";[2-9][.、]", ";诊断:", line)
        clean.append(
            line.replace("注意缺陷与多动障碍", "注意缺陷多动障碍").replace(
                "注意缺陷和多动障碍", "注意缺陷多动障碍"
            )
        )
    return _flags(clean, include_attention=True)


def current_report(text, item):
    """Keep report observations separate from diagnoses and from form answers."""
    findings = set(preview_findings(text))
    item["flags"] = sorted(set(item["flags"]) | (findings & REPORT_FLAGS))
    observations = findings & {ATTENTION_PROBLEM}
    lines = "\n".join(_compact(line) for line in text.splitlines())
    clauses = [x for x in re.split(r"[。;!\n]", lines) if x]
    for i, clause in enumerate(clauses):
        # OCR may break a negation or qualification onto the adjoining line.
        if i and re.search(
            r"(?:未见|未发现|不支持|没有|否认|并非|疑似|可能|建议|待查|假如|是否|家族史|既往史):?$",
            clauses[i - 1],
        ):
            continue
        if i + 1 < len(clauses) and re.match(r"^(?:可能|疑似|待查|待确认|[?？])", clauses[i + 1]):
            continue
        if re.fullmatch(
            r"(?:辅助检查:|检测分析:|测评结果:|检查结论:)?综合注意力?(?:中度|重度)异常"
            r"|(?:老师|教师)(?:反映|反馈):?(?:上课时?)?(?:经常|明显|持续)注意力不集中",
            clause,
        ):
            observations.add(ATTENTION_PROBLEM)
        if re.fullmatch(
            r"(?:现病史:|老师反映:?)?(?:对|做|进行)?(?:自己)?(?:喜爱|喜欢|感兴趣)的?"
            r"(?:事|事情|活动|项目)(?:时|的时候)?(?:注意力)?(?:非常|很|特别|高度)(?:专注|集中)",
            clause,
        ):
            observations.add(INTEREST_FOCUS)
    if observations:
        item["observations"] = sorted(observations)
    return item


def preview_image(image):
    buf = io.BytesIO()
    image.thumbnail((1700, 1900))
    ImageOps.exif_transpose(image).convert("RGB").save(buf, "JPEG", quality=90)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def pdf_image(page, longest, max_scale=None):
    w, h = page.get_size()
    if not all(math.isfinite(value) and value > 0 for value in (w, h)):
        raise ValueError
    scale = longest / max(w, h)
    if max_scale:
        scale = min(max_scale, scale)
    if not math.isfinite(scale):
        raise ValueError
    return page.render(scale=scale).to_pil().copy()


def pdf_report_page(page):
    import pypdfium2 as pdf

    textpage = page.get_textpage()
    text = textpage.get_text_bounded()[:30000]
    heading = _compact(text)
    if len(heading) < 25:
        return sample(pdf_image(page, 1900, 2.5), False)

    # A searchable letterhead can sit over a complete raster report. Keep the
    # digital layer and read the visible page, without pooling across pages.
    has_image = any(page.get_objects(filter=[pdf.raw.FPDF_PAGEOBJ_IMAGE]))
    native = None
    if "合成分数" in heading and "知觉推理指数" in heading and W4[1] in _version(heading):
        rows = _pdf_index_rows(textpage)
        if rows:
            native = select("WISC-IV\n" + "\n".join(rows))["indices"]
        elif not has_image:
            return _with_grid(pdf_image(page, 1900, 2.5), text)
    if not has_image:
        return (text, native) if native is not None else text
    scanned = sample(pdf_image(page, 1900, 2.5), False)
    visible, scores = scanned if isinstance(scanned, tuple) else (scanned, None)
    if native is None:
        native = select(text)["indices"]
    if scores is None:
        scores = select(visible)["indices"]
    combined = text + "\n" + visible
    if native:
        return combined, {k: v for k, v in native.items() if scores.get(k, v) == v}
    if scores or isinstance(scanned, tuple):
        return combined, scores
    return combined


def preview_page(data, ext, number, media, part, item, nested):
    findings = current_report(part, {"flags": item["flags"]})
    if not (item["indices"] or findings["flags"] or findings.get("observations")):
        return None
    record = dict(page=number + 1, indices=item["indices"], **findings)
    if nested:
        record["member"] = count
    if ext == "pdf":
        import pypdfium2 as pdf

        with pdf.PdfDocument(data) as doc:
            page = doc[number]
            record["image"] = preview_image(pdf_image(page, 1800, 2.5))
    elif ext in IMAGES or number in media:
        with Image.open(io.BytesIO(media.get(number, data))) as im:
            record["image"] = preview_image(im)
    else:
        # Native Word paragraphs have no stable physical page number.
        record["page"] = None
        lines = part.splitlines()
        relevant = re.compile(
            r"理解|加工速度|视觉空间|流体推理|知觉推理|工作记忆|指数|诊断|确诊|注意缺陷|注意力|专注|多动|孤独症|自闭症|谱系|ADHD|ASD|VCI|VSI|FRI|PRI|WMI|PSI",
            re.I,
        )
        matches = [i for i, line in enumerate(lines) if relevant.search(line)]
        record["excerpt"] = "\n".join(
            line
            for i, line in enumerate(lines)
            if any(abs(i - j) <= 1 for j in matches[:40])
        )[:3000]
    return record


def docx_art_names(z, root):
    """Embedded pictures in body order. No external links, headers or unused media."""
    rels = fromstring(z.read("word/_rels/document.xml.rels"))
    links = {}
    for rel in rels:
        if rel.get("TargetMode") == "External" or not rel.get("Type", "").endswith(
            "/image"
        ):
            continue
        target = rel.get("Target", "")
        name = target[1:] if target.startswith("/") else "word/" + target
        if name.startswith("word/media/") and ".." not in name:
            links[rel.get("Id")] = name
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1] not in ("blip", "imagedata"):
            continue
        for key, value in node.attrib.items():
            if key.rsplit("}", 1)[-1] in ("embed", "id") and value in links:
                yield links[value]


def word97_art(data):
    """Decode inline Word 97 PICF + OfficeArt records, never arbitrary OLE bytes."""
    import olefile
    import struct

    with olefile.OleFileIO(io.BytesIO(data)) as ole:
        if not ole.exists("WordDocument") or not ole.exists("Data"):
            raise ValueError
        body = ole.openstream("WordDocument").read(12)
        if body[:2] != bytes.fromhex("eca5") or len(body) < 12 or body[11] & 1:
            raise ValueError
        stream = ole.openstream("Data").read()
    # Only an embedded, referenced bitmap with a valid enclosing PICF record.
    # Ignore OLE previews, external links, deleted records and unrelated streams.
    end = 0
    for hit in re.finditer(rb"\x44\x00\x64\x00", stream):
        base = hit.start() - 4
        if base < end or base + 76 > len(stream):
            continue
        size = struct.unpack_from("<I", stream, base)[0]
        shape = base + 68
        tag, length = struct.unpack_from("<HI", stream, shape + 2)
        store = shape + 8 + length
        stop = base + size
        if tag != 0xF004 or stop > len(stream) or store + 69 >= stop:
            continue
        record, slen = struct.unpack_from("<HI", stream, store + 2)
        if record != 0xF007 or store + 8 + slen != stop:
            continue
        blip_size, refs = struct.unpack_from("<II", stream, store + 28)
        blip = store + 44 + stream[store + 41]
        if not refs or blip_size + blip != stop or blip + 25 > stop:
            continue
        options, kind, n = struct.unpack_from("<HHI", stream, blip)
        formats = {
            0xF01D: ("JPEG", 0x46A),
            0xF01E: ("PNG", 0x6E0),
            0xF029: ("TIFF", 0x6E4),
        }
        if kind not in formats or n + 8 != blip_size:
            raise ValueError
        fmt, instance = formats[kind]
        if options >> 4 not in (instance, instance + 1) or options & 15:
            raise ValueError
        offset = blip + 25 + (16 if options >> 4 == instance + 1 else 0)
        with Image.open(io.BytesIO(stream[offset:stop]), formats=(fmt,)) as im:
            yield sample(im, True)
        end = stop


def scan(data, ext, art=False, nested=False, views=None, inventory=None, *, current=False):
    global count
    if not data or len(data) > 32 * M:
        raise ValueError
    if ext == "zip" and not nested:
        res = []
        with archive(data, False) as z:
            for f in z.infolist():
                if (
                    f.is_dir()
                    or f.filename.startswith("__MACOSX/")
                    or PurePosixPath(f.filename).name.startswith(".")
                ):
                    continue
                suffix = PurePosixPath(f.filename).suffix.lower()
                if not suffix:
                    # Ignore small, plain-text companion files only. Never silently
                    # accept an extensionless executable or a disguised upload.
                    if f.file_size > 65536 or "\x00" in z.read(f).decode("utf-8-sig"):
                        raise ValueError
                    continue
                entries = scan(
                    z.read(f),
                    suffix[1:],
                    art,
                    True,
                    views,
                    inventory,
                    current=current,
                )
                if art:
                    for entry in entries:
                        entry["location"] = f"文件 {count} · " + entry["location"]
                res.extend(entries)
        if not res:
            raise ValueError
        return res
    count += 1
    if count > 12:
        raise ValueError
    parts = []
    media = {}
    if ext in IMAGES:
        with Image.open(io.BytesIO(data)) as im:
            if im.format != IMAGES[ext] and not (
                IMAGES[ext] == "JPEG" and im.format == "MPO"
            ):
                raise ValueError
            for frame in range(getattr(im, "n_frames", 1) if art else 1):
                im.seek(frame)
                parts.append(sample(im.copy() if art else im, art))
    elif ext == "pdf" and data.startswith(b"%PDF-"):
        import pypdfium2 as pdf

        with pdf.PdfDocument(data) as doc:
            if not 1 <= len(doc) <= 24:
                raise ValueError
            for page in doc:
                if art:
                    parts.append(sample(pdf_image(page, 1900, 2.5), True))
                else:
                    parts.append(pdf_report_page(page))
    elif ext == "docx":
        with archive(data, True) as z:
            root = fromstring(z.read("word/document.xml"))
            if not art:
                in_table = {
                    node
                    for table in root.iter()
                    if table.tag.endswith("}tr")
                    for node in table.iter()
                }
                parts.append(
                    "\n".join(
                        "".join(p.itertext())
                        for p in root.iter()
                        if (p.tag.endswith("}p") or p.tag == "p") and p not in in_table
                    )
                )
                parts.extend(
                    " | ".join(
                        "".join(c.itertext()).strip()
                        for c in tr
                        if c.tag.endswith("}tc")
                    )
                    for tr in root.iter()
                    if tr.tag.endswith("}tr")
                )
            parts = ["\n".join(parts)] if parts else []
            pictures = dict.fromkeys(docx_art_names(z, root)) if art else z.namelist()
            for f in pictures:
                if f.startswith("word/media/") and f.split(".")[-1].lower() in IMAGES:
                    image_data = z.read(f)
                    if views is not None:
                        media[len(parts)] = image_data
                    with Image.open(io.BytesIO(image_data)) as im:
                        parts.append(sample(im, art))
    elif ext == "doc" and data.startswith(bytes.fromhex("d0cf11e0a1b11ae1")):
        if art:
            parts.extend(word97_art(data))
        else:
            result = subprocess.run(
                ["antiword", "-m", "UTF-8.txt", "-"],
                input=data,
                capture_output=True,
                timeout=12,
                check=False,
            )
            if result.returncode:
                raise ValueError
            parts.append(result.stdout.decode(errors="replace")[:150000])
    else:
        raise ValueError
    if art:
        if not parts:
            raise ValueError
        return [
            dict(
                picture=picture, location=f"第 {i} 页" if ext == "pdf" else f"图片 {i}"
            )
            for i, picture in enumerate(parts, 1)
        ]
    # Keep each PDF page and each embedded image independent. A label on one
    # page must not borrow a number, a version or a diagnosis from another.
    result = []
    remaining = 200000
    for number, part in enumerate(parts):
        if remaining <= 0:
            break
        part, confirmed = part if isinstance(part, tuple) else (part, None)
        if inventory is not None:
            text = _compact(part[:remaining])
            if re.search(
                r"临床诊断|诊断证明|诊断结论|初步诊断|门诊病历|出院诊断|诊断[:：]|诊断意见|确诊为",
                text,
            ):
                inventory["dx"] = True
            if re.search(
                r"WISC|韦氏|瑞[文雯]测验|智力测[查试验]|智商测试|智力评估|总智商|FSIQ",
                text,
                re.I,
            ):
                inventory["iq"] = True
        item = select(part[:remaining])
        if current:
            current_report(part[:remaining], item)
        if confirmed is not None:
            item["indices"] = confirmed if len(part) <= remaining else {}
        if views is not None and sum(len(v.get("image", "")) for v in views) < 16 * M:
            view = preview_page(
                data, ext, number, media, part[:remaining], item, nested
            )
            if view:
                views.append(view)
        remaining -= len(part)
        if item["indices"] or item["flags"] or item.get("observations"):
            if current:
                if ext in ("doc", "docx"):
                    item["location"] = f"图片 {number}" if number else "正文"
                elif ext == "pdf":
                    item["page"] = number + 1
                if nested:
                    item["member"] = count
            if item not in result:
                result.append(item)
    return result or [{"indices": {}, "flags": []}]


def thumbnail(data, view):
    """Small first-page rendition. Only invoked in the isolated extraction worker."""
    if view == "pdf":
        import pypdfium2 as pdf

        with pdf.PdfDocument(data) as doc:
            page = doc[0]
            image = pdf_image(page, 320)
    else:
        with Image.open(io.BytesIO(data)) as original:
            original.draft("RGB", (320, 320))
            original.thumbnail((320, 320), Image.Resampling.LANCZOS)
            image = ImageOps.exif_transpose(original)
    white = Image.new("RGB", image.size, "white")
    rgba = image.convert("RGBA")
    white.paste(rgba, mask=rgba.getchannel("A"))
    buf = io.BytesIO()
    white.save(buf, format="JPEG", quality=82)
    return {"image": base64.b64encode(buf.getvalue()).decode()}


def page_image(data, ext, number, *, thumb=False):
    if not 1 <= number <= 32:
        raise ValueError
    edge = 320 if thumb else 2100
    if ext == "pdf":
        import pypdfium2 as pdf

        with pdf.PdfDocument(data) as doc:
            if number > len(doc):
                raise ValueError
            image = pdf_image(doc[number - 1], edge)
    elif ext in IMAGES:
        with Image.open(io.BytesIO(data)) as im:
            im.seek(number - 1)
            if im.width * im.height > 30000000:
                raise ValueError
            im.thumbnail((edge, edge), Image.Resampling.LANCZOS)
            image = ImageOps.exif_transpose(im)
    elif ext in {"doc", "docx", "zip"}:
        # Reuse the upload ordering for embedded works, without calling a model.
        pics = scan(data, ext, art=True)
        raw = base64.b64decode(pics[number - 1]["picture"], validate=True)
        return thumbnail(raw, "jpg") if thumb else {"image": pics[number - 1]["picture"]}
    else:
        raise ValueError
    buf = io.BytesIO()
    image = image.convert("RGBA")
    white = Image.new("RGB", image.size, "white")
    white.paste(image, mask=image.getchannel("A"))
    white.save(buf, format="JPEG", quality=82 if thumb else 90)
    return {"image": base64.b64encode(buf.getvalue()).decode()}


if __name__ == "__main__":
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (60, 61))
        if sys.platform == "linux":
            resource.setrlimit(resource.RLIMIT_AS, (1500 * M, 1500 * M))
        if sys.argv[2] == "thumbnail":
            print(json.dumps(thumbnail(sys.stdin.buffer.read(96 * M + 1), sys.argv[1])))
            sys.exit(0)
        if sys.argv[2].startswith(("page-", "work-")):
            thumb = sys.argv[2] == "work-thumb"
            number = 1 if thumb else int(sys.argv[2][5:])
            print(json.dumps(page_image(sys.stdin.buffer.read(96 * M + 1), sys.argv[1], number, thumb=thumb)))
            sys.exit(0)
        inventory = {} if sys.argv[2] in ("report", "report-v2") else None
        views = [] if sys.argv[2] == "preview" else None
        result = scan(
            sys.stdin.buffer.read(32 * M + 1),
            sys.argv[1],
            sys.argv[2] == "art",
            views=views,
            inventory=inventory,
            current=sys.argv[2] == "report-v2",
        )
        if inventory:
            result[0]["_document"] = inventory
        print(json.dumps(views if views is not None else result, ensure_ascii=False))
    except Exception:  # noqa: BLE001 - no document details leave this worker
        sys.exit(2)
