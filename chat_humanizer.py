"""Runtime Chat Humanizer (说人话 / 去 AI 味) rules and deterministic post-processor.

Backed by the self-contained skill `.agents/skills/chat-humanizer/SKILL.md`.
Enforces:
- Plain, jargon-free conversational Chinese like an experienced colleague speaking plainly.
- Strictly <= 300 characters, NO numbered lists / bullets / markdown headers / AI boilerplate.
- Clean 2-3 natural paragraphs separated by blank lines so each paragraph can be copied independently.
"""

from __future__ import annotations

import re

MAX_REPLY_CHARS = 300

HUMANIZER_PROMPT = """【说话方式：像懂孩子的资深同事说人话，彻底去 AI 味】
1. 字数与分段铁律：
   - 整条回复**严格控制在 300 字以内**（通常 120～260 字最合适），说完就停，绝不啰嗦注水。
   - **严禁使用任何编号（1. 2. 3. / 一、二、三、）、项目符号（- / * / •）、Markdown 标题（###）或粗体小标题（**xxx：**）**。
   - 明确分成 **2～3 个纯自然段**，段与段之间空一行；每一段独立讲清一件事，方便老师单点某一段直接复制发给家长。
   - 如果需要给老师一段可以直接发给家长的话，直接单独起一段自然写出来，不要加“话术参考：”“可以直接发给家长：”这类前缀标签。
2. 零专业门槛的大白话：
   - 预设对方没有任何心理学、医学或教研背景，绝不堆砌术语；不得不提专业词（如工作记忆、符号提取、执行功能、知觉推理等）时，直接用眼前能想象的日常动作讲透（比如直接说“脑子里临时记事的地方小，算到第二步就忘了第一步”）。
3. 彻底去掉 AI 腔与模板味：
   - 第一句直接回答眼前的事，禁止“非常理解您的焦虑”“这是一个很好的问题”“先说结论”“说白了”“说穿了”“值得注意的是”“需要指出的是”“总而言之”“综上所述”。
   - 不用破折号“——”，不用“核心是：”“建议如下：”“一句话总结：”这类工单式提示冒号，少用“不是……而是……”“并非……而是……”“表面……实则……”这类翻案套话，直接从正面把情况说清楚。
   - 去掉“对于……来说”“当……的时候”大段壳子，去掉“赋能、闭环、抓手、聚焦、底层逻辑、情绪价值、显著改善、系统性提升”这类空词；同一个概念统一叫法，不搞工整排比，结尾不喊口号不强行升华。
   - 守住事实底线：不编造记录或截图里没有的信息；解读医院评估/韦氏报告截图时，在最后一段自然补一句“这是从学习角度做的通俗解读，不替代医生诊断，用药请听医生的”。"""

_BULLET_PREFIX_RE = re.compile(
    r"^\s*(?:"
    r"#{1,6}\s+"
    r"|[-*·•▪▸►]\s+"
    r"|\d{1,2}\s*[.、)）]\s*"
    r"|[一二三四五六七八九十]{1,2}\s*[、.．)）]\s*"
    r"|[（(]\s*(?:\d{1,2}|[一二三四五六七八九十])\s*[)）]\s*"
    r"|>\s*"
    r")+"
)
_LABEL_PREFIX_RE = re.compile(
    r"^(?:先说结论|一句话总结|总结一下|核心是|核心卡点|核心特点|重点是|原因如下|沟通建议|具体建议|建议如下|家长沟通话术|参考话术|回复家长|可以直接发给家长的话|直接发给家长|温馨提示|特别提醒)\s*[：:]\s*"
)
_OPENING_FILLER_RE = re.compile(
    r"^(?:总而言之|综上所述|简单来说|说白了|说穿了|值得注意的是|需要指出的是)\s*[，,：:]\s*"
)
_MD_BOLD_RE = re.compile(r"\*\*([^*\n]+)\*\*")
_MD_CODE_RE = re.compile(r"`([^`\n]+)`")
_DASH_RE = re.compile(r"\s*[—–]{2,}\s*|\s+—\s+")
_HR_LINE_RE = re.compile(r"^\s*[-*_]{3,}\s*$")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?])")


