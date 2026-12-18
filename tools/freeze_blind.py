"""Package anonymous questionnaire inputs for an isolated, one-shot model replay.

Run this tool locally with SOURCE.json and a new DESTINATION directory. Only
blind.json and run_blind.py belong on the managed worker. The generated worker
takes --check (offline) or --execute (requires the managed credential).
"""

import argparse
import inspect
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from rules import FLAGS, ITEMS, NAMES, W4, W5, validate, ATTENTION_PROBLEM, INTEREST_FOCUS, REPORT_FLAGS
from strategy import PROMPT, manual_pair, render_prompt
from tools import runner_template as worker
from tools.assess_profiles import blind, sha


def check_source(row):
    # Local keys are for pairing only. Never propagate even a random identifier.
    if type(row) is not dict or not set(row) <= {
        "key",
        "answers",
        "verifiedReports",
        "works",
    }:
        raise ValueError("Unexpected row field")
    d = row["answers"]
    validate(d)
    # v2 requires basic fields locally. Only the allowlisted packet leaves the builder.
    forbidden = (
        ("med", "age")
        if d.get("scale") == "four-v2"
        else ("dob", "med", "grade", "sex", "age")
    )
    if any(d.get(k) not in ("", None) for k in forbidden):
        raise ValueError("Remove personal details before packaging")
    if (d.get("highName") or d.get("lowName")) and not manual_pair(d):
        raise ValueError("Unrecognized index pair")
    reports = row.get("verifiedReports", [])
    works = row.get("works", [])
    if any(type(v) is not list or len(v) > 8 for v in (reports, works)):
        raise ValueError("Invalid evidence list")
    joined = d.get("scale") == "four-v2"
    for report in reports:
        allowed = {"indices", "flags", "observations"} if joined else {"indices", "flags"}
        if type(report) is not dict or not set(report) <= allowed:
            raise ValueError("Unexpected report field")
        observations = report.get("observations", [])
        if type(observations) is not list or not all(v in (ATTENTION_PROBLEM, INTEREST_FOCUS) for v in observations):
            raise ValueError("Unexpected report observation")
        flags = report.get("flags", [])
        if type(flags) is not list or not all(isinstance(f, str) and f in (REPORT_FLAGS if joined else FLAGS) for f in flags):
            raise ValueError("Unexpected report flag")
        if type(report.get("indices", {})) is not dict:
            raise ValueError("Invalid indices")
    for work in works:
        if (
            type(work) is not dict
            or not set(work) <= ({"valid", "complexity", "detail", "features"} if joined else {"valid", "complexity", "detail"})
            or type(work.get("features", [])) is not list
            or any(v not in ("简单轮廓", "分层构图", "部件连接", "空间透视", "局部纹理", "细小变化", "重复单元")
                   for v in work.get("features", []))
            or type(work.get("valid")) is not bool
            or any(
                type(v) is not int or not 0 <= v <= 10
                for k, v in work.items()
                if k not in ("valid", "features")
            )
        ):
            raise ValueError("Expected numeric artwork ratings only")


def freeze(rows, destination, limit=worker.MAX_BATCH):
    if type(limit) is not int or not 1 <= limit <= worker.MAX_BATCH:
        raise ValueError("Invalid request limit")
    if type(rows) is not list or not 1 <= len(rows) <= limit:
        raise ValueError("Request count outside permitted range")
    for row in rows:
        check_source(row)
    return write_package(destination, *build_package(blind(rows)))


def build_package(payload):
    """Seal already-projected inputs under the same closed worker schema."""
    obj = worker.strict_json(payload)
    if not isinstance(obj, dict) or type(obj.get("items")) is not list:
        raise ValueError("Missing inputs")
    seal = {
        "input": sha(payload),
        "prompt": sha(PROMPT.encode()),
        "n": len(obj["items"]),
        "scores": list(NAMES.values()),
        "options": {
            "勾选" + NAMES[k]: v["choices"] for k, v in ITEMS.items() if v["choices"]
        },
        "flags": FLAGS,
        "editions": [W4, W5],
    }
    worker.verify(payload, seal)
    template = Path(worker.__file__).read_text(encoding="utf-8")
    marker = "from strategy import render_prompt  # freeze-selector"
    if template.count(marker) != 1:
        raise ValueError("Prompt selector missing")
    template = template.replace(marker, inspect.getsource(render_prompt))
    if template.count("SEAL = None") != 1:
        raise ValueError("Runner template has changed")
    code = template.replace("SEAL = None", "SEAL = " + repr(seal)).encode()
    return payload, code, worker.manifest(seal, code)


def write_package(destination, payload, code, manifest):
    destination = Path(destination)
    destination.mkdir(mode=0o700, exist_ok=False)
    for name, content in (("blind.json", payload), ("run_blind.py", code)):
        with os.fdopen(
            os.open(destination / name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
            "wb",
        ) as stream:
            stream.write(content)
    return manifest


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("destination", type=Path)
    cli.add_argument("--limit", type=int, default=worker.MAX_BATCH)
    args = cli.parse_args()
    try:
        rows = worker.strict_json(args.source.read_bytes())
        print(json.dumps(freeze(rows, args.destination, args.limit)))
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
        cli.exit(
            1,
            "Packaging failed. Check the anonymous questionnaire, limit and destination.\n",
        )


if __name__ == "__main__":
    main()
