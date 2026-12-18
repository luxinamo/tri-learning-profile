"""Replay a frozen questionnaire cohort without importing the HTTP service."""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from profile_review import choose  # noqa: E402
from rules import classify, validate  # noqa: E402
from strategy import PROMPT, model_types, packet  # noqa: E402


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def inputs(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("需要非空问卷数组")
    seen = set()
    for row in rows:
        if set(row) - {"key", "answers", "verifiedReports", "works", "legacy"}:
            raise ValueError("预测输入包含额外字段")
        key = row["key"]
        if type(key) not in (str, int) or not str(key).strip() or str(key) in seen:
            raise ValueError("样本键缺失或重复")
        seen.add(str(key))
        validate(row["answers"])
        yield (
            key,
            row["answers"],
            row.get("verifiedReports", []),
            row.get("works", []),
            row.get("legacy"),
        )


def blind(rows):
    payload = {
        "prompt": PROMPT,
        "items": [packet(d, rx, w, h) for _, d, rx, w, h in inputs(rows)],
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()


def replay(rows, predictions=None):
    raw = [None] * len(rows)
    if predictions is not None:
        meta = predictions["meta"]
        records = predictions["predictions"]
        if (
            meta["input"] != sha(blind(rows))
            or meta["prompt"] != sha(PROMPT.encode())
            or meta["n"] != len(rows)
            or len(records) != len(rows)
        ):
            raise ValueError("预测未绑定到同一输入、提示与顺序")
        raw = [
            r.get("response") if r and r.get("http") == 200 else None for r in records
        ]
    output = []
    for (key, d, rx, w, h), model in zip(inputs(rows), raw, strict=True):
        result = classify(
            d, rx, w, legacy=h, model=(model or {}) if predictions is not None else None
        )
        out = dict(key=key, result=result)
        if predictions is not None:
            # classify has already checked the vote schema and each report delta.
            info = result["steps"].get("model", {})
            out["modelOnly"] = None
            if info.get("deltaMatch") is True:
                if d.get("scale") in ("four-v1", "four-v2"):
                    out["modelOnly"] = choose(
                        info["signals"], allow_joint=result["steps"]["explicitAttention"]
                    )
                else:
                    out["modelOnly"] = model_types(model)
        output.append(out)
    return output


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("dest", type=Path)
    opts = cli.add_mutually_exclusive_group()
    opts.add_argument(
        "--packets", action="store_true", help="只导出去身份结构，不发请求"
    )
    opts.add_argument("--predictions", type=Path, help="按冻结的输入摘要复核实测结果")
    args = cli.parse_args()
    raw = args.source.read_bytes()
    rows = json.loads(raw)
    hashes = {
        "inputs": raw,
        **{
            k: (ROOT / (k + ".py")).read_bytes()
            for k in ("rules", "evidence", "patterns")
        },
        "strategy": (ROOT / "strategy.py").read_bytes(),
        "form": (ROOT / "static/form.json").read_bytes(),
        "prompt": PROMPT.encode(),
    }
    if args.packets:
        data = blind(rows)
    else:
        if args.predictions:
            hashes["live"] = args.predictions.read_bytes()
        data = json.dumps(
            replay(rows, json.loads(hashes["live"]) if args.predictions else None),
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        ).encode()
    hashes["output"] = data
    with os.fdopen(
        os.open(args.dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
    ) as f:
        f.write(data)
    print(json.dumps({"n": len(rows), **{k: sha(v) for k, v in hashes.items()}}))


if __name__ == "__main__":
    main()
