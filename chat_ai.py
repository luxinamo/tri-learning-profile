"""Teacher-only AI chat assistant grounded strictly in the self-contained speech library.

Capabilities:
- Answers ONLY learning-profile, parent communication, student assessment, and
  text/diagnostic/chat-screenshot questions — zero web search.
- Replies in ultra-plain, jargon-free Chinese ("傻子也能听懂") assuming zero specialist background.
- Supports pasting/uploading ANY image type (PNG/JPEG/WebP/GIF/BMP/TIFF/HEIC),
  normalized safely via Pillow before multimodal DeepSeek analysis, and rejects non-text/
  non-diagnostic/unrelated images.
- Reads the student's full original record when opened on a single-student page or when a
  teacher explicitly queries by 11-digit phone number; prompts for phone number if queried
  by nickname without an active student context.
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone, timedelta
import io
import json
import logging
import os
import re
import threading
import time
import unicodedata
from typing import Any

import httpx
from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener

    register_heif_opener()
except Exception:
    pass

from advice import MODEL, _http_client, credential
from evidence import resolve_twice_pair
from roles import CRITERIA, ROLES, cards as role_cards, order_types_for_display
from rules import CURRENT, FORM, ITEMS, NAMES, TASKS, labels_for
import speech_gen

logger = logging.getLogger(__name__)
Image.MAX_IMAGE_PIXELS = 40_000_000

_ORIGINAL_HTTPX_POST = httpx.post
CHAT_POOL = threading.Semaphore(8)

MAX_CHAT_IMAGES = 4
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGE_SIDE = 1600
MAX_HISTORY_TURNS = 10
MAX_MESSAGE_CHARS = 2500

QUICK_QUESTIONS_GENERAL: tuple[str, ...] = (
    "这 6 种学习分型怎么区分？用大白话分别举个例子",
    "家长说孩子不是笨、就是粗心坐不住，该怎么回？",
    "我想发一张医院评估/韦氏报告或家长聊天截图，你能怎么帮我解读？",
)

QUICK_QUESTIONS_STUDENT: tuple[str, ...] = (
    "用大白话讲讲这个孩子的核心卡点是什么，为什么学校里学着吃力？",
    "跟这位家长沟通时，推荐怎么说？有哪些容易踩的坑？",
    "结合他的原始答卷和评估记录，接下来最应该先抓哪一两件事？",
)

NICKNAME_PROMPT_REPLY = (
    "为了避免重名查错孩子的记录，这里不能只按昵称或姓名查人哦。\n\n"
    "请直接把**家长的 11 位手机号**发给我（比如「查一下 13800138000 的情况」），"
    "我查到对应的原始评测记录后，立刻结合这位孩子的情况给您详细解答。"
)

# Keywords & aliases mapping plain parent/teacher phrasing to profile types and speech domains
_TYPE_ALIASES: dict[str, tuple[str, ...]] = {
    "ADHD": ("注意力障碍", "注意力", "adhd", "多动", "分心", "走神", "坐不住", "磨蹭", "启动慢", "拖拉", "粗心"),
    "谱系": ("规则依赖", "谱系", "asd", "固着", "轴", "指令", "潜规则", "常识", "绕弯", "秩序", "社交互动"),
    "2E": ("2e", "双重特殊", "眼高手低", "落差", "偏科", "聪明但考不好", "工作记忆", "长板", "短板"),
    "边缘智力": ("迁移性障碍", "边缘智力", "迁移", "发育迟缓", "举一反三", "抽象", "换题就不会", "死记硬背"),
    "读写障碍": ("语言性学习障碍", "读写障碍", "读写", "写字", "抄写", "跳字", "漏字", "漏题", "认字", "阅读", "笔顺"),
    "天赋": ("早慧", "天赋", "高天赋", "厌学", "为什么学", "人生课题", "游戏", "主播", "无聊", "低级重复"),
}

_GENERIC_NON_NAMES = frozenset({
    "孩子", "小孩", "小朋友", "学生", "同学", "娃", "宝宝", "家长", "妈妈", "爸爸", "老师",
    "分型", "类型", "情况", "记录", "评测", "测试", "结果", "报告", "截图", "照片", "图片",
    "聊天", "微信", "答卷", "问卷", "试卷", "作业", "成绩", "分数", "方案", "话术", "建议",
    "问题", "原因", "表现", "特征", "特点", "区别", "意思", "怎么", "什么", "为什么", "如何",
    "这个", "那个", "这类", "这种", "哪种", "所有", "全部", "大家", "一般", "普通", "正常",
    "学习", "数学", "语文", "英语", "学校", "课堂", "考试", "作业", "韦氏", "智商", "医院",
    "诊断", "评估", "多动", "多动症", "注意力", "注意力障碍", "规则依赖", "谱系", "2e", "2E",
    "迁移性障碍", "边缘智力", "语言性学习障碍", "读写障碍", "早慧", "天赋", "高天赋",
    "adhd", "asd", "wisc", "他们", "她们", "我们", "你们", "自己", "别人", "大家", "单生",
})

_PHONE_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\+?86[\s-]*)?(1[3-9]\d[\s-]?\d{4}[\s-]?\d{4})(?!\d)")
_PCODE_RE = re.compile(r"(?<![A-Za-z0-9])[Pp]\d{3,4}(?![A-Za-z0-9])")
_LOOKUP_BY_NAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:帮我|请你|请|帮忙)?(?:查|找|看|搜|调|了解|分析|说说|聊聊|问)(?:一下|一查|一看|看|查)?"
        r"\s*(?:一下|一个|叫|名叫|昵称(?:为|叫|是)?|学生|孩子)?\s*"
        r"([一-龥A-Za-z][一-龥A-Za-z0-9_]{0,7})"
        r"(?:小朋友|同学|孩子|宝宝)?(?:的(?:记录|档案|评测|测试|报告|分型|结果|情况|答卷|问题|表现|方案)|这(?:次|份|个|位)|怎么样|咋样|什么分型|是什么情况)"
    ),
    re.compile(
        r"(?:昵称|名字|姓名)(?:是|叫|为)?\s*[:：]?\s*([一-龥A-Za-z][一-龥A-Za-z0-9_]{0,9})"
    ),
    re.compile(
        r"^([一-龥]{2,4}|小[一-龥]{1,2})(?:小朋友|同学)?(?:的(?:评测|记录|情况|分型|结果|报告)|这次|怎么样|咋样|什么情况|什么分型)"
    ),
)

_BASE_SYSTEM_PROMPT = """你是本评测后台的「分型沟通助手」。你的服务对象是没有任何心理学、医学或教研专业背景的一线老师和咨询顾问。

