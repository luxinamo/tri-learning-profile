"""Presentation only. Project saved types in their original order, without exposing the key."""

import re
from rules import A, E, B, S, R, G, FLAGS, ADHD_DX, DELAY_DX, BORDERLINE_DX
from strategy import complete as wisc_complete

ROLES = {
    A: (
        "注意力障碍",
        "pulse",
        "专注窗口短 · 对变化高警觉",
        "这类孩子的核心学习卡点，在于单次持续专注的窗口期偏短、身体坐不住。\n\n他的大脑对周围环境的警觉度很高——教室里的一点声响、身边人的小动作，或是脑海里闪过的新念头，都可能瞬间把注意力带跑；他对兴趣往往也不专一、变化很快，很难靠单一话题长期拉住。\n\n目前的应试教育要求孩子在四十五分钟的大班课堂里安静坐好、连续听讲，课后还要面对长时间、不间断的机械刷题与抄写。对这类孩子来说，上课往往集中几分钟状态就会自然掉线，被迫硬撑长时间连续的机械训练更是一种格外的痛苦。\n\n由于校内反馈又慢、单次任务过长，他的分心和坐不住经常被误以为是“懒”“不认真”或态度问题。",
        "他不是不想学好，而是生理上的专注窗口决定了：长时间连续听讲与机械重复，恰好踩在了他最吃力的节奏上。",
    ),
    S: (
        "规则依赖",
        "lattice",
        "需要精确指令 · 按固定路径建立安全感",
        "这类孩子并不是不认识字，而是在常识理解和语境推敲上常常存在漏洞——面对文字里需要意会的“大概其”语义，或者集体生活里那些没明说的潜规则，他往往理解有偏差。\n\n对他而言，清晰明确的规则才是安全感来源。他只接受非常准确、具体的指令，而且一旦建立起一套做法就容易形成固着，哪怕某些环节已经不必要，也很难接受省略步骤或临时改道。\n\n在现行应试教学里，老师大量依赖“认真点”“自己体会”这类模糊要求，课堂节奏多变、题干又充满隐含常识与绕弯语义，这会不断打乱他的秩序感。\n\n更特别的是，他对喜欢的任务可以长时间高度专注，但走神时的投入深度同样极高，一旦沉浸到自己的思绪里就很难再被拉回课堂——这种“叫不回来”的状态，让他经常被误会为多动症。",
        "他并非缺乏专注力，而是需要把模糊的常识和要求翻译成精确、稳定、可照着执行的清晰规则。",
    ),
    E: (
        "2E（双重特殊）",
        "prism",
        "认知能力内部落差大 · 强项与短板并存",
        "2E（双重特殊）的类型很多，核心特点是孩子内部的各项认知能力落差很大——常见的比如理解能力强但推理能力差、语言能力强但记忆力差，或者逻辑能力强但常识理解差，也有孩子理解极快却在工作记忆或书面输出上明显吃力。\n\n这类孩子通常智商并不低，却会在日常学习中遭遇巨大困扰：有时候看着很简单的题，一下笔就做不对；有些难题一点就透，另一些基础题却反复出错；平时聊起来挺聪明，一到考试分数却总是不理想。\n\n传统应试教育默认学生的各项能力是均衡发展的，一张试卷把理解、推理、记忆、常识和高速书写死死绑在一起打分。\n\n对 2E 孩子来说，卷面和日常反馈总是盯着他的短板挑错，既埋没了他的长项，又让他陷入“我明明懂了、怎么又做不对”的挫败里，还经常被大人误以为是“眼高手低”或不够踏实。",
        "平时聪明、考试失常，不是态度浮躁，而是他的长板与短板拉开了明显落差，不能用“各项均衡”的单一尺子衡量。",
    ),
    B: (
        "迁移性障碍",
        "bridge",
        "难跨题型迁移 · 抽象概念需高频夯实",
        "这类孩子并非学不会，而是知识迁移和抽象概括的门槛明显更高。一个已经练会的解题办法，只要题目稍微换个条件、换一种问法或题型，他就很难把原来的方法迁移过去，往往又不会做了。\n\n反过来，一旦他好不容易靠某一种熟悉的办法把题做对，再想教他一种更巧妙的新办法时，即便听懂甚至学会了，出于对熟悉路径的依赖，他也不太愿意切换使用。无论语文还是数学，面对抽象概念时，他需要借助具象体验反复重复的次数，都远高于其他孩子。\n\n而目前的应试教育习惯按统一进度快速推进，课堂讲完例题就立刻变式刷题、要求“举一反三”，还频繁切换多种解题套路。\n\n这种节奏下，概念还没在他心里扎稳就被推向下一关，最后只能被迫靠死记硬背应付原题——稍微一变条件就卡壳，也极易在不断“讲了又不会”里耗光信心。",
        "他需要的是放慢节奏、从具象走向抽象的高频扎实重复，而不是靠“举一反三”和频繁换招硬追校内进度。",
    ),
    R: (
        "语言性学习障碍",
        "glyph",
        "符号提取与顺序记忆迟缓 · 读写通道负荷高",
        "这类孩子在文字符号提取或顺序记忆功能上发育偏缓，很难像多数同龄人那样在常规应试教育中自然学会读写，单纯加大抄写和机械重复训练的帮助也非常有限。\n\n日常学习里常表现为：文字符号提取速度慢，读长句时读了后面忘了前面，或提笔时无法稳定想起字的具体写法；同时伴随明显的读写焦虑，容易出现跳字漏字、漏写、跳过标点、甚至整道漏题等情况。\n\n传统课堂和考试默认每个孩子都能轻松完成高速阅读与工整手写，把思考能力和读写输出死死绑在同一张卷子上，导致他大量精力在认读和抄写阶段就被消耗殆尽，根本发挥不出真实的思考水平。\n\n更伤人的是，写字慢或字迹不好看时如果被反复要求“写工整”“罚抄重写”，往往会直接伤及孩子的学习人格，让他看着满纸红叉与不好看的卷面，逐渐丧失学习自信。",
        "读写卡顿不是不认真、更不代表脑子不聪明；先把抄写压力和思考拆开，才能护住他的学习自信。",
    ),
    G: (
        "早慧",
        "horizon",
        "认知或自我觉醒较早 · 追问学习的真实意义",
        "这类孩子并没有前五类学习障碍方向的卡点，他的学习智力、社交智力往往发育较早，或是自我人格的建立早于同龄人；也有一些孩子较早找到了学校之外的人生课题（比如深度投入游戏、创作或想成为游戏主播等）。\n\n走到某个阶段，他们常常会突然认真发问：“学习到底是为了什么？”——而身边的常规答案往往无法说服他。\n\n应试教育以大班统一进度和反复操练为核心，认知水平高的孩子很快会察觉其中的低级重复；一旦觉得每天只是被大人用抄写和重复计算来定义自己、配不上自己的思考水平，就会迅速丧失学习兴趣。\n\n而自我人格早熟、已经有了独立人生课题的孩子，更难以被“为了考高分”“为了十年后的好前途”这类遥远口号打动。",
        "他拒绝的不是成长本身，而是配不上自己认知与自我课题的低级重复；先回应“为什么学”，动力才会重新亮起来。",
    ),
}


