"""Four-level assessment and local replay of the project's December 18 teaching rules. No labels as inputs."""

from dataclasses import dataclass
from evidence import Evidence
from rules import (
    ADHD_DX,
    DELAY_DX,
    BORDERLINE_DX,
    stated_diagnoses,
    ATTENTION_PROBLEM,
    INTEREST_FOCUS,
    COMPULSION,
    FLAGS,
    A,
    E,
    B,
    S,
    R,
    G,
    validate,
    analysis_fields,
    CONTEXTS,
    CURRENT,
    NAMES,
    labels_for,
    TASKS,
)
from strategy import complete


@dataclass(frozen=True)
class Observations:
    # Explicitly confirmed outside the original form. Do not infer from silence.
    diagnosed: bool = False
    sustained: bool = False
    compulsion: bool = False
    writing_clear: bool = False

    def __post_init__(self):
        if any(type(v) is not bool for v in vars(self).values()):
            raise ValueError("补充观察仅接受核实过的开关")


def choose(bits, *, allow_joint=True):
    """A low broad profile takes precedence over a discrepancy within that profile.

    Priority hierarchy:
    - Core tier: 规则依赖 (S) and capability (迁移性障碍 B takes precedence over 2E E; B and E never coexist).
    - Secondary tier: 语言性学习障碍 (R) ranks strictly below 迁移性障碍, 2E, and 规则依赖.
    - Attention tier: 注意力障碍 (A) pairs with 2E when explicit, or stands alone when no higher tier applies.
    - Default tier: 早慧 (G) applies only when none of A, E, B, S, or R is present.
    """
    a, e, b, s, r, g = bits
    capability = B if b else E if e else None
    if s:
        return [S] + ([capability] if capability else [R] if r else [])
    if capability:
        if r:
            return [capability, R]
        return [capability] + ([A] if a and not b and allow_joint else [])
    if r:
        return [R]
    if a:
        return [A]
    return [G] if g else []


def project_archive(source):
    """Read a validated first-edition response using the current 21 questions.

    For a task, a high observation in either context is positive. A missing
    context with a low observation in the other one cannot establish absence.
    Never create a detail that the first edition did not elicit.
    """
    validate(source)
    if source.get("scale") != "four-v1":
        raise ValueError("仅限四档第一版答卷")
    old = source["scores"]
    scores = {k: v for k, v in old.items() if k in CURRENT}
    detail = {
        k: list(v)
        for k, v in source.get("detail", {}).items()
        if k in CURRENT and k not in TASKS
    }
    for k in TASKS:
        pair = [old[k], old[k + "Life"]]
        high = [label for label, n in zip(CONTEXTS, pair, strict=True) if n in (3, 4)]
        if high:
            detail[k] = high
        scores[k] = (
            max(n for n in pair if n is not None) if high or None not in pair else None
        )
    return dict(source, scale="four-v2", scores=scores, detail=detail)