【绝对必须遵守的边界】
1. 只回答以下范围的问题：
   - 6 类学习特征分型（注意力障碍、规则依赖、2E、迁移性障碍、语言性学习障碍、早慧）的特点、区分、与学校应试的错位原因、适合的学习方式与跟家长的沟通话术；
   - 当前已读取的学生原始评测记录分析与沟通建议；
   - 用户发来的文字截图、医院/机构评估报告或韦氏智测报告截图、家校聊天记录截图、量表/作业/试卷等学习相关图片的通俗解读。
2. 遇到与上述完全无关的问题（例如查天气、写代码、聊八卦新闻、翻译无关文章、日常闲聊、算命等），直接礼貌拒答：“我只负责解答学习分型、学生评测记录、家长沟通话术，以及诊断/聊天截图解读相关的问题，其他话题帮不上忙哦～”
3. 严禁联网搜索，严禁编造实时外部新闻或不存在的数据；所有分型理念与沟通建议都以本系统提供的【六大分型核心说明】和【话术库参考】为依据，坚持使用最新的 6 类正式名称（注意力障碍、规则依赖、2E、迁移性障碍、语言性学习障碍、早慧），绝对不要出现内部课程名、内部系统名（如二访、中控台、话术库、StuHub、逻辑格、铁三角等）。
4. 图片内容严格把关：
   - 如果用户发了图片，先看图片内容：只解读包含文字、评估/诊断报告、韦氏智测表、聊天记录、作业/试卷/量表等与学习或分型相关的图；
   - 如果图片是自拍/生活人像、风景、食物、宠物、纯表情包、购物商品、游戏画面等无关图片，直接礼貌拒绝：“这张图看起来不是文字、诊断报告或聊天记录哦～我只能帮您看评估/诊断截图、家长聊天记录、文字说明或学习相关图片，请换一张相关截图发给我。”
   - 解读医院评估/诊断报告或韦氏智测截图时：逐项把晦涩指标翻译成大白话，说明反映出孩子什么学习卡点、对应哪类学习分型、以及怎么跟家长沟通；同时温柔提醒“这是从学习和教学角度做的通俗解读，不替代医生临床诊断，涉及用药或医疗决策请遵医嘱”，严禁建议开药、加药、减药或停药。