# Parent single-result tie-breaker priority when confidence has no significant gap:
# 注意力障碍 -> 迁移性障碍 -> 早慧 -> 2E -> 规则依赖 -> 语言性学习障碍
PARENT_PRIORITY = (A, B, G, E, S, R)
PARENT_PRIORITY_RANK = {k: i for i, k in enumerate(PARENT_PRIORITY)}


def _has_support_other(steps, kind, tokens):
    items = (steps.get("support") or {}).get(kind) or ()
    return any(tok in (item.get("other") or ()) for item in items for tok in tokens)


def type_confidence(kind, result, record=None):
    """Return objective evidence confidence tier for a kept type.

    3 = explicit clinical/medical diagnosis or verified original WISC/report evidence
    2 = strong multi-signal behavioral pattern, verified artwork, manual WISC, or default 早慧
    1 = indirect contrast or single-cue behavioral inference
    """
    steps = (result or {}).get("steps") or {}
    answers = (record or {}).get("answers") or {}
    scores = answers.get("scores") or {}
    verified = (record or {}).get("verifiedReports") or ()
    report_flags = set((result or {}).get("report") or ())
    for rep in verified:
        report_flags.update(rep.get("flags") or ())
    diagnoses = set(answers.get("diagnoses") or ())

    if kind == A:
        att = steps.get("attention")
        if (
            att in ("diagnosis", "report")
            or answers.get("attention") == "明确诊断"
            or "ADHD" in diagnoses
            or ADHD_DX in report_flags
            or _has_support_other(steps, A, ("attentionDiagnosis", "attentionProblem"))
        ):
            return 3
        if record is None or not scores:
            return 2
        focus_hi = max(
            (v for k in ("focus", "focusLife") if isinstance((v := scores.get(k)), (int, float))),
            default=0,
        )
        is_four = answers.get("scale") in ("four-v1", "four-v2")
        if (is_four and focus_hi >= 3) or (not is_four and focus_hi >= 6):
            return 2
        return 1

    if kind == S:
        sp = steps.get("spectrum")
        if (
            sp in ("report", "parent")
            or "谱系/ASD" in diagnoses
            or FLAGS[1] in report_flags
            or _has_support_other(steps, S, ("report", "diagnoses"))
        ):
            return 3
        if sp in ("art", "game", "interaction") or (result or {}).get("art"):
            return 2
        if sp in ("contrast", "legacy_pattern"):
            return 1
        return 2

    if kind == E:
        if (
            steps.get("ability") == "verified"
            or _has_support_other(steps, E, ("verified", "report", "extracted"))
            or any(
                len(rep.get("indices") or {}) >= 2
                and max((rep.get("indices") or {}).values()) - min((rep.get("indices") or {}).values()) >= 20
                for rep in verified
            )
        ):
            return 3
        return 2

    if kind == B:
        if (
            steps.get("ability") == "verified"
            or _has_support_other(steps, B, ("verified", "report", "extracted"))
            or any(
                wisc_complete(rep.get("indices") or {})
                and max((rep.get("indices") or {}).values()) < 100
                and sum((rep.get("indices") or {}).values()) / len(rep["indices"]) < 90
                for rep in verified
            )
            or BORDERLINE_DX in report_flags
            or DELAY_DX in report_flags
            or "发育迟缓" in diagnoses
        ):
            return 3
        return 2

    if kind == R:
        rd = steps.get("reading")
        if (
            rd == "writing_report"
            or FLAGS[2] in report_flags
            or _has_support_other(steps, R, ("writing_report",))
        ):
            return 3
        if rd in ("pattern", "parent"):
            return 2
        if rd in ("choices", "paired_options_and_model"):
            return 1
        return 2

    if kind == G:
        return 2

    return 1


