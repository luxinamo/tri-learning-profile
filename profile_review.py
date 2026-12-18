"""Four-level assessment and local replay of the project's December 18 teaching rules. No labels as inputs."""

from dataclasses import dataclass
from evidence import Evidence
from rules import (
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
    """A low broad profile takes precedence over a discrepancy within that profile."""
    a, e, b, s, r, g = bits
    capability = B if b else E if e else None
    if g and not capability:
        return [G]
    if capability and r:
        return [capability, R]
    if s:
        return [S] + ([capability] if capability else [R] if r else [])
    if capability:
        return [capability] + ([A] if a and not b and allow_joint else [])
    return [R] if r else [A] if a else []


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
        image_proxy=False,
        model=None,
        project_v1=False,
    ):
        self.archived_scores = answers["scores"] if project_v1 else None
        if project_v1:
            answers = project_archive(answers)
        else:
            validate(answers)
        if answers.get("scale") == "four-v2":
            self.version = "2026.12.18.four.2"
            answers = analysis_fields(answers)
        if not isinstance(observed, Observations) or minimum not in (3, 7, None):
            raise ValueError("请核对观察记录和对照条件")
        if len(works) > 1 and not (
            answers.get("scale") == "four-v2"
            and len(works) <= 32
            and all(w.get("location") for w in works)
        ):
            raise ValueError("作品须逐件配对完成时间和帮助情况")
        super().__init__(answers, reports, works, None, model)
        self.obs = observed
        self.minimum = minimum
        self.image_proxy = image_proxy
        self.excluded = FLAGS[0] in self.flags or answers["attention"] == "明确排除"
        self.dx = observed.diagnosed or answers["attention"] == "明确诊断"
        self.focal = [
            k
            for k in ("focus", "focusLife")
            if minimum is not None and self.high(k, minimum)
        ]
        self.clear = not self.excluded and bool(self.dx or self.focal)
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
            self.no_attention = len(focus) == 2 and not self.focal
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
            self.audit["attention"] = "diagnosis" if self.dx else "reported"
        if self.dx and not self.excluded:
            self.cite(A, "已核明确诊断", other=["attentionDiagnosis"])
            return True, "已核明确 ADHD 诊断。" + (why if candidate else "")
        return candidate, why

    def spectrum(self):
        previous, why = super().spectrum()
        witnesses = []
        if self.high("absorb", 8):
            witnesses.append(("兴趣专注", ["absorb"], []))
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
            witnesses.append(("有时长和独立依据的作品", [], ["art", "solo", "artTime"]))
        elif (
            self.image_proxy
            and self.d.get("solo") != "有人帮助"
            and self.d.get("artTime") in (None, "")
            and any(
                w.get("valid") is True
                and all(
                    type(w.get(k)) is int and 8 <= w[k] <= 10
                    for k in ("complexity", "detail")
                )
                for w in self.works
            )
        ):
            witnesses.append(("作品双高代理", [], ["image_proxy"]))
        self.audit["contrastWitnesses"] = [t for t, _, _ in witnesses]
        paired = self.clear and bool(witnesses)
        self.audit["contrast"] = paired
        if not paired:
            return previous, why
        if not previous:
            self.audit["spectrum"] = "contrast"
        for title, scores, other in witnesses:
            self.cite(
                S,
                "注意证据与" + title,
                [*self.focal, *scores],
                options=[("rigid", COMPULSION)] if "rigid" in scores else [],
                other=(["attentionDiagnosis"] if self.dx else []) + other,
            )
        cited = []
        if self.dx:
            cited.append("明确 ADHD 诊断记录")
        if self.focal:
            cited.append(self.describe(*self.focal))
        return True, (why if previous else "") + "、".join(
            cited
        ) + "，同时有" + "、".join(self.audit["contrastWitnesses"]) + "。"

    def gift(self, others):
        base = super().gift(others)
        ix = self.blocks[0] if self.source == "verified" else {}
        direct = (
            complete(ix)
            and not others[1]
            and self.audit["delta"][0] < 20
            and sum(ix.values()) > 130 * len(ix)
        )
        self.audit["directGift"] = direct
        if not direct:
            return base
        self.support[G] = []
        self.cite(G, "完整主指数均分超过130且极差低于20", other=["verified"])
        return (
            True,
            f"完整主指数均分 {sum(ix.values()) / len(ix):g}，同份极差 {self.audit['delta'][0]}。",
        )

    def resolve(self, bits):
        return choose(bits, allow_joint=self.clear)