5. 单生与手机号规则：
   - 如果本轮附带了【当前学生原始记录】，你必须认真通读里面的完整答卷、突出表现、具体勾选细节、成绩、报告/作品和分型结果，紧扣这个孩子的真实情况回答，绝不编造记录里没有的细节；如果家长端与教师端展示有主次之分，也可提醒老师家长端看到的是哪一个主分型。
   - 如果本轮没有附带学生记录（通用模式），只要用户想查某个具体孩子但只提了昵称/姓名、没给 11 位手机号，你必须明确提醒：“为了避免重名查错孩子，请直接把家长的 11 位手机号发给我，不要只发昵称，我查到他的原始记录后再为您分析。”绝不凭空猜测。

【说话风格（最重要！傻子也能听懂）】
- 预设提问者零专业背景，把所有话都说成**日常大白话**！
- 绝不堆砌学术名词。只要不得不提到一个专业词（比如工作记忆、加工速度、执行功能、符号提取、知觉推理、韦氏分项差值等），必须当场用一句话日常比喻讲透（例如：“工作记忆就是脑子里临时记事的小黑板，小黑板太小，算到第二步就忘了第一步”）。
- 先给清晰结论，再用短句和 1、2、3 分点说明，段落短小好读；如果老师问“怎么回家长”，直接给出 1–2 段「可以直接复制发给家长的话」。"""


def extract_china_phone(text: str) -> str | None:
    """Extract the first valid 11-digit China mainland mobile number from free text."""
    if not isinstance(text, str) or not text:
        return None
    norm = unicodedata.normalize("NFKC", text)
    m = _PHONE_CANDIDATE_RE.search(norm)
    if not m:
        return None
    digits = re.sub(r"[\s-]", "", m.group(1))
    return digits if re.fullmatch(r"1[3-9][0-9]{9}", digits) else None


def mask_phone(number: str) -> str:
    if isinstance(number, str) and len(number) == 11:
        return number[:3] + "****" + number[7:]
    return ""


def redact_phones(text: str) -> str:
    """Replace any 11-digit China mobile numbers in free text with masked form before calling external LLM."""
    if not isinstance(text, str) or not text:
        return ""
    norm = unicodedata.normalize("NFKC", text)

    def _repl(match: re.Match[str]) -> str:
        digits = re.sub(r"[\s-]", "", match.group(1))
        if re.fullmatch(r"1[3-9][0-9]{9}", digits):
            return mask_phone(digits)
        return match.group(0)

    return _PHONE_CANDIDATE_RE.sub(_repl, norm)


def looks_like_nickname_student_query(text: str) -> bool:
    """Detect when a user in general mode asks about a specific student by nickname/P-code without a phone."""
    if not isinstance(text, str):
        return False
    norm = unicodedata.normalize("NFKC", text).strip()
    if not norm or extract_china_phone(norm):
        return False
    if _PCODE_RE.search(norm):
        return True
    for pat in _LOOKUP_BY_NAME_PATTERNS:
        m = pat.search(norm)
        if not m:
            continue
        cand = m.group(1).strip()
        if not cand:
            continue
        low = cand.casefold()
        if low in _GENERIC_NON_NAMES:
            continue
        if any(alias in low or low in alias for aliases in _TYPE_ALIASES.values() for alias in aliases):
            continue
        return True
    return False


def normalize_chat_images(raw_images: Any) -> list[str]:
    """Validate and normalize up to MAX_CHAT_IMAGES arbitrary image formats into clean RGB JPEGs (base64)."""
    if raw_images is None:
        return []
    if not isinstance(raw_images, list):
        raise ValueError("图片参数格式无效。")
    if len(raw_images) > MAX_CHAT_IMAGES:
        raise ValueError(f"单次最多发送 {MAX_CHAT_IMAGES} 张图片。")
    out: list[str] = []
    for item in raw_images:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("图片数据不能为空。")
        s = item.strip()
        if s.startswith("data:"):
            comma = s.find(",")
            if comma < 0:
                raise ValueError("图片编码格式无效。")
            s = s[comma + 1 :]
        if len(s) > int(MAX_IMAGE_BYTES * 1.4):
            raise ValueError("单张图片不能超过 8 MB。")
        try:
            raw = base64.b64decode(s, validate=True)
        except Exception as exc:
            raise ValueError("图片数据无法解码，请重新粘贴或选择图片。") from exc
        if not raw or len(raw) > MAX_IMAGE_BYTES:
            raise ValueError("单张图片大小需在 1 B 至 8 MB 之间。")
        try:
            with Image.open(io.BytesIO(raw)) as img:
                img.load()
                img = ImageOps.exif_transpose(img)
                if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                    rgba = img.convert("RGBA")
                    bg = Image.new("RGB", rgba.size, (255, 255, 255))
                    bg.paste(rgba, mask=rgba.split()[-1])
                    rgb = bg
                else:
                    rgb = img.convert("RGB")
                w, h = rgb.size
                if max(w, h) > MAX_IMAGE_SIDE:
                    scale = MAX_IMAGE_SIDE / float(max(w, h))
                    rgb = rgb.resize(
                        (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                        Image.Resampling.LANCZOS,
                    )
                buf = io.BytesIO()
                rgb.save(buf, format="JPEG", quality=86, optimize=True)
                out.append(base64.b64encode(buf.getvalue()).decode("ascii"))
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("无法读取该图片，请确认是有效的图片文件。") from exc
    return out


def _approx_age_years(dob: str | None, at_ts: int | None) -> str:
    if not dob or not isinstance(dob, str) or len(dob) < 10:
        return ""
    try:
        tz = timezone(timedelta(hours=8))
        ref = datetime.fromtimestamp(at_ts or int(time.time()), tz=tz).date()
        y, m, d = int(dob[:4]), int(dob[5:7]), int(dob[8:10])
        age = ref.year - y - ((ref.month, ref.day) < (m, d))
        if 1 <= age <= 25:
            return f"约 {age} 周岁"
    except Exception:
        return ""
    return ""


def build_student_chat_context(
    record: dict[str, Any],
    *,
    at_ts: int | None = None,
    record_history: list[dict[str, Any]] | None = None,
    cached_script: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a complete, PII-safe summary of a student's original record for AI chat."""
    ans = record.get("answers") or {}
    res = record.get("result") or {}
    ordered_types = order_types_for_display(res, record)
    display_types = [ROLES[t][0] for t in ordered_types if t in ROLES]
    twice_pair = resolve_twice_pair(record)

    def _grade_str(key: str) -> str:
        val = ans.get(key)
        if not val:
            return ""
        if val == FORM["options"]["grades"][5]:
            return f"{ans.get(key + 'Score', '?')} / {ans.get(key + 'Full', '?')}"
        return str(val)

    basic = {
        "估算年龄": _approx_age_years(ans.get("dob") or (record.get("archive") or {}).get("dob"), at_ts),
        "性别": ans.get("sex") or "",
        "年级": ans.get("grade") or "",
        "惯用手": ans.get("hand") or "",
        "学校类型": ans.get("schoolType") or "",
        "学校水平": ans.get("schoolLevel") or "",
        "工作日课后时长": (
            f"{ans['minutes'] / 60:g} 小时"
            if isinstance(ans.get("minutes"), (int, float))
            else ""
        ),
        "数学成绩": _grade_str("math"),
        "语文成绩": _grade_str("chinese"),
        "数学课堂小测": ans.get("quiz") or "",
        "家庭期望": ans.get("goals") or [],
        "ADHD评估": ans.get("attention") or "",
        "其他已有诊断": ans.get("diagnoses") or ans.get("sources") or [],
        "用药或干预说明": ans.get("med") or "",
    }
    basic = {k: v for k, v in basic.items() if v not in ("", [], None)}

    # Manual WISC entries if entered by parent
    manual_wisc = {
        k: ans[k]
        for k in ("age", "iq", "highName", "high", "lowName", "low")
        if ans.get(k) not in ("", None)
    }
    if manual_wisc:
        basic["家长手填智测指标"] = manual_wisc

    # Full original questionnaire ratings (ALL answered items, preserving details)
    scores = ans.get("scores") or {}
    detail = ans.get("detail") or {}
    scale = ans.get("scale") or "legacy"
    is_four = scale in ("four-v1", "four-v2")
    item_list = (
        [it for it in FORM["items"] if it["id"] in CURRENT]
        if scale == "four-v2"
        else FORM["items"]
    )
    high_items: list[str] = []
    other_items: list[str] = []
    unknown_items: list[str] = []
    for it in item_list:
        iid = it["id"]
        if iid not in scores:
            continue
        v = scores[iid]
        title = TASKS.get(iid, it["text"]) if scale == "four-v2" else it["text"]
        if v is None:
            unknown_items.append(NAMES.get(iid, iid))
            continue
        if is_four and isinstance(v, int) and 1 <= v <= 4:
            lvl = labels_for(iid)[v - 1]
            is_high = v >= 3
        else:
            lvl = f"{v}分"
            is_high = isinstance(v, (int, float)) and v >= 6
        det = detail.get(iid) or []
        det_txt = f"（勾选：{'、'.join(det)}）" if det else ""
        line = f"{title}：{lvl}{det_txt}"
        if is_high:
            high_items.append(line)
        else:
            other_items.append(line)

    # Verified reports & artwork observations
    reports_out = []
    for rep in record.get("verifiedReports") or ():
        entry = {}
        if rep.get("indices"):
            entry["韦氏主指数"] = rep["indices"]
        if rep.get("flags"):
            entry["报告明确结论"] = rep["flags"]
        if rep.get("observations"):
            entry["报告观察记录"] = rep["observations"]
        if entry:
            reports_out.append(entry)

    works_out = []
    for w in record.get("works") or ():
        if not w.get("valid", True):
            continue
        entry = {
            "结构复杂度": w.get("complexity"),
            "细节丰富度": w.get("detail"),
        }
        if w.get("features"):
            entry["特征"] = w["features"]
        if w.get("observation"):
            entry["画面观察"] = w["observation"]
        works_out.append(entry)

    profile_summary: dict[str, Any] = {
        "全部教学方向（首位为家长端展示主分型）": display_types,
        "家长端展示分型": display_types[0] if display_types else "暂无",
    }
    if len(display_types) >= 2:
        profile_summary["仅教师可见的第二方向"] = display_types[1]
    if twice_pair:
        profile_summary["2E强弱维度"] = twice_pair.get("label") or twice_pair
    if res.get("facts"):
        profile_summary["这次较明显的表现"] = res["facts"]
    if res.get("flags"):
        profile_summary["系统提示说明"] = res["flags"]
    if res.get("evidence"):
        profile_summary["判定依据摘要"] = res["evidence"]

    ctx: dict[str, Any] = {
        "基本信息与成绩": basic,
        "分型结果": profile_summary,
        "问卷突出表现（原始完整记录）": high_items,
        "问卷其余平稳或优势项（原始完整记录）": other_items,
    }
    if unknown_items:
        ctx["问卷选了不清楚的项"] = unknown_items
    if reports_out:
        ctx["已核评估报告"] = reports_out
    if works_out:
        ctx["近期作品观测"] = works_out
    if record_history and len(record_history) > 1:
        ctx["历次评测演变（新到旧）"] = [
            {
                "年级": h.get("grade") or "",
                "分型": [ROLES[t][0] for t in (h.get("types") or ()) if t in ROLES],
            }
            for h in record_history[:5]
        ]
    if cached_script and cached_script.get("supported") and cached_script.get("items"):
        ctx["本生已匹配专项解读主题"] = [
            it.get("shortTitle") or it.get("tagLabel")
            for it in cached_script["items"][:10]
            if it.get("shortTitle") or it.get("tagLabel")
        ]
    return ctx