def order_types_for_display(result, record=None):
    """Order kept types so the single parent-shown primary type is ALWAYS first.

    When multiple types match:
    1. If confidence tiers differ (significant difference), put the higher-confidence type first.
    2. Otherwise break ties strictly by PARENT_PRIORITY:
       注意力障碍 -> 迁移性障碍 -> 早慧 -> 2E -> 规则依赖 -> 语言性学习障碍.
    """
    types = list(dict.fromkeys((result or {}).get("types") or ()))
    if len(types) <= 1:
        return types
    primary = min(
        types,
        key=lambda t: (
            -type_confidence(t, result, record),
            PARENT_PRIORITY_RANK.get(t, 99),
        ),
    )
    return [primary] + [t for t in types if t != primary]


PARENT_CTA_ID = "ROLE:CTA"
PARENT_CTA_DEFAULT = "针对此类孩子特点的高收益学习方法，已为您整理好，请找班主任获取。"

ROLE_EDIT_ORIGINALS = {
    **{
        f"ROLE:{kind}": f"{story}\n\n{practice}"
        for kind, (_name, _scene, _theme, story, practice) in ROLES.items()
    },
    PARENT_CTA_ID: PARENT_CTA_DEFAULT,
}


def parent_cta(overrides=None):
    """Return (text, edited) for the parent-side bottom guidance CTA."""
    if overrides and PARENT_CTA_ID in overrides:
        val = str(overrides[PARENT_CTA_ID]).strip()
        if val:
            return val, True
    return PARENT_CTA_DEFAULT, False


def _split_role_copy(kind, overrides=None):
    key = f"ROLE:{kind}"
    if not overrides or key not in overrides:
        return ROLES[kind][3], ROLES[kind][4], False
    parts = [p.strip() for p in re.split(r"\n\s*\n+", overrides[key].strip()) if p.strip()]
    if not parts:
        return ROLES[kind][3], ROLES[kind][4], False
    if len(parts) == 1:
        return parts[0], "", True
    return "\n\n".join(parts[:-1]), parts[-1], True


def parent_cards(result, record=None, overrides=None):
    """Parent side always displays at most ONE primary result card."""
    ordered = order_types_for_display(result, record)
    return cards(ordered[:1], overrides=overrides)


def parent_names(result, record=None):
    """Parent side always displays at most ONE primary result name."""
    ordered = order_types_for_display(result, record)
    return names(ordered[:1])


def cards(types, overrides=None):
    out = []
    for kind in dict.fromkeys(types):
        if kind not in ROLES:
            continue
        name, scene, theme, _, _ = ROLES[kind]
        story, practice, _ = _split_role_copy(kind, overrides)
        out.append(dict(name=name, scene=scene, theme=theme, story=story, practice=practice))
    return out


