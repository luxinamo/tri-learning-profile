"""Find evidence in the agreed order. Never consult a previous group or a target."""

from patterns import effective, EXEC, MEMORY, ORDER, differences, joint, select
from rules import CURRENT, TASKS, FLAGS, NAMES, A, B, E, G, R, S, analysis_fields, grade, need, quiz_level, labels_for
from strategy import LEGACY, complete, index_signals, manual_pair, model_types, report_fields

_EXEC_LABELS = {"write": "书写", "read": "读题", "focus": "专注", "forget": "记忆"}
_SUB_FALLBACK_PAIR = {
    "偏爱逻辑推理，理解文字或组织语言较吃力": ("逻辑推理", "文字与语言"),
    "应用题理解较顺，课堂小测只做完一半左右": ("应用题理解", "课堂小测"),
    "应用题理解顺畅，卷面成绩较低": ("应用题理解", "数学成绩"),
    "理解和执行有落差": ("理解", "执行输出"),
}


def _make_twice_pair(strong, weak, detail=""):
    out = {"strong": strong, "weak": weak, "label": f"{strong}强 / {weak}弱"}
    if detail:
        out["detail"] = detail
    return out


def _wisc_twice_pair(ix):
    if not isinstance(ix, dict) or len(ix) < 2:
        return None
    hi_val = max(ix.values())
    lo_val = min(ix.values())
    gap = hi_val - lo_val
    if gap < 20:
        return None
    hi_names = "、".join(k for k, v in ix.items() if v == hi_val)
    lo_names = "、".join(k for k, v in ix.items() if v == lo_val)
    return _make_twice_pair(
        hi_names,
        lo_names,
        f"{hi_names} {hi_val} · {lo_names} {lo_val}（相差 {gap} 分）",
    )


def _scale_twice_pair(grades, scores, values, patterns, old, *, four, legacy, quiz_half):
    def hi(k, n=7):
        v = scores.get(k)
        return v is not None and v >= (3 if four else n)

    def lo(k, n=3):
        v = scores.get(k)
        return v is not None and v <= (2 if four else n)

    logic = hi("logic", 8) or old.get("logic", False)
    strong_flag = logic or (bool(grades) and max(grades) == 3) or old.get("strength", False)
    semantic = logic and (hi("word") or (hi("express") and hi("listen")))
    low_math = (bool(grades) and 0 <= grades[0] <= 1) or quiz_half
    oral = lo("word") and low_math
    uneven = bool(patterns.get("uneven"))
    heavy = bool(patterns.get("heavy"))

    if semantic:
        if hi("word") and hi("express") and hi("listen"):
            weak = "文字与听说理解"
        elif hi("word"):
            weak = "文字理解"
        else:
            weak = "听说表达"
        return _make_twice_pair("逻辑推理", weak)
    if oral:
        return _make_twice_pair("应用题理解", "课堂小测" if quiz_half else "数学成绩")
    if strong_flag and (uneven or (legacy is not None and heavy)):
        has_math = len(grades) >= 1 and grades[0] == 3
        has_chi = len(grades) >= 2 and grades[1] == 3
        if has_math and has_chi:
            strong = "语数与逻辑" if logic else "语数成绩"
        elif has_math:
            strong = "数学与逻辑" if logic else "数学成绩"
        elif has_chi:
            strong = "语文与逻辑" if logic else "语文成绩"
        elif logic:
            strong = "逻辑推理"
        else:
            strong = "强项表现"
        if uneven:
            output = ("write", "read", "focus", "forget")
            highs = [k for k in output if hi(k)]
            highs.sort(key=lambda k: (-(values.get(k) or 0), output.index(k)))
            top = highs[:2]
            if set(top) == {"write", "read"}:
                weak = "读写"
            elif len(top) == 2:
                weak = f"{_EXEC_LABELS[top[0]]}与{_EXEC_LABELS[top[1]]}"
            elif len(top) == 1:
                weak = _EXEC_LABELS[top[0]]
            else:
                weak = "执行输出"
        else:
            weak = "读写与执行" if (hi("write") or hi("read")) else "多项执行"
        return _make_twice_pair(strong, weak)
    return None