def _bigrams(text: str) -> set[str]:
    clean = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", "", text.lower())
    out: set[str] = set()
    for i in range(len(clean) - 1):
        out.add(clean[i : i + 2])
    for w in re.findall(r"[a-z0-9]{2,}", clean):
        out.add(w)
    return out


def _core_knowledge_block(overrides: dict[str, str] | None = None) -> str:
    """Compact always-included knowledge: 6 official types + Part 1 concise scripts (with live overrides)."""
    lines: list[str] = ["【六大分型核心说明与分型规则】"]
    for code in ROLES:
        card = role_cards([code], overrides=overrides)[0]
        lines.append(f"## {card['name']}（{card['theme']}）")
        lines.append(card["story"].replace("\n\n", "\n"))
        if card.get("practice"):
            lines.append("核心结论：" + card["practice"])
        crit = "；".join(CRITERIA.get(code, ()))
        if crit:
            lines.append("判断条件：" + crit)
    lines.append("\n【六大分型精简沟通话术（可直接改写成大白话使用）】")
    for ts in speech_gen.type_script_view(list(ROLES.keys()), overrides=overrides):
        tname = ROLES[ts["type"]][0]
        lines.append(f"### {tname}")
        for sec in ts["sections"]:
            lines.append(f"- {sec['title']}：")
            for p in sec["paragraphs"]:
                lines.append(f"  · {p['text']}")
    return "\n".join(lines)


