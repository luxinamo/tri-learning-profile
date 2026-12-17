"""Replay a frozen questionnaire cohort without importing the HTTP service."""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from rules import classify, validate  # noqa: E402


def replay(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("需要非空问卷数组")
    seen = set()
    output = []
    for row in rows:
        if set(row) - {"key", "answers", "verifiedReports", "works"}:
            raise ValueError("预测输入包含额外字段")
        key = row["key"]
        if type(key) not in (str, int) or not str(key).strip() or str(key) in seen:
            raise ValueError("样本键缺失或重复")
        seen.add(str(key))
        validate(row["answers"])
        result = classify(
            row["answers"], row.get("verifiedReports", []), row.get("works", [])
        )
        output.append({"key": key, "result": result})
    return output


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("dest", type=Path)
    args = cli.parse_args()
    raw = args.source.read_bytes()
    results = replay(json.loads(raw))
    data = json.dumps(results, ensure_ascii=False, sort_keys=True, indent=2).encode()
    with os.fdopen(
        os.open(args.dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
    ) as f:
        f.write(data)
    print(
        json.dumps(
            {
                "n": len(results),
                **{
                    k: hashlib.sha256(v).hexdigest()
                    for k, v in {
                        "inputs": raw,
                        "predictions": data,
                        "rules": (ROOT / "rules.py").read_bytes(),
                        "form": (ROOT / "static/form.json").read_bytes(),
                    }.items()
                },
            }
        )
    )


if __name__ == "__main__":
    main()
