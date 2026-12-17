"""Bounded offline file extraction in a short-lived child with no credentials."""

import base64
import io
import json
import re
import resource
import stat
import subprocess
import sys
import zipfile
from pathlib import PurePosixPath

from defusedxml.ElementTree import fromstring
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from rules import FLAGS, W4, W5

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
    try:
        return subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "chi_sim+eng", "--psm", "6"],
            input=out.getvalue(),
            capture_output=True,
            timeout=10,
            check=True,
        ).stdout.decode()[:30000]
    except (subprocess.SubprocessError, OSError, UnicodeError):
        return ""


def select(text):
    idx = {}
    seen = set()
    flags = []
    # Require context, same-line named index and a single score, never raw subtest or FSIQ.
    alias = dict(zip(["VCI", "PRI", "WMI", "PSI", "VSI", "FRI"], W4 + W5[1:3]))
    names = "|".join(
        list(dict.fromkeys(W4 + W5)) + list(alias) + ["语言理解", "处理速度"]
    )
    alias.update({"语言理解": "言语理解", "处理速度": "加工速度"})
    lines = [re.sub(r"[\s　]+", "", s).upper() for s in text.splitlines()]
    heading = "".join(lines)
    wisc = bool(re.search(r"韦氏|韦茨|WISC", heading, re.I)) and not re.search(
        r"WPPSI|WAIS|韦氏成人|韦氏幼儿|韦氏学前|WISC[-－]?III\b|韦氏第三版",
        heading,
        re.I,
    )
    # On tables require an explicit composite-score column. Do not use the
    # neighbouring scale sum, percentile or confidence interval as an index.
    column = None
    for raw in text.splitlines():
        cells = [x for x in re.split(r"[\s|｜]+", raw.strip()) if x]
        if not cells:
            continue
        if cells[0] in ("指数", "项目", "量表", "指数名称", "分量表", "合成分数名称"):
            target = [
                i
                for i, c in enumerate(cells)
                if c
                in ("指数分", "指数分数", "合成分", "合成分数", "标准分", "综合分数")
            ]
            column = target[0] if len(target) == 1 else None
        elif (
            column
            and len(cells) > column
            and re.fullmatch(
                "(" + names + r")(?:指数)?(?:[（(][A-Z]{3}[）)])?", cells[0]
            )
            and re.fullmatch(r"\d{2,3}", cells[column])
        ):
            if all(re.fullmatch(r"[0-9]{1,3}", c) for c in cells[1:column]):
                lines.append(cells[0] + "：" + cells[column])
        else:
            column = None
    # Paired label/value on successive lines in PDF tables. Never infer order of unnamed numbers.
    for a, b in zip(lines[:], lines[1:]):
        if re.fullmatch("(" + names + ")(?:指数)?", a) and re.fullmatch(
            r"[0-9]{2,3}", b
        ):
            lines.append(a + "：" + b)
    for line in lines:
        if line.count("|") > 1 and re.search(r"[|]\d+[|]\d", line):
            continue
        for key, x in re.findall(
            r"(?:^|[,，;；|])("
            + names
            + r")(?:指数)?(?:[（(][A-Z]{3}[）)])?[:：=|]?(\d{2,3})(?=分?(?:$|[,，;；|]))",
            line,
        ):
            n = alias.get(key, key)
            if wisc and 30 <= int(x) <= 170:
                if n in idx and idx[n] != int(x):
                    seen.add(n)
                idx[n] = int(x)
        for fragment in re.split("[。;；]", line):
            if re.search(
                r"疑似|可能|待查|待排|不能排除|不排除|尚未|未排除|无法排除|建议|倾向|风险|家长|病史|家族|筛查|问卷|不除外|[?？]",
                fragment,
            ):
                continue
            if re.fullmatch(
                r"(?:诊断|评估结论|报告结论|结论|临床诊断|诊断意见)?[:：]?(?:(?:明确)?(?:已排除|排除|不符合|非|无)(?:ADHD|注意缺陷多动障碍|多动症)(?:诊断标准|诊断)?|(?:ADHD|注意缺陷多动障碍|多动症)[:：]?(?:已排除|明确排除))",
                fragment,
            ):
                flags.append(FLAGS[0])
            m = re.fullmatch(
                r"(?:确诊为?|诊断为?|临床诊断|最终诊断|明确诊断|诊断意见)[:：]?(.+)",
                fragment,
            )
            if m and not re.search(
                "否认|排除|未见|不符合|未发现|并非|没有|不能|无证据", m[1]
            ):
                for term in re.split(r"[,，、＋+]", m[1]):
                    if re.fullmatch(
                        r"(?:ASD|谱系障碍|孤独症谱系障碍|自闭症谱系障碍|儿童孤独症|孤独症|自闭症)(?:[（(]ASD[）)])?",
                        term,
                    ):
                        flags.append(FLAGS[1])
                    elif term in ("书写障碍", "书写表达障碍"):
                        flags.append(FLAGS[2])
    return dict(
        indices={k: v for k, v in idx.items() if k not in seen},
        flags=sorted(set(flags)),
    )


def scan(data, ext, art=False, nested=False):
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
                res.extend(
                    scan(z.read(f), f.filename.split(".")[-1].lower(), art, True)
                )
        if not res:
            raise ValueError
        return res
    count += 1
    if count > 12:
        raise ValueError
    parts = []
    if ext in IMAGES:
        with Image.open(io.BytesIO(data)) as im:
            if im.format != IMAGES[ext]:
                raise ValueError
            parts = [sample(im, art)]
    elif ext == "pdf" and data.startswith(b"%PDF-"):
        import pypdfium2 as pdf

        doc = pdf.PdfDocument(data)
        if not 1 <= len(doc) <= 24:
            raise ValueError
        for page in doc:
            w, h = page.get_size()
            if min(w, h) <= 0:
                raise ValueError
            txt = page.get_textpage().get_text_bounded()[:30000] if not art else ""
            if len(txt.strip()) < 25:
                txt = sample(
                    page.render(scale=min(2.5, 1900 / max(w, h))).to_pil(), art
                )
            parts.append(txt)
        doc.close()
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
            for f in z.namelist():
                if f.startswith("word/media/") and f.split(".")[-1].lower() in IMAGES:
                    with Image.open(io.BytesIO(z.read(f))) as im:
                        parts.append(sample(im, art))
    elif ext == "doc" and data.startswith(bytes.fromhex("d0cf11e0a1b11ae1")):
        if not art:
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
        return [{"picture": (parts or [""])[0]}]
    return [select("\n".join(parts)[:200000])]


if __name__ == "__main__":
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (60, 61))
        if sys.platform == "linux":
            resource.setrlimit(resource.RLIMIT_AS, (1500 * M, 1500 * M))
        result = scan(
            sys.stdin.buffer.read(32 * M + 1), sys.argv[1], sys.argv[2] == "art"
        )
        print(json.dumps(result, ensure_ascii=False))
    except Exception:
        sys.exit(2)