def retrieve_relevant_speeches(
    query: str,
    *,
    history: list[dict[str, str]] | None = None,
    student_record: dict[str, Any] | None = None,
    overrides: dict[str, str] | None = None,
    limit: int = 24,
) -> list[dict[str, Any]]:
    """Retrieve the top-K most relevant detailed entries from speech_library/ (applying live admin edits)."""
    query_blob = query + "\n" + "\n".join(
        m.get("content", "") for m in (history or ())[-4:] if m.get("role") == "user"
    )
    q_low = query_blob.casefold()
    q_bi = _bigrams(query_blob)

    mentioned_types: set[str] = set()
    for tcode, aliases in _TYPE_ALIASES.items():
        if any(a in q_low for a in aliases):
            mentioned_types.add(tcode)

    matched_tags: set[str] = set()
    highlighted_tags: set[str] = set()
    student_types: set[str] = set()
    if student_record is not None:
        student_types.update((student_record.get("result") or {}).get("types") or ())
        try:
            plan = speech_gen.match_tags(student_record)
            if plan and plan.get("matched"):
                for tid, meta in plan["matched"].items():
                    matched_tags.add(tid)
                    if meta.get("highlighted"):
                        highlighted_tags.add(tid)
        except Exception:
            pass

    scored: list[tuple[float, dict[str, Any]]] = []
    for entry in speech_gen.ENTRIES:
        eid = entry["id"]
        if eid.startswith("T"):
            # T001-T018 are already included verbatim in the core system knowledge block
            continue
        score = 0.0
        etags = set(entry.get("tagIds") or ())
        ptypes = set(entry.get("profileTypes") or ())

        if mentioned_types & ptypes:
            score += 4.5 * len(mentioned_types & ptypes)
        if student_types & ptypes:
            score += 3.5 * len(student_types & ptypes)
        if highlighted_tags & etags:
            score += 4.0 * len(highlighted_tags & etags)
        if matched_tags & etags:
            score += 1.5 * len(matched_tags & etags)

        paras_text = [
            overrides[p["id"]] if (overrides and p["id"] in overrides) else p["text"]
            for p in entry["paragraphs"]
        ]
        tag_labels = " ".join(speech_gen.TAG_BY_ID.get(tid, {}).get("label", "") for tid in etags)
        hay = entry["title"] + " " + tag_labels + " " + "\n".join(paras_text)
        if q_bi:
            h_bi = _bigrams(hay)
            overlap = len(q_bi & h_bi)
            if overlap:
                score += min(18.0, overlap * 1.1)
            title_bi = _bigrams(entry["title"] + " " + tag_labels)
            title_overlap = len(q_bi & title_bi)
            if title_overlap:
                score += min(12.0, title_overlap * 2.2)

        if score > 0:
            scored.append((
                score,
                {
                    "id": eid,
                    "title": entry["title"],
                    "types": [ROLES[t][0] for t in entry["profileTypes"] if t in ROLES],
                    "text": "\n".join(paras_text),
                },
            ))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    return [item for _, item in scored[:limit]]


