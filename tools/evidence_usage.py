"""Count support for retained groups. A field access or a candidate is never a hit."""

import argparse
import json
import os
import sys
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from rules import ITEMS, NAMES, TYPES, classify  # noqa:E402
from tools.assess_profiles import replay, sha  # noqa:E402

FIELDS = [(k, x) for k, v in ITEMS.items() for x in [None, *v["choices"]]]


def present(d, k, opt):
    return (
        d["scores"][k] is not None
        if opt is None
        else opt in d.get("detail", {}).get(k, [])
    )


def credited(result):
    """One set per retained direction. An option is not inferred from its rating."""
    support = result["steps"]["support"]
    if set(support) != set(result["types"]):
        raise ValueError("发现未保留方向的证据")
    return {
        tag: {(k, None) for w in paths for k in w["items"]}
        | {(k, x) for w in paths for k, x in w["options"]}
        for tag, paths in support.items()
    }


def without(row, field, model):
    k, opt = field
    d = deepcopy(row["answers"])
    if opt is None:
        d["scores"][k] = None
        d.get("detail", {}).pop(k, None)
    else:
        d["detail"][k].remove(opt)
    return classify(
        d,
        row.get("verifiedReports", ()),
        row.get("works", ()),
        legacy=row.get("legacy"),
        model=model,
    )["types"]


def measure(rows, baseline, predictions=None, baseline_predictions=None):
    out = replay(rows, predictions)
    original = replay(baseline, baseline_predictions)
    if len(rows) != len(baseline) or [r["key"] for r in baseline] != [
        r["key"] for r in rows
    ]:
        raise ValueError("样本不同或顺序变化")
    counts = {
        (k, opt): dict(
            item=k,
            name=NAMES[k],
            choice=opt,
            observed=0,
            supplement=0,
            people=0,
            links=0,
            originalSource=0,
            proxySource=0,
            changed=0,
            lost=0,
            before=0,
            byType={t: 0 for t in TYPES},
        )
        for k, opt in FIELDS
    }
    coverage = {
        k: set()
        for k in (
            "rated",
            "detail",
            "added",
            "addedRated",
            "addedDetail",
            "contributed",
            "parent",
            "proxy",
            "optionEvidence",
            "newItemEvidence",
            "optionLost",
            "ratingLost",
            "newScoreLost",
            "proxyOnly",
            "changedTypes",
        )
    }
    for i, (row, ref) in enumerate(zip(rows, baseline, strict=True)):
        d, old = row["answers"], ref["answers"]
        if any(
            row.get(k) != ref.get(k) for k in set(row) | set(ref) if k != "answers"
        ) or any(
            d.get(k) != old.get(k)
            for k in set(d) | set(old)
            if k not in ("scores", "detail")
        ):
            raise ValueError("输入差异超出代理评分和勾选范围")
        if any(v is not None and v != d["scores"][k] for k, v in old["scores"].items()):
            raise ValueError("原始分被更改")
        raw = predictions["predictions"][i] if predictions is not None else None
        model = raw.get("response") if raw and raw.get("http") == 200 else None
        result = out[i]["result"]
        now = credited(result)
        before = credited(original[i]["result"])
        if set(result["types"]) != set(original[i]["result"]["types"]):
            coverage["changedTypes"].add(i)
        for field, n in counts.items():
            actual = present(old, *field)
            seen = present(d, *field)
            types = [tag for tag, keys in now.items() if field in keys]
            if not seen:
                if types or actual:
                    raise ValueError("缺项被使用或覆盖")
                continue
            is_opt = field[1] is not None
            coverage["detail" if is_opt else "rated"].add(i)
            if not actual:
                coverage["added"].add(i)
                coverage["addedDetail" if is_opt else "addedRated"].add(i)
            if types:
                coverage["contributed"].add(i)
                coverage["parent" if actual else "proxy"].add(i)
                if is_opt:
                    coverage["optionEvidence"].add(i)
                elif not actual:
                    coverage["newItemEvidence"].add(i)
            n["observed"] += 1
            n["supplement"] += int(not actual)
            n["before"] += int(any(field in x for x in before.values()))
            n["people"] += int(bool(types))
            n["links"] += len(types)
            n["originalSource" if actual else "proxySource"] += int(bool(types))
            for t in types:
                n["byType"][t] += 1
            changed = without(row, field, model)
            n["changed"] += int(set(changed) != set(result["types"]))
            if set(types) - set(changed):
                n["lost"] += 1
                coverage["optionLost" if is_opt else "ratingLost"].add(i)
                if not actual and not is_opt:
                    coverage["newScoreLost"].add(i)
    coverage["proxyOnly"] = coverage["proxy"] - coverage["parent"]
    for n in counts.values():
        if not (
            n["lost"] <= n["people"] <= n["observed"] <= len(rows)
            and n["links"] == sum(n["byType"].values())
            and n["originalSource"] + n["proxySource"] == n["people"]
        ):
            raise ValueError("贡献人数与方向计数未对齐")
    return {
        "n": len(rows),
        "coverage": {k: len(v) for k, v in coverage.items()},
        "fields": list(counts.values()),
        "version": out[0]["result"]["version"],
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for k in ("baseline", "source", "dest"):
        cli.add_argument(k, type=Path)
    cli.add_argument("--predictions", type=Path)
    cli.add_argument("--baseline-predictions", type=Path)
    args = cli.parse_args()
    raw = {
        k: getattr(args, k).read_bytes()
        for k in ("source", "baseline", "predictions", "baseline_predictions")
        if getattr(args, k)
    }
    metrics = measure(
        json.loads(raw["source"]),
        json.loads(raw["baseline"]),
        json.loads(raw["predictions"]) if "predictions" in raw else None,
        json.loads(raw["baseline_predictions"])
        if "baseline_predictions" in raw
        else None,
    )
    metrics["sha256"] = {k: sha(b) for k, b in raw.items()}
    with os.fdopen(
        os.open(args.dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
    ) as f:
        json.dump(metrics, f, ensure_ascii=False, indent=2)
    print(len(metrics["fields"]), metrics["n"], sha(args.dest.read_bytes()))


if __name__ == "__main__":
    main()