def names(types):
    return [c["name"] for c in cards(types)]


# Teacher-only reading guide to the current four-level questionnaire.
CRITERIA = {
    A: [
        "先看任务中的注意力。学习或生活中容易分心、难以持续专注，选到经常或严重，就有这条线索。两个场景一起勾选也只算一道题。",
        "家长在 ADHD 评估中选“明确诊断”与已核报告中的明确诊断同等处理（其他诊断多选仅含谱系/ASD、冲动多动、发育迟缓、对立违抗；冲动多动和对立违抗不参与分型）。注意力困难和明确 ADHD 诊断分别记录，两者都能提供这条线索。若最近评估或已核报告明确排除，优先按排除处理。启动慢、难收尾或偶尔走神，单独都不够。",
    ],
    S: [
        "先看家长是否勾选谱系/ASD，或已核报告是否明确记载谱系。再看作品。部件连接、层次或空间关系体现结构复杂度，局部纹理和细小变化体现细节丰富度。任一项达到 8 分，就有这条线索。手工反复画、贴、串、编或拼出的图案也算细节丰富。仅有相同的连接件不算图案。",
        "有明确的注意力问题或 ADHD 诊断时，再找一条反差。做喜欢的事能长时间专注，反复检查或重做到难以停止，或已明确书写没有困难，满足其中之一即可。",
        "不参加不喜欢的游戏是强线索。还需看是否坚持原样、难以遵守校规、难以转换话题，或既能专注又反复投入。",
        "另一条路径从话题转换困难开始。再看三组表现中是否至少有两组符合。第一组是接话困难或对方换题后仍接着讲。第二组是坚持原样，同时会纠正别人、难守校规或反复做。第三组是专注且反复投入。",
    ],
    E: [
        "有韦氏分项时，在同一份报告中用最高主指数减最低主指数。相差 20 分及以上，说明不同能力之间有明显落差，后端标签会直接标出最高项与最低项。多份指数互相冲突时分开核实。",
        "没有分项时，先找理解和成绩的反差。能理解应用题，但数学低于 70 分，或没有稳定成绩且小测只做完一半。也看是否喜欢逻辑推理，却在应用题理解上吃力，或表达和听后处理都吃力。",
        "还可以从优势看执行。至少一科达到 90 分或喜欢逻辑推理，同时书写、读题、学习分心、遗忘中至少两项有困难，且包含读题或书写。执行项第二高值还需比计算、表达、听后处理的中位数高至少一档。后端标签会自动标出具体的强项与弱项组合。",
    ],
    B: [
        "发育迟缓只作辅助，仍需满足能力条件。有韦氏报告时，需要同一版的完整主指数，均分低于 90，且最高一项也低于 100。只填最高和最低两项无法判断整体水平。",
        "没有指数时，看计算、概念、应用题、表达、听后处理和遗忘是否都吃力，遗忘不能仅指丢东西。还需读题或书写有困难，逻辑兴趣较少，语文和数学均低于 70 分。缺数学成绩时可看小测是否只做完一半。",
    ],
    R: [
        "先找已核报告中的书写障碍结论。问卷里，读题和书写两项都经常遇到困难，也支持这个方向。",
        "如果困难集中在一项，就细看勾选的表现。读题有困难并勾选至少两种表现，或书写有困难且同时出现字迹难辨、影响做题，也符合。",
    ],
    G: [
        "不再要求智商报告或高分成绩评估。在已作答量表且未出现多份韦氏指数冲突的前提下，只要未命中注意力障碍、规则依赖、2E（双重特殊）、迁移性障碍、语言性学习障碍中的任何一项，即归入早慧。",
        "早慧仅作为未命中上述五类方向时的默认归类，不会覆盖任何已命中的方向；只要达到上述任一学习障碍方向的条件，优先按对应方向列出。",
    ],
}


def guide(votes=None, overrides=None):
    from speech_gen import type_script_view

    cta_text, cta_edited = parent_cta(overrides)
    out = []
    for kind in ROLES:
        card = cards([kind], overrides=overrides)[0]
        edit_id = f"ROLE:{kind}"
        out.append(
            dict(
                card,
                type=kind,
                roleEditId=edit_id,
                roleEdited=bool(overrides and edit_id in overrides),
                parentCta=cta_text,
                parentCtaEditId=PARENT_CTA_ID,
                parentCtaEdited=cta_edited,
                criteria=CRITERIA[kind],
                script=type_script_view([kind], votes=votes, overrides=overrides)[0],
            )
        )
    return out