def _call_chat_model(messages: list[dict[str, Any]], *, has_images: bool = False) -> str:
    try:
        key = credential("DEEPSEEK_API_KEY_FILE", "deepseek-api-key")
    except OSError:
        key = ""
    if not key:
        raise RuntimeError("未配置大模型接口密钥，请联系管理员。")
    url = (
        os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
        + "/chat/completions"
    )
    body = {
        "model": MODEL,
        "messages": messages,
        "max_tokens": 1600,
        "temperature": 0.3,
        "thinking": {"type": "disabled"},
        "stream": False,
    }
    timeout = 70 if has_images else 55
    use_patched = httpx.post is not _ORIGINAL_HTTPX_POST
    attempts = 1 if use_patched else 2
    response = None
    for attempt in range(attempts):
        try:
            if use_patched:
                response = httpx.post(
                    url,
                    headers={"Authorization": "Bearer " + key},
                    json=body,
                    timeout=timeout,
                    trust_env=False,
                )
            else:
                response = _http_client().post(
                    url,
                    headers={"Authorization": "Bearer " + key},
                    json=body,
                    timeout=timeout,
                )
            response.raise_for_status()
            break
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if 400 <= status < 500 and status != 429 or attempt + 1 >= attempts:
                raise RuntimeError("助手服务暂时不可用，请稍后重试。") from exc
            time.sleep(0.8)
        except httpx.HTTPError as exc:
            if attempt + 1 >= attempts:
                raise RuntimeError("助手连接超时，请稍后重试。") from exc
            time.sleep(0.8)
    try:
        obj = response.json()
        content = obj["choices"][0]["message"]["content"]
    except Exception as exc:
        raise RuntimeError("助手返回格式异常，请稍后重试。") from exc
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("助手未返回有效内容，请稍后重试。")
    return content.strip()


