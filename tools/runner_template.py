"""Standalone blind worker. The local packager binds the exact inputs and form."""

import argparse
import concurrent.futures
import hashlib
import http.client
import json
import math
import os
import sys
import time
from pathlib import Path

# The packager embeds the same selector used in the app.
from strategy import render_prompt  # freeze-selector

SEAL = None
MAX_BATCH = 170
MODEL = "deepseek-flash"
TAGS = ("注意", "2E", "边缘", "谱系", "读写", "天赋")
PAIRS = (
    ("学习分心", "生活分心"),
    ("学习启动", "生活启动"),
    ("学习收尾", "生活收尾"),
    ("书写", "应用题"),
    ("读题", "听后处理"),
    ("情绪", "抵触"),
)


def digest(b):
    return hashlib.sha256(b).hexdigest()


def strict_json(raw):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate_key")
        return result

    def reject(_):
        raise ValueError("non_finite")

    def bounded(n):
        v = float(n)
        return v if math.isfinite(v) else reject(n)

    return json.loads(
        raw, object_pairs_hook=unique, parse_constant=reject, parse_float=bounded
    )


def contrasts(row):
    joined = row.get("四档") == 2
    if (
        joined
        and "分心" in row
        and (row["分心"] < 3 or "学习任务" in row.get("勾选分心", []))
    ):
        row = dict(row, 学习分心=row["分心"])
    if row.get("四档"):
        keys = {k for pair in PAIRS for k in pair} | {"遗忘", "表达", "计算"}
        row = {k: max(0, v - 2) for k, v in row.items() if k in keys}
    d = {
        x + "减" + y: row[x] - row[y]
        for x, y in (PAIRS[3:] if joined else PAIRS)
        if x in row and y in row
    }
    output = ("书写", "读题", "学习分心", "遗忘")
    core = ("计算", "表达", "听后处理")
    if all(k in row for k in output + core):
        d["执行第二高减理解中位数"] = (
            sorted(row[k] for k in output)[-2] - sorted(row[k] for k in core)[1]
        )
    for label, pair in (
        ("读写最低减听说最高", output[:2]),
        ("分心遗忘最低减听说最高", output[2:]),
    ):
        if all(k in row for k in pair + core[1:]):
            d[label] = min(row[k] for k in pair) - max(row[k] for k in core[1:])
    return d


def numbers(value, lo, hi):
    return type(value) is list and all(type(n) is int and lo <= n <= hi for n in value)


def require(check):
    if not check:
        raise ValueError("blind packet rejected")


def check_item(row, seal):
    require(type(row) is dict and row and next(reversed(row)) == "指数差")
    joined = row.get("四档") == 2
    tasks = ("启动", "分心", "收尾")
    if joined:
        old = {"协商玩法"} | {key for pair in PAIRS[:3] for key in pair}
        require(not any(k.removeprefix("勾选") in old for k in row))
    for key, v in row.items():
        if joined and key in tasks:
            require(
                type(v) is int and 1 <= v <= 4 and (v >= 3) == ("勾选" + key in row)
            )
        elif joined and key.startswith("勾选") and key[2:] in tasks:
            require(
                key[2:] in row
                and v in (["学习任务"], ["生活任务"], ["学习任务", "生活任务"])
            )
        elif key in seal["scores"]:
            require(
                type(v) is int and (1 <= v <= 4 if row.get("四档") else 0 <= v <= 10)
            )
        elif key == "四档":
            require(type(v) is int and v in (1, 2))
        elif joined and key in ("报告记录注意力困难", "报告记录对感兴趣的事高度专注", "手工重复图案"):
            require(type(v) is int and v == 1)
        elif key == "已核注意诊断" and row.get("四档"):
            require(type(v) is int and v == 1)
        elif key in ("数学档", "语文档"):
            require(type(v) is int and 0 <= v <= 3)
        elif key == "数学小测":
            require("数学档" not in row and v in ("通常做完", "一半"))
        elif key in seal["options"]:
            require(
                row.get(key[2:], 0) >= (3 if row.get("四档") else 1)
                and type(v) is list
                and v
                and v == [x for x in seal["options"][key] if x in v]
            )
        elif key in seal["flags"] or key in ("手填两项", "独立"):
            require(type(v) is int and v == 1)
        elif key == "分钟":
            require(type(v) in (int, float) and 0 < v <= 100000)
        elif key == "作品复杂和细节":
            require(
                type(v) is list
                and 1 <= len(v) <= 8
                and all(numbers(pair, 0, 10) and len(pair) == 2 for pair in v)
            )
        elif key == "项间差":
            require(type(v) is dict and v and all(type(n) is int for n in v.values()))
        elif key == "韦氏":
            require(type(v) is list and 1 <= len(v) <= 8)
            for ix in v:
                require(
                    type(ix) is dict
                    and ix
                    and any(set(ix) <= set(w) for w in seal["editions"])
                )
                require(numbers(list(ix.values()), 30, 170))
        elif key == "完整指数均值":
            require(
                type(v) is list
                and v
                and all(
                    x is None or (type(x) in (float, int) and 30 <= x <= 170) for x in v
                )
            )
        elif key == "指数差":
            require(numbers(v, 0, 140))
        elif key == "总分减90乘项数":
            require(numbers(v, -300, 400) and v)
        else:
            require(False)
    require(list(row.get("项间差", {}).items()) == list(contrasts(row).items()))
    reports = row.get("韦氏", [])
    require(row["指数差"] == [max(x.values()) - min(x.values()) for x in reports])
    require(
        row.get("总分减90乘项数", [])
        == [sum(x.values()) - 90 * len(x) for x in reports]
    )
    require(
        row.get("完整指数均值", [])
        == [
            sum(x.values()) / len(x)
            if any(set(x) == set(w) for w in seal["editions"])
            else None
            for x in reports
        ]
    )