class Review(Evidence):
    version = "2026.12.18.four.1"

    def __init__(
        self,
        answers,
        reports=(),
        works=(),
        *,
        observed=Observations(),
        minimum=3,
        model=None,
        project_v1=False,
    ):
        self.archived_scores = answers["scores"] if project_v1 else None
        if project_v1:
            answers = project_archive(answers)
        else:
            validate(answers)
        if answers.get("scale") == "four-v2":
            self.version = "2026.12.21.four.3" if project_v1 else "2026.12.21.four.6"
            answers = analysis_fields(answers)
        if not isinstance(observed, Observations) or minimum not in (3, 7, None):
            raise ValueError("请核对观察记录和对照条件")
        if len(works) > 1 and not all(w.get("location") for w in works):
            raise ValueError("多页作品须标明各页位置")
        super().__init__(answers, reports, works, None, model)
        self.obs = observed
        self.minimum = minimum
        self.excluded = FLAGS[0] in self.flags or answers["attention"] == "明确排除"
        verified = reports if self.joined else ()
        if any(ADHD_DX in p.get("flags", ()) for p in verified):
            self.flags.add(ADHD_DX)
        stated = stated_diagnoses(answers, verified)
        self.dx = observed.diagnosed or ADHD_DX in stated
        self.delay = bool(stated & {DELAY_DX, BORDERLINE_DX})
        self.report_attention = any(
            ATTENTION_PROBLEM in p.get("observations", ()) for p in verified
        )
        self.report_interest = any(
            INTEREST_FOCUS in p.get("observations", ()) for p in verified
        )
        self.focal = [
            k
            for k in ("focus", "focusLife")
            if minimum is not None and self.high(k, minimum)
        ]
        self.clear = not self.excluded and bool(self.dx or self.focal or self.report_attention)
        self.audit["explicitAttention"] = self.clear

    def describe(self, *keys):
        if self.archived_scores is None:
            return super().describe(*keys)
        # The merged intensity belongs to one question. When the evidence
        # names an individual context, quote the original rating in that context.
        return "、".join(
            f"{NAMES[k]}选了“{labels_for(k)[self.archived_scores[k] - 1]}”"
            for k in keys
            if self.s[k] is not None and self.archived_scores[k] is not None
        )

    def attention(self):
        candidate, why = super().attention()
        if self.four:
            focus = [k for k in ("focus", "focusLife") if self.s[k] is not None]
            self.no_attention = len(focus) == 2 and not self.focal and not self.clear
            if self.excluded:
                return False, why
            if not self.clear:
                self.support[A] = []
                self.audit["attention"] = (
                    "no_difficulty" if self.no_attention else "unknown"
                )
                if len(focus) < 2:
                    return False, "分心观察不完整，已知场景没有明确注意困难。"
                return False, "学习与生活均未见明显分心。"
            if not self.focal:
                self.support[A] = []
                candidate = False
            self.audit["attention"] = (
                "diagnosis" if self.dx else "report" if self.report_attention else "reported"
            )
            if self.report_attention:
                self.cite(A, "报告明确记录注意力困难", other=["attentionProblem"])
                why = "已核报告明确记录注意力困难。" + (why if candidate else "")
                candidate = True
        if self.dx and not self.excluded:
            if ADHD_DX in self.flags or self.obs.diagnosed:
                self.cite(A, "已核明确诊断", other=["attentionDiagnosis"])
                return True, "已核明确 ADHD 诊断。" + (why if candidate else "")
            if self.d.get("attention") == "明确诊断":
                self.cite(A, "家长填写明确 ADHD 评估", other=["attention"])
                return True, "家长在 ADHD 评估中选择了明确诊断。" + (why if candidate else "")
            if "ADHD" in self.d.get("diagnoses", ()):
                self.cite(A, "家长填写 ADHD", other=["diagnoses"])
                return True, "家长在已有诊断中选择了 ADHD。" + (why if candidate else "")
            self.cite(A, "已核明确诊断", other=["attentionDiagnosis"])
            return True, "已核明确 ADHD 诊断。" + (why if candidate else "")
        return candidate, why

    def ability(self):
        twice, (matched, reason) = super().ability()
        if self.delay:
            parent = "发育迟缓" in self.d.get("diagnoses", ())
            note = "家长填写了发育迟缓" if parent else "已核报告记载发育迟缓或边缘智力"
            if matched:
                self.cite(B, note + "（辅助）", other=["diagnoses" if parent else "report"])
            reason += note + "，仅作辅助，仍按能力条件判断。"
        return twice, (matched, reason)

    def spectrum(self):
        previous, why = super().spectrum()
        witnesses = []
        if self.high("absorb", 8) or self.report_interest:
            witnesses.append((
                "兴趣专注",
                ["absorb"] if self.high("absorb", 8) else [],
                ["reportInterest"] if self.report_interest else [],
            ))
        elif self.obs.sustained:
            witnesses.append(("有持续投入记录", [], ["sustained"]))
        if (
            self.obs.compulsion
            or self.four
            and self.high("rigid")
            and self.has("rigid", COMPULSION)
        ):
            witnesses.append(
                (
                    "反复检查或重做，难以停止",
                    ["rigid"] if not self.obs.compulsion else [],
                    ["compulsion"] if self.obs.compulsion else [],
                )
            )
        if (
            self.low("write", 0)
            and FLAGS[2] not in self.flags
            and not self.choices.get("write")
        ):
            witnesses.append(("书写无困难", ["write"], []))
        elif (
            self.obs.writing_clear
            and self.s["write"] is None
            and not self.choices.get("write")
            and FLAGS[2] not in self.flags
        ):
            witnesses.append(("明确无书写问题", [], ["writing_clear"]))
        if self.art:
            witnesses.append(("作品结构复杂或细节丰富", [], ["art"]))
        self.audit["contrastWitnesses"] = [t for t, _, _ in witnesses]
        paired = self.clear and bool(witnesses)
        self.audit["contrast"] = paired
        if not paired:
            return previous, why
        if not previous:
            self.audit["spectrum"] = "contrast"
        sources = (["attentionDiagnosis"] if self.dx else []) + (
            ["attentionProblem"] if self.report_attention else []
        )
        for title, scores, other in witnesses:
            self.cite(
                S,
                "注意证据与" + title,
                [*self.focal, *scores],
                options=[("rigid", COMPULSION)] if "rigid" in scores else [],
                other=sources + other,
            )
        cited = []
        if self.dx:
            if ADHD_DX in self.flags or self.obs.diagnosed:
                cited.append("明确 ADHD 诊断记录")
            elif self.d.get("attention") == "明确诊断":
                cited.append("家长填写 ADHD 明确诊断")
            else:
                cited.append("家长填写 ADHD 诊断")
        if self.report_attention:
            cited.append("报告明确记录注意力困难")
        if self.focal:
            cited.append(self.describe(*self.focal))
        return True, (why if previous else "") + "、".join(
            cited
        ) + "，同时有" + "、".join(self.audit["contrastWitnesses"]) + "。"

    def gift(self, others):
        self.weak = [
            k
            for k in self.s
            if k not in ("logic", "talk", "negotiate", "absorb", "repeat", "refuse")
        ]
        self.audit["directGift"] = False
        if self.source == "conflict":
            return False, "多份韦氏指数不一致，待核实后再判断。"
        has_input = (
            any(v is not None for v in self.s.values())
            or bool(self.blocks)
            or bool(self.flags)
            or bool(self.works)
        )
        if not has_input:
            return False, "尚无有效作答或核实材料，暂不归入早慧。"
        ok = not any(others)
        if ok:
            self.cite(G, "未命中其余五类学习障碍方向", other=["default"])
        return (
            ok,
            "未命中其余五类学习障碍方向，归入早慧。"
            if ok
            else "已命中其余学习障碍方向，不归入早慧。",
        )

    def resolve(self, bits):
        return choose(bits, allow_joint=self.clear)