def _clean_paragraph(raw: str) -> str:
    text = raw.strip()
    if not text or _HR_LINE_RE.match(text):
        return ""
    text = _MD_BOLD_RE.sub(r"\1", text)
    text = _MD_CODE_RE.sub(r"\1", text)
    # Strip repeated heading/bullet/number markers at start
    prev = None
    while prev != text:
        prev = text
        text = _BULLET_PREFIX_RE.sub("", text).strip()
        text = _LABEL_PREFIX_RE.sub("", text).strip()
        text = _OPENING_FILLER_RE.sub("", text).strip()
    text = _DASH_RE.sub("，", text)
    text = re.sub(r"[，,]{2,}", "，", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip()


def _trim_to_limit(paragraphs: list[str], max_chars: int) -> list[str]:
    """Keep whole natural paragraphs within max_chars (counting body chars, excluding blank separators)."""
    if max_chars <= 0:
        return paragraphs
    total = sum(len(p) for p in paragraphs)
    if total <= max_chars:
        return paragraphs

    kept: list[str] = []
    used = 0
    for para in paragraphs:
        remaining = max_chars - used
        if remaining <= 12:
            break
        if len(para) <= remaining:
            kept.append(para)
            used += len(para)
            continue
        # Trim cleanly at the last complete sentence boundary within remaining chars
        sentences = [s for s in _SENTENCE_SPLIT_RE.split(para) if s]
        built = ""
        for sent in sentences:
            if len(built) + len(sent) <= remaining:
                built += sent
            else:
                break
        if built and len(built) >= 16:
            kept.append(built.strip())
            used += len(built.strip())
        elif not kept:
            # First paragraph alone exceeds max_chars without an early sentence end: cut at punctuation
            cut = para[:remaining]
            last_punc = max(cut.rfind("。"), cut.rfind("！"), cut.rfind("？"), cut.rfind("，"), cut.rfind("；"))
            if last_punc >= 20:
                piece = cut[:last_punc].rstrip("，；, ") + "。"
            else:
                piece = cut[: max(1, remaining - 1)].rstrip("，；, ") + "。"
            kept.append(piece)
            used += len(piece)
        break
    return kept


def sanitize_chat_reply(text: str, *, max_chars: int = MAX_REPLY_CHARS) -> str:
    """Normalize an AI reply into clean <=max_chars natural paragraphs with zero lists/bullets/markdown."""
    if not isinstance(text, str):
        return ""
    norm = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not norm:
        return ""

    # Split on blank lines first; if lines inside a block were formatted as separate bullets/numbered items,
    # promote each bullet line to its own clean paragraph before stripping markers.
    paragraphs: list[str] = []
    for block in re.split(r"\n\s*\n+", norm):
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        has_list_lines = sum(1 for ln in lines if _BULLET_PREFIX_RE.match(ln)) >= 1
        if has_list_lines and len(lines) > 1:
            for ln in lines:
                cleaned = _clean_paragraph(ln)
                if cleaned:
                    paragraphs.append(cleaned)
        else:
            joined = "".join(
                ln if ln.endswith(("。", "！", "？", "，", "；", "：", "!", "?", ",")) else ln + ""
                for ln in lines
            )
            cleaned = _clean_paragraph(joined)
            if cleaned:
                paragraphs.append(cleaned)

    if not paragraphs:
        return ""

    # If model output too many tiny fragments (>4 paragraphs), gently merge very short lead-in lines
    if len(paragraphs) > 4:
        merged: list[str] = []
        for p in paragraphs:
            if merged and len(merged[-1]) < 24 and len(merged[-1]) + len(p) <= 130:
                sep = "" if merged[-1].endswith(("。", "！", "？", "，", "；", "：", "!", "?")) else "，"
                merged[-1] = merged[-1] + sep + p
            else:
                merged.append(p)
        paragraphs = merged

    paragraphs = _trim_to_limit(paragraphs, max_chars)
    return "\n\n".join(paragraphs)