def resolve_twice_pair(record):
    """Return the two contrasting dimensions for a 2E record (live or historical)."""
    if not isinstance(record, dict):
        return None
    result = record.get("result") or {}
    if E not in (result.get("types") or ()):
        return None
    stored = result.get("twicePair")
    if isinstance(stored, dict) and stored.get("strong") and stored.get("weak"):
        return stored
    raw_answers = record.get("answers")
    reports = record.get("verifiedReports") or ()
    if isinstance(raw_answers, dict):
        try:
            _, blocks = report_fields(reports)
            if len(blocks) == 1:
                pair = _wisc_twice_pair(blocks[0])
                if pair:
                    return pair
            elif not blocks:
                manual = manual_pair(raw_answers)
                if manual:
                    pair = _wisc_twice_pair(manual)
                    if pair:
                        return pair
            if not blocks:
                form = (
                    analysis_fields(raw_answers)
                    if raw_answers.get("scale") == "four-v2"
                    and isinstance(raw_answers.get("scores"), dict)
                    and set(CURRENT) <= set(raw_answers["scores"])
                    else raw_answers
                )
                scores = form.get("scores") or {}
                joined = raw_answers.get("scale") == "four-v2"
                four = joined or raw_answers.get("scale") == "four-v1"
                values = effective(scores) if four else scores
                diff = differences(values, joined=joined)
                patterns = joint(values, diff, four=four)
                grades = [
                    grade(form, k) if k in form else -1 for k in ("math", "chinese")
                ]
                quiz_half = quiz_level(form) == "一半" if "math" in form else False
                pair = _scale_twice_pair(
                    grades,
                    scores,
                    values,
                    patterns,
                    {},
                    four=four,
                    legacy=None,
                    quiz_half=quiz_half,
                )
                if pair:
                    return pair
        except Exception:
            pass
    sub = (result.get("sub") or "").strip()
    if sub in _SUB_FALLBACK_PAIR:
        return _make_twice_pair(*_SUB_FALLBACK_PAIR[sub])
    return None


def artwork_signals(page):
    """One qualifying observation suffices. Keep each witness tied to its page."""
    if page.get("valid") is not True:
        return []
    signals = [
        (name, score)
        for key, name in (("complexity", "结构复杂"), ("detail", "细节丰富"))
        if type(score := page.get(key)) is int and 8 <= score <= 10
    ]
    if "重复单元" in page.get("features", []):
        signals.append(("重复图案", None))
    return signals