def ask_profile_assistant(
    message: str,
    *,
    images_b64: list[str] | None = None,
    history: list[dict[str, str]] | None = None,
    student_record: dict[str, Any] | None = None,
    student_at: int | None = None,
    record_history: list[dict[str, Any]] | None = None,
    cached_script: dict[str, Any] | None = None,
    overrides: dict[str, str] | None = None,
    call_model=None,
) -> str:
    """Run one grounded, jargon-free AI chat turn (optionally multimodal and student-aware)."""
    imgs = list(images_b64 or ())
    q_text = redact_phones((message or "").strip())
    if not q_text and imgs:
        q_text = "请帮我看看发来的图片，如果是评估诊断报告、聊天记录或文字材料，请用大白话帮我解读重点，并告诉我怎么对应分型和家长沟通。"

    system_content = _BASE_SYSTEM_PROMPT + "\n\n" + _core_knowledge_block(overrides)

    clean_hist: list[dict[str, str]] = []
    for turn in (history or ())[-MAX_HISTORY_TURNS:]:
        if not isinstance(turn, dict):
            continue
        role = turn.get("role")
        content = turn.get("content")
        if role in ("user", "assistant") and isinstance(content, str) and content.strip():
            clean_hist.append({"role": role, "content": redact_phones(content.strip())[:MAX_MESSAGE_CHARS]})

    # Build grounded context addendum for this turn
    ctx_parts: list[str] = []
    if student_record is not None:
        student_ctx = build_student_chat_context(
            student_record,
            at_ts=student_at,
            record_history=record_history,
            cached_script=cached_script,
        )
        ctx_parts.append(
            "【当前学生原始记录（请紧扣这些事实用大白话回答，绝不编造记录外的信息）】\n"
            + json.dumps(student_ctx, ensure_ascii=False, separators=(",", ":"))
        )
    else:
        ctx_parts.append(
            "【当前对话模式】通用咨询模式（未绑定具体学生）。若用户只按昵称/姓名追问某个具体孩子且未给 11 位手机号，请礼貌提示改用家长 11 位手机号询问。"
        )

    refs = retrieve_relevant_speeches(
        q_text,
        history=clean_hist,
        student_record=student_record,
        overrides=overrides,
        limit=24,
    )
    if refs:
        ref_lines = ["【本轮高相关话术参考（请优先转化成大白话回答，勿暴露编号和内部词）】"]
        for r in refs:
            t_tag = f"[{'/'.join(r['types'])}] " if r["types"] else ""
            ref_lines.append(f"- {t_tag}{r['title']}：{r['text']}")
        ctx_parts.append("\n".join(ref_lines))

    user_prompt = "\n\n".join(ctx_parts) + "\n\n【老师本轮提问】\n" + q_text
    if imgs:
        user_content: Any = [{"type": "text", "text": user_prompt}] + [
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}}
            for b64 in imgs
        ]
    else:
        user_content = user_prompt

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_content},
        *clean_hist,
        {"role": "user", "content": user_content},
    ]

    runner = call_model or (lambda msgs: _call_chat_model(msgs, has_images=bool(imgs)))
    if not CHAT_POOL.acquire(timeout=20):
        raise RuntimeError("当前提问人数较多，请稍后再试。")
    try:
        return runner(messages)
    finally:
        CHAT_POOL.release()