def verify(payload, seal):
    require(seal and digest(payload) == seal["input"])
    obj = strict_json(payload)
    require(type(obj) is dict and set(obj) == {"prompt", "items"})
    require(
        type(obj["prompt"]) is str and digest(obj["prompt"].encode()) == seal["prompt"]
    )
    require(
        type(obj["items"]) is list and 1 <= len(obj["items"]) == seal["n"] <= MAX_BATCH
    )
    for item in obj["items"]:
        check_item(item, seal)
    return obj["prompt"], obj["items"]


def manifest(seal, code):
    return {
        "input": seal["input"],
        "prompt": seal["prompt"],
        "n": seal["n"],
        "runner": digest(code),
        "model": MODEL,
    }


def inspect_result(item, obj):
    """Store raw numeric evidence only. No free text or unexpected field names."""
    record = {"response": None}
    if type(obj) is not dict:
        return dict(
            record, error="schema", schema_errors={"root_type": type(obj).__name__}
        )
    errors = {}
    tags = ["delta", *TAGS]
    extra = len(set(obj) - set(tags))
    if extra:
        errors["extra_count"] = extra
    for key in tags:
        if key not in obj:
            errors.setdefault("missing", []).append(key)
            continue
        val = obj[key]
        if key == "delta" and type(val) is not list:
            errors.setdefault("type", {})[key] = type(val).__name__
            continue
        for pos, n in enumerate(val if key == "delta" else [val]):
            slot = f"delta[{pos}]" if key == "delta" else key
            if type(n) is not int:
                errors.setdefault("type", {})[slot] = type(n).__name__
            elif not 0 <= n <= (140 if key == "delta" else 1):
                errors.setdefault("range", []).append(slot)
    if errors:
        return dict(record, error="schema", schema_errors=errors)
    record["raw_response"] = obj
    want = item["指数差"]
    if len(obj["delta"]) != len(want):
        return dict(record, error="wrong_count", wrong_counts=["delta"])
    if obj["delta"] != want:
        wrong = [i for i, x in enumerate(want) if x != obj["delta"][i]]
        return dict(record, error="wrong_delta", wrong_values={"delta": wrong})
    record["response"] = {"delta": obj["delta"], "v": [obj[k] for k in TAGS]}
    return record


def request_data(prompt, item):
    return json.dumps(
        {
            "model": MODEL,
            "temperature": 0,
            "max_tokens": 260,
            "stream": False,
            "thinking": {"type": "disabled"},
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": render_prompt(prompt, item)},
                {
                    "role": "user",
                    "content": json.dumps(
                        item, ensure_ascii=False, separators=(",", ":")
                    ),
                },
            ],
        },
        ensure_ascii=False,
    ).encode()


