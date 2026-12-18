"""Same-child contrasts. The archived comparison and the site share the same arithmetic."""

from itertools import combinations
from statistics import median
from rules import A, B, E, S, R, G

NINE = (
    "mood",
    "calc",
    "write",
    "read",
    "express",
    "listen",
    "focus",
    "forget",
    "resist",
)
PAIRS = tuple(combinations(range(9), 2))
MOTIFS = tuple(
    (a, b, c, d) for a, b in PAIRS for c, d in PAIRS if len({a, b, c, d}) == 4
)
CONTRASTS = (
    ("学习分心减生活分心", "focus", "focusLife"),
    ("学习启动减生活启动", "start", "startLife"),
    ("学习收尾减生活收尾", "finish", "finishLife"),
    ("书写减应用题", "write", "word"),
    ("读题减听后处理", "read", "listen"),
    ("情绪减抵触", "mood", "resist"),
)
EXEC = "执行第二高减理解中位数"
LITERACY = "读写最低减听说最高"
MEMORY = "分心遗忘最低减听说最高"
ORDER = (A, E, B, S, R, G)


def shape(nine):
    """Research projection only. Do not turn 756 overlapping motifs into 756 votes."""
    if len(nine) != 9 or any(type(n) is not int or not 0 <= n <= 10 for n in nine):
        raise ValueError("整图重放需要同一份完整九项")
    return (
        [nine[i] - nine[j] for i, j in PAIRS],
        [min(nine[a], nine[b]) - max(nine[c], nine[d]) for a, b, c, d in MOTIFS],
    )


def differences(s, *, joined=False):
    pairs = CONTRASTS[3:] if joined else CONTRASTS
    out = {k: s[i] - s[j] for k, i, j in pairs if None not in (s.get(i), s.get(j))}
    execution = [s[k] for k in ("write", "read", "focus", "forget")]
    understanding = [s[k] for k in ("calc", "express", "listen")]
    if None not in execution + understanding:
        out[EXEC] = sorted(execution)[-2] - median(understanding)
    for name, pair in ((LITERACY, execution[:2]), (MEMORY, execution[2:])):
        if None not in pair + understanding[1:]:
            out[name] = min(pair) - max(understanding[1:])
    return out


def effective(s):
    """Two non-problem responses share a baseline. Unknown stays out of every gap."""
    return {k: None if n is None else max(0, n - 2) for k, n in s.items()}


def joint(s, diff, *, four=False):
    """Five co-occurrences used by both versions. Missing scores never become zero."""

    def high(k, n=7):
        return s[k] is not None and s[k] >= (1 if four else n)

    def low(k, n):
        return s[k] is not None and s[k] <= (0 if four else n)

    written = high("write") or high("read")
    return dict(
        uneven=(
            diff.get(EXEC, -11) >= (1 if four else 2)
            and written
            and sum(high(k) for k in ("write", "read", "focus", "forget")) >= 2
        ),
        heavy=(
            sum(high(k) for k in ("calc", "write", "express", "listen")) >= 3
            and high("express", 5)
            and high("listen", 5)
            and high("forget", 6)
        ),
        literacy=(
            written
            and high("write", 5)
            and high("read", 5)
            and (diff.get(LITERACY, 0) > 0 or high("write", 8) and high("read", 8))
        ),
        distraction=(high("focus") and high("forget", 6) and diff.get(MEMORY, 0) > 0),
        old_social=(
            high("mood")
            and high("express", 6)
            and low("read", 5)
            and (low("calc", 4) or high("write", 6) or high("forget", 6))
        ),
    )


def select(bits):
    """Resolve once, after all evidence has been collected."""
    attention, uneven, broad, spectrum, reading, gifted = bits
    tags = (
        ([S] if spectrum else [])
        + ([E] if uneven else [])
        + ([B] if broad and not spectrum else [])
    )
    if reading:
        return tags[:1] + [R]
    if tags:
        return tags[:2]
    if attention:
        return [A]
    return [G] if gifted else []


def prior(features, reports):
    """Local parity test for the archived study. Never used by a submission or model."""
    f = features
    s = dict(zip(NINE, f["nine"], strict=True))
    diff = differences(s)
    j = joint(s, diff)
    grades = [f["math"], f["chinese"]]
    first = not (f["no_attention"] or reports and f["excluded"])
    strong = f["strength"] or max(grades) == 3
    e = strong and (j["uneven"] or j["heavy"])
    b = j["heavy"] and not strong and f["strengths_answered"] and 0 <= max(grades) < 3
    if reports and f["formal"]:
        e, b = E in f["formal"], B in f["formal"]
    rw = f["reading"] or j["literacy"]
    gifted = (
        min(grades) == 3
        and max(s.values()) <= 3
        and f["no_attention"]
        and not f["reading"]
        and not (reports and f["formal"])
    )
    signals = list(map(int, (first, e, b, j["old_social"], rw, gifted)))
    return dict(
        types=select(signals),
        signals=signals,
        gaps=[diff[k] for k in (EXEC, LITERACY, MEMORY)],
    )