class Evidence:
    def __init__(self, form, reports, works, legacy, model):
        self.d = form
        self.s = form["scores"]
        self.choices = form.get("detail", {})
        self.grades = [grade(form, k) for k in ("math", "chinese")]
        if legacy is not None:
            need(
                isinstance(legacy, dict)
                and set(legacy) <= LEGACY
                and all(type(x) is bool for x in legacy.values()),
                "请核对旧表选项",
            )
        self.legacy = legacy
        self.old = legacy or {}
        self.flags, self.blocks = report_fields(reports)
        self.notes = []
        self.support = {label: [] for label in ORDER}
        self.works = works
        self.art = False
        self.sub = ""
        self.twice_pair = None
        self.source = "scale"
        if self.blocks:
            self.source = "verified" if len(self.blocks) == 1 else "conflict"
        elif manual := manual_pair(form):
            self.source = "manual"
            self.blocks = [manual]
        elif form.get("low") or form.get("high"):
            self.notes.append(
                "不是同一版本的韦氏主指数（家长手填的最高/最低项无法配对，本次未纳入自动判断）。"
            )
        self.joined = form.get("scale") == "four-v2"
        self.four = self.joined or form.get("scale") == "four-v1"
        self.unit = " 档" if self.four else " 分"
        self.values = effective(self.s) if self.four else self.s
        self.diff = differences(self.values, joined=self.joined)
        self.patterns = joint(self.values, self.diff, four=self.four)
        spans = [[min(x.values()), max(x.values())] for x in self.blocks]
        self.audit = dict(
            ability=self.source,
            ranges=spans,
            delta=[h - l for l, h in spans],
            gap=list(self.diff.values()),
            joint=self.patterns,
        )
        self.soft = [0] * 6
        if model is not None:
            self.check_model(model)

    def check_model(self, model):
        try:
            model_types(model)
        except ValueError:
            self.audit["model"] = {"invalid": True}
            return
        same = model["delta"] == self.audit["delta"]
        self.audit["model"] = {"deltaMatch": same, "signals": model["v"]}
        # Old four-level snapshots can contain votes. Keep the audit only.
        if same and not self.four:
            self.soft = model["v"]

    def high(self, k, n=7):
        return self.s[k] is not None and self.s[k] >= (3 if self.four else n)

    def low(self, k, n=3):
        return self.s[k] is not None and self.s[k] <= (2 if self.four else n)

    def has(self, k, value):
        return value in self.choices.get(k, [])

    def cite(self, label, rule, items=(), options=(), other=()):
        # A witness must exist in this student's own answers. Unselected paths
        # and values read only for the purpose of ruling something out do not count.
        scores = [k for k in items if self.s[k] is not None]
        chosen = [[k, opt] for k, opt in options if self.has(k, opt)]
        self.support[label].append(
            {"rule": rule, "items": scores, "options": chosen, "other": list(other)}
        )

    def describe(self, *keys):
        if self.four:
            labels = ("没有", "偶尔", "经常", "严重")
            return "、".join(
                f"{NAMES[k]}选了“{(labels_for(k) if self.joined else labels)[self.s[k] - 1]}”"
                for k in keys
                if self.s[k] is not None
            )
        return "、".join(
            f"{NAMES[k]} {self.s[k]} 分" for k in keys if self.s[k] is not None
        )

    def attention(self):
        observed = [self.s[k] for k in ("focus", "focusLife") if self.s[k] is not None]
        self.no_attention = bool(
            self.old.get("no_attention") or observed and max(observed) <= 2
        )
        if FLAGS[0] in self.flags or self.d.get("attention") == "明确排除":
            self.audit["attention"] = "excluded"
            return False, "材料或家长填写的评估结论明确排除 ADHD。"
        if self.no_attention:
            self.audit["attention"] = "no_difficulty"
            return False, "他评未见明显分心。"
        if not any(v is not None for v in self.s.values()):
            self.audit["attention"] = "missing"
            return False, "没有可用的他评分数。"
        self.audit["attention"] = "candidate"
        facts = self.describe("focus", "focusLife")
        foc = [k for k in ("focus", "focusLife") if self.high(k, 3)]
        self.cite(A, "他评分心" if foc else "默认候选", foc)
        if self.patterns["distraction"]:
            self.cite(
                A, "分心与遗忘共同高于听说", ("focus", "forget", "express", "listen")
            )
            facts += (
                f"，分心和遗忘均比表达、听后处理至少高 {self.diff[MEMORY]}{self.unit}"
            )
        if self.high("start") and self.high("startLife"):
            self.cite(A, "跨情境启动", ("start", "startLife"))
            facts += "，学习与生活都较难开始"
        if self.high("finish") and self.high("finishLife"):
            self.cite(A, "跨情境收尾", ("finish", "finishLife"))
            facts += "，学习与生活都较难收尾"
        return True, (
            facts + "。" if observed else "未填分心项，按默认顺序暂列，需补问。"
        )

    def ability(self):
        hi, lo = self.high, self.low
        logic = hi("logic", 8) or self.old.get("logic", False)
        strong = logic or max(self.grades) == 3 or self.old.get("strength", False)
        self.audit["strength"] = strong
        semantic = logic and (hi("word") or hi("express") and hi("listen"))
        quiz_half = quiz_level(self.d) == "一半"
        low_math = 0 <= self.grades[0] <= 1 or quiz_half
        oral = lo("word") and low_math
        uneven = self.patterns["uneven"]
        if semantic:
            self.sub = "偏爱逻辑推理，理解文字或组织语言较吃力"
        elif oral and quiz_half:
            self.sub = "应用题理解较顺，课堂小测只做完一半左右"
        elif oral:
            self.sub = "应用题理解顺畅，卷面成绩较低"
        elif uneven:
            self.sub = "理解和执行有落差"
        elif logic:
            self.sub = "偏爱规律与逻辑推理"
        else:
            self.sub = "分项表现不均衡"
        if self.source == "conflict":
            msg = "不是可合并的同一套韦氏分数（多份报告数值不一致，请先核实版本和日期）。"
            self.notes.append(msg)
            return (False, msg), (False, "不跨报告拼接主指数。")
        if self.blocks:
            ix = self.blocks[0]
            high, low = max(ix.values()), min(ix.values())
            gap = self.audit["delta"][0]
            valid = complete(ix)
            source = "家长手填" if self.source == "manual" else "已确认的韦氏主指数"
            e = (
                f"{source}最高 {high} 分，最低 {low} 分，相差 {gap} 分。"
                if len(ix) >= 2
                else "只核到一项主指数，不能比较。"
            )
            if valid:
                b = f"{len(ix)} 项主指数齐全，最高 {high} 分，平均 {sum(ix.values()) / len(ix):g} 分。"
            else:
                b = "不是完整的韦氏主指数报告（缺少部分分项，无法据此判断是否属于迁移性障碍）。"
                self.notes.append(b)
            if self.source == "manual":
                self.notes.append("不是核对过的韦氏原件（最高/最低分来自家长手填，建议结合原报告确认）。")
            self.cite(E, "同份韦氏差值", other=[self.source])
            self.cite(B, "全部主指数", other=[self.source])
            twice, borderline = index_signals(ix)
            if twice:
                self.twice_pair = _wisc_twice_pair(ix)
                if self.twice_pair and self.sub == "分项表现不均衡":
                    self.sub = f"{self.twice_pair['strong']}强，{self.twice_pair['weak']}弱"
            return (twice, e), (borderline, b)
        material_only = bool(self.choices.get("forget")) and not self.has(
            "forget", "常忘记所学"
        )
        heavy = self.patterns["heavy"] and not material_only
        if self.legacy is not None:
            broad = (
                heavy
                and not strong
                and self.old.get("strengths_answered", False)
                and 0 <= max(self.grades) < 3
            )
        else:
            broad = (
                not material_only
                and all(
                    hi(k)
                    for k in ("calc", "concept", "word", "express", "listen", "forget")
                )
                and (hi("read") or hi("write"))
                and lo("logic", 4)
                and low_math
                and 0 <= self.grades[1] <= 1
            )
        e = semantic or oral or strong and (uneven or self.legacy is not None and heavy)
        if e:
            self.twice_pair = _scale_twice_pair(
                self.grades,
                self.s,
                self.values,
                self.patterns,
                self.old,
                four=self.four,
                legacy=self.legacy,
                quiz_half=quiz_half,
            )
        if semantic:
            self.cite(
                E,
                "推理兴趣与语义反差",
                ["logic"] + (["word"] if hi("word") else ["express", "listen"]),
            )
            reason = self.describe("logic", "word", "express", "listen") + "。"
        elif oral:
            self.cite(
                E,
                "应用题理解与小测完成量反差"
                if quiz_half
                else "应用题理解与数学成绩反差",
                ["word"],
                other=["quiz" if quiz_half else "math"],
            )
            level = (
                "没有稳定数学成绩，数学课堂小测通常做完一半左右"
                if quiz_half
                else "数学成绩低于 70 分"
            )
            reason = f"{self.describe('word')}，{level}。"
        elif e:
            assets = [k for k, n in zip(("math", "chinese"), self.grades) if n == 3]
            keys = ["logic"] if hi("logic", 8) else []
            if uneven:
                output = ("write", "read", "focus", "forget")
                core = ("calc", "express", "listen")
                upper = sorted(self.values[k] for k in output)[-2]
                lower = sorted(self.values[k] for k in core)[1]
                keys.extend(
                    k
                    for k in output
                    if self.values[k] >= upper or k in ("read", "write") and hi(k)
                )
                keys.extend(k for k in core if self.values[k] <= lower)
            else:
                keys.extend(["calc", "write", "express", "listen", "forget"])
            self.cite(
                E,
                "执行与理解的四个交叉差" if uneven else "原表强项伴多项困难",
                keys,
                other=assets,
            )
            asset = (
                "数学或语文达到 90 分档"
                if max(self.grades) == 3
                else "有逻辑兴趣或家长指出的强项"
            )
            reason = asset + (
                f"，两项执行困难比两项理解困难至少高 {self.diff[EXEC]}{self.unit}。"
                if uneven
                else "，同时多项学习任务吃力。"
            )
        else:
            reason = "还未同时看到明确强项和明显落差。"
        b = (
            "多项理解、表达和记忆任务都吃力，未见明确强项。"
            if broad
            else "各方面都困难且缺少强项的证据不足。"
        )
        if broad:
            keys = ["calc", "express", "listen", "forget"]
            if self.legacy is None:
                keys += ["concept", "word", "logic"] + [
                    k for k in ("write", "read") if hi(k)
                ]
            elif hi("write"):
                keys.append("write")
            self.cite(
                B,
                "多领域困难且无强项",
                keys,
                [("forget", "常忘记所学")],
                ["quiz" if quiz_half else "math", "chinese"],
            )
            if quiz_half:
                b += "数学没有稳定成绩，小测通常做完一半左右。"
        return (e, reason), (broad, b)

    art_missing = "不是明确的规则依赖作品特征（上传作品暂未见明显结构复杂或细节丰富）。"

    def artwork_evidence(self):
        hits = [
            {"location": w.get("location", ""), "scores": dict(signals)}
            for w in self.works
            if (signals := artwork_signals(w))
        ]
        if not hits:
            return None
        self.audit["artPages"] = hits
        first = hits[0]
        scores = "、".join(
            k if v is None else f"{k} {v} 分" for k, v in first["scores"].items()
        )
        label = first["location"] or "作品"
        return "作品结构复杂或细节丰富", f"{label}可见{scores}。", ["art"]

    def spectrum(self):
        hi, lo = self.high, self.low
        peer = hi("topic") and (
            lo("talk", 4)
            or lo("negotiate", 4)
            or self.has("topic", "别人换话题后仍接着讲")
        )
        fixed = hi("rigid") and (
            hi("school") or hi("repeat") or self.has("rigid", "反复纠正别人")
        )
        repeated = hi("absorb", 8) and hi("repeat", 8)
        # Strong game-selection evidence still needs an independent observation.
        game_witness = [k for k in ("rigid", "school", "topic") if hi(k)]
        if repeated:
            game_witness.extend(["absorb", "repeat"])
        game = hi("refuse") and bool(game_witness)
        art = self.artwork_evidence()
        self.art = self.audit["art"] = bool(art)
        clues = []
        if FLAGS[1] in self.flags:
            self.cite(S, "已确认的谱系结论", other=["report"])
            clues.append(("report", "已确认的报告明确记载谱系结论。"))
        elif "谱系/ASD" in self.d.get("diagnoses", ()):
            self.cite(S, "家长填写谱系/ASD", other=["diagnoses"])
            clues.append(("parent", "家长在已有诊断中选择了谱系/ASD。"))
        if art:
            rule, reason, sources = art
            self.cite(S, rule, other=sources)
            clues.append(("art", reason))
        elif self.works:
            self.notes.append(self.art_missing)
        if game:
            keys = ["refuse", *game_witness]
            self.cite(S, "拒绝不喜欢的游戏并有独立表现", keys)
            clues.append(
                (
                    "game",
                    "不愿参加不喜欢的同伴游戏，另有"
                    + self.describe(*game_witness)
                    + "。",
                )
            )
        if (peer and (fixed or repeated)) or (fixed and repeated and hi("topic")):
            keys = []
            opts = []
            if peer:
                keys = ["topic"] + [k for k in ("talk", "negotiate") if lo(k, 4)]
                opts.append(("topic", "别人换话题后仍接着讲"))
            if fixed:
                keys += ["rigid"] + [k for k in ("school", "repeat") if hi(k)]
                opts.append(("rigid", "反复纠正别人"))
            if repeated:
                keys += ["repeat", "absorb"]
            if fixed and repeated and hi("topic"):
                keys.append("topic")
            self.cite(S, "互动与刻板重复", list(dict.fromkeys(keys)), opts)
            clues.append(
                (
                    "interaction",
                    self.describe(*dict.fromkeys(keys)) + "。",
                )
            )
        if self.legacy is not None and self.patterns["old_social"]:
            self.cite(
                S,
                "原表情绪表达组合",
                ["mood", "express", "read"]
                + (
                    ["calc"]
                    if lo("calc", 4)
                    else [k for k in ("write", "forget") if hi(k, 6)]
                ),
            )
            clues.append(
                ("legacy_pattern", "旧表情绪、表达与漏读符合原组合，需核同伴互动。")
            )
        self.audit["spectrum"] = clues[0][0] if clues else ""
        return bool(clues), "".join(
            t for _, t in clues
        ) or "尚无明确报告，也未见互动与刻板重复的组合或符合条件的作品。"

    def literacy(self):
        hi, lo = self.high, self.low
        if FLAGS[2] in self.flags:
            key, txt = "writing_report", "已确认的报告明确记载书写障碍。"
        elif self.old.get("reading"):
            key, txt = "parent", "家长在原问卷中具体说明了读写困难。"
        elif self.patterns["literacy"]:
            key, txt = (
                "pattern",
                self.describe("write", "read", "express", "listen") + "。",
            )
        elif (
            hi("write", 8)
            and self.has("write", "影响做题")
            and self.has("write", "字迹难辨")
        ) or (hi("read", 8) and len(self.choices.get("read", [])) >= 2):
            key, txt = (
                "choices",
                "家长勾选了"
                + "、".join(
                    self.choices.get("read", []) + self.choices.get("write", [])
                )
                + "。",
            )
        elif (
            self.soft[4]
            and hi("read", 5)
            and hi("write", 5)
            and self.has("read", "漏读")
            and self.has("write", "影响做题")
            and (lo("express", 4) or lo("listen", 4))
        ):
            key, txt = (
                "paired_options_and_model",
                "家长同时勾选漏读和书写影响做题，听说有相对轻松的一项，模型复核一致。",
            )
        else:
            key, txt = "", "当前证据不足以单列读写困难。"
        if key == "pattern":
            keys = ["write", "read"]
            if not (hi("read", 8) and hi("write", 8)):
                keys += ["express", "listen"]
            self.cite(R, "读写联合分差", keys)
            txt = self.describe(*keys) + "。"
        elif key == "choices":
            if (
                hi("write", 8)
                and self.has("write", "影响做题")
                and self.has("write", "字迹难辨")
            ):
                self.cite(
                    R,
                    "书写困难的具体表现",
                    ["write"],
                    [("write", "影响做题"), ("write", "字迹难辨")],
                )
            if hi("read", 8) and len(self.choices.get("read", [])) >= 2:
                self.cite(
                    R,
                    "读题困难的具体表现",
                    ["read"],
                    [("read", x) for x in self.choices["read"]],
                )
            txt = (
                "家长勾选了"
                + "、".join(x[1] for item in self.support[R] for x in item["options"])
                + "。"
            )
        elif key == "paired_options_and_model":
            self.cite(
                R,
                "读写两项表现与模型核对",
                ["read", "write"] + [k for k in ("express", "listen") if lo(k, 4)],
                [("read", "漏读"), ("write", "影响做题")],
                ["model"],
            )
        elif key:
            self.cite(R, "报告或家长明确反馈", other=[key])
        self.audit["reading"] = key
        return bool(key), txt

    def gift(self, others):
        weak = [
            k
            for k in self.s
            if k not in ("logic", "talk", "negotiate", "absorb", "repeat", "refuse")
        ]
        self.weak = weak
        small = (
            all(self.low(k) for k in weak)
            and self.high("talk", 6)
            and (self.joined or self.high("negotiate", 6))
        )
        if self.legacy is not None:
            from patterns import NINE

            small = all(self.low(k) for k in NINE)
        ok = (
            self.grades == [3, 3]
            and self.no_attention
            and small
            and not any(others)
            and self.source != "conflict"
        )
        if ok:
            self.cite(
                G,
                "两科高分且未见明显困难",
                weak + (["talk"] if self.joined else ["talk", "negotiate"])
                if self.legacy is None
                else NINE,
                other=["math", "chinese"],
            )
        return ok, (
            "两科均在 90 分档，学习与日常困难较少。"
            if ok
            else "未同时满足两科高分、各项困难轻且没有其他方向的条件。"
        )

    version = "2026.12.17.2"
    resolve = staticmethod(select)

    def decide(self):
        # The order is executable. No candidate can terminate the following searches.
        tests = [self.attention(), *self.ability(), self.spectrum(), self.literacy()]
        tests.append(self.gift([v for v, _ in tests]))
        bits = [int(x) for x, _ in tests]
        tags = self.resolve(bits)
        self.audit["signals"] = bits
        self.audit["support"] = {k: self.support[k] for k in tags}
        if "signals" in self.audit.get("model", {}):
            self.audit["model"]["disagree"] = [
                label
                for label, x, y in zip(ORDER, self.audit["model"]["signals"], bits)
                if x != y
            ]
        checks = [
            dict(name=k, matched=bool(x), kept=k in tags, reason=reason)
            for k, (x, reason) in zip(ORDER, tests, strict=True)
        ]
        self.audit["checks"] = checks
        trace = [
            next(row["reason"] for row in checks if row["name"] == k) for k in tags
        ]
        if E in tags:
            trace.insert(tags.index(E) + 1, self.sub + "。")
        if not tags:
            trace.append("这次资料还不足以确定方向。可以先补充一项具体任务的表现。")
        if self.has("calc", "前面算得好，后面正确率大幅下降"):
            trace.append("把同样难度的计算分成两段，看看休息后正确率有没有恢复。")
        if self.has("forget", "遗失物品") and not self.has("forget", "常忘记所学"):
            self.notes.append("不是明确的学习记忆问题（家长只勾了容易丢东西，未勾“常忘记所学”）。")
        missing = sum(v is None for v in self.s.values()) if not self.joined else sum(
            self.s[k] is None and (k not in TASKS or self.s[k + "Life"] is None)
            for k in CURRENT
        )
        if missing >= 8:
            self.notes.append("不是完整的观察记录（问卷里有多项表现选了“不清楚”，建议先跟家长补充了解）。")
        if (self.high("focus") or self.high("focusLife")) and A not in tags:
            self.notes.append("不是明确的注意力障碍（虽有分心表现，但以当前所列分型为主）。")
        ordered = sorted(
            [k for k in self.weak if self.high(k, 5)], key=lambda k: -self.s[k]
        )
        facts = []
        shown = set()
        for k in ordered:
            key = k.removesuffix("Life") if self.joined else k
            if key in shown:
                continue
            shown.add(key)
            keys = [k]
            if self.joined and key in TASKS:
                keys = [x for x in (key, key + "Life") if x in ordered]
            label = self.describe(*keys)
            if self.choices.get(k):
                label += "（" + "、".join(self.choices[k]) + "）"
            facts.append(label)
            if len(facts) == 4:
                break
        out = dict(
            types=tags,
            sub=self.sub if E in tags else "",
            evidence=trace,
            flags=self.notes,
            patterns=self.diff,
            facts=facts,
            report=sorted(self.flags),
            art=self.art,
            grades=self.grades,
            version=self.version,
            steps=self.audit,
        )
        if E in tags and self.twice_pair:
            out["twicePair"] = self.twice_pair
        return out