def one(prompt, item, credential):
    record = {"http": 0, "response": None}
    start = time.monotonic()
    conn = http.client.HTTPSConnection("api.deepseek.com", timeout=45)
    try:
        conn.request(
            "POST",
            "/chat/completions",
            request_data(prompt, item),
            {
                "Authorization": "Bearer " + credential,
                "Content-Type": "application/json",
            },
        )
        r = conn.getresponse()
        record["http"] = r.status
        if r.status != 200:
            record["error"] = "http"
            return record
        envelope = strict_json(r.read(1_048_576))
        if envelope.get("model") != MODEL:
            record["error"] = "unexpected_model"
            return record
        record["model"] = MODEL
        record["tokens"] = {
            k: v
            for k, v in envelope.get("usage", {}).items()
            if k in ("total_tokens", "completion_tokens", "prompt_tokens")
            and type(v) is int
            and 0 <= v < 1000000
        }
        raw = envelope["choices"][0]["message"]["content"]
        record["sha256"] = digest(raw.encode())
        try:
            obj = strict_json(raw)
        except ValueError as error:
            code = str(error)
            record["error"] = (
                code if code in ("duplicate_key", "non_finite") else "invalid_json"
            )
            return record
        record.update(inspect_result(item, obj))
    except (
        OSError,
        http.client.HTTPException,
        ValueError,
        AttributeError,
        IndexError,
        KeyError,
        TypeError,
        OverflowError,
        RecursionError,
    ) as error:
        record["error"] = type(error).__name__
    finally:
        conn.close()
        record["ms"] = round((time.monotonic() - start) * 1000)
    return record


def run(folder, meta, prompt, items, credential):
    # A run owns exactly one output. Never resume a partly dispatched batch.
    require(0 < len(items) == meta["n"] <= MAX_BATCH)
    dest = folder / "predictions.json"
    results = [{"http": 0, "response": None, "error": "not_sent"} for _ in items]
    with os.fdopen(
        os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
    ) as f:
        json.dump({"meta": meta, "predictions": results}, f)

    def save():
        tmp = folder / "predictions.tmp"
        with os.fdopen(
            os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
        ) as f:
            json.dump({"meta": meta, "predictions": results}, f, separators=(",", ":"))
        tmp.replace(dest)

    results[0] = one(prompt, items[0], credential)
    save()
    calls = 1
    if results[0]["http"] == 200:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            pending = {
                pool.submit(one, prompt, x, credential): i
                for i, x in enumerate(items[1:], 1)
            }
            calls += len(pending)
            for future in concurrent.futures.as_completed(pending):
                results[pending[future]] = future.result()
                save()
    return {
        "calls_this_run": calls,
        "retries": 0,
        "n": len(items),
        "http200": sum(x["http"] == 200 for x in results),
        "valid": sum(x["response"] is not None for x in results),
        "result": digest(dest.read_bytes()),
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--execute", action="store_true")
    args = cli.parse_args()
    here = Path(__file__).resolve()
    try:
        prompt, items = verify((here.parent / "blind.json").read_bytes(), SEAL)
        meta = manifest(SEAL, here.read_bytes())
        if args.check:
            print(json.dumps(meta))
            return
        require(
            sys.platform == "linux"
            and not os.path.lexists(here.parent / "predictions.json")
        )
        keypath = os.environ.get("DEEPSEEK_API_KEY_FILE")
        path = (
            Path(keypath)
            if keypath
            else Path(os.environ["CREDENTIALS_DIRECTORY"]) / "deepseek-api-key"
        )
        credential = path.read_text().strip()
        require(credential)
        result = run(here.parent, meta, prompt, items, credential)
    except (
        OSError,
        http.client.HTTPException,
        ValueError,
        AttributeError,
        IndexError,
        KeyError,
        TypeError,
        OverflowError,
        RecursionError,
    ) as error:
        cli.exit(1, "Blind run failed (" + type(error).__name__ + ").\n")
    print(json.dumps(result))
    if result["calls_this_run"] != result["n"] or result["http200"] != result["n"]:
        cli.exit(2)


if __name__ == "__main__":
    main()
