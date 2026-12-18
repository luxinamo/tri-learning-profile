"""One controlled re-evaluation. Run offline except for the separately sealed worker.

The application and the worker never share credentials. The archive digest binds
the exact attachments, previous results and source forms, in addition to the
checks performed when the originals were attached. No application startup.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from collections import Counter

from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from profile_review import Review, Observations, project_archive
from rules import validate, automatic, classify
from strategy import packet, PROMPT, normalize
from tools.freeze_blind import build_package, write_package
from tools.import_assessments import PREFIX, encoded
from tools.runner_template import MAX_BATCH, MODEL, strict_json


ARCHIVE = "d774e0fb1b0d9e1ee4b661456da1b544b6ffcc87d27298c4918fefbceec1c18e"


def ensure(condition):
    if not condition:
        raise ValueError("Reassessment verification failed")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pack(items):
    # Preserve field order, in particular the final delta column.
    raw = json.dumps(
        dict(prompt=PROMPT, items=items),
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode()
    return build_package(raw)


SUPPLEMENT = "bd62b0167145e5d7c371cac373ceb862e1ab29a54a94b0ab6722babc71d3523e"


def reviewed(path):
    data = path.read_bytes()
    ensure(sha(data) == SUPPLEMENT)
    refs = strict_json(data)["attentionDiagnosis"]
    ensure(len(refs) == len(set(refs)))
    return set(refs)


def model_input(row, simulation, diagnosis=None):
    a = row["answers"]
    if simulation:
        # The importer validated this exact batch. This adapter is never
        # persisted. Model authorization here comes from the replay task.
        ensure("accept" not in a and "ai" not in a and a["scale"] == "four-v1")
        a = dict(a, accept=True, ai=False, imageConsent=False)
    validate(a)
    permitted = simulation or automatic(a) or a.get("ai") is True
    joined = a.get("scale") == "four-v1"
    v = project_archive(a) if joined else a
    rx, w = row.get("verifiedReports", []), row.get("works", [])
    item = packet(v, rx, w) if permitted else None
    if diagnosis:
        ensure(simulation and joined and a["attention"] == "未评估或不清楚")
        # A separately checked report is not an answer supplied by the parent.
        delta = item.pop("指数差")
        item.update({"已核注意诊断": 1, "指数差": delta})
    return a, rx, w, joined, diagnosis, item


def evaluate(row, fields, response, stamp):
    a, rx, w, joined, diagnosis, item = fields
    ensure((item is None) == (response is None))
    if joined:
        new = Review(
            a,
            rx,
            w,
            project_v1=True,
            observed=Observations(diagnosed=bool(diagnosis)),
            model=response,
        ).decide()
        if diagnosis:
            new["steps"]["attentionSourceFile"] = diagnosis
    else:
        new = classify(a, rx, w, model=response)
    if response is not None:
        ensure(new["steps"]["model"]["deltaMatch"] is True)
        ensure(new["steps"]["model"]["signals"] == response["v"])
    else:
        ensure("model" not in new["steps"])
    old = row["result"]
    # Do not present stale teaching advice after a direction change.
    if old["types"] == new["types"]:
        for key in ("qaVersion", "qa", "aiState", "comparison", "plan", "observe"):
            if key in old:
                new[key] = old[key]
    elif item is None:
        new.update(qa=[], aiState="未授权")
    if not row.get("simulation") and sum(
        len(f.get("parts", [])) for f in row["files"] if f.get("kind") == "report"
    ) > len(rx):
        new["flags"].append("有报告未识别或未确认，已保留给老师查看，未用于自动分析。")
    new["steps"]["reassessment"] = dict(
        run=stamp,
        source=a.get("scale", "legacy"),
        engine=MODEL if item is not None else "local",
    )
    return dict(row, result=new)


def load(db, box):
    records = {}
    for rid, owner, at, raw in db.execute(
        "SELECT id,owner,at,payload FROM records ORDER BY id"
    ):
        records[rid] = (owner, at, strict_json(box.decrypt(raw)))
    return records


def enrolled(records, confirmed):
    arch = {}
    for rid, (owner, _, r) in records.items():
        sim = owner.startswith(PREFIX)
        ensure(sim == rid.startswith(PREFIX) == ("simulation" in r))
        if sim:
            ensure(rid == owner + ":1")
            arch[owner[len(PREFIX) :]] = r
    ensure(
        set(arch) == {f"P{i:03}" for i in range(1, 171)}
        and sha(encoded(arch)) == ARCHIVE
    )
    ids = sorted(records, key=lambda k: (not k.startswith(PREFIX), k))
    result = {}
    seen = set()
    for rid in ids:
        row = records[rid][2]
        refs = [f for f in row["files"] if f.get("id") in confirmed]
        if refs:
            ensure(
                len(refs) == 1
                and refs[0]["kind"] == "report"
                and refs[0].get("dx") is True
            )
            fid = refs[0]["id"]
            ensure(fid not in seen)
            seen.add(fid)
        result[rid] = model_input(
            row, rid.startswith(PREFIX), refs[0]["id"] if refs else None
        )
    ensure(seen == confirmed)
    return result


def checkpoint(records):
    return {
        rid: [
            owner,
            at,
            sha(encoded({k: v for k, v in row.items() if k != "result"})),
            row["result"],
        ]
        for rid, (owner, at, row) in records.items()
    }


def original(records, before):
    ensure(records.keys() == before.keys())
    restored = {}
    for rid, (owner, at, row) in records.items():
        restored[rid] = (owner, at, dict(row, result=before[rid][3]))
    ensure(encoded(checkpoint(restored)) == encoded(before))
    return restored


def predictions(folder, ids, fields, stage):
    out = {}
    meta = []
    hashes = []
    for start in range(0, len(ids), MAX_BATCH):
        part = ids[start : start + MAX_BATCH]
        target = folder / f"batch-{start // MAX_BATCH + 1:02}"
        raw, code, m = pack([fields[k][-1] for k in part])
        meta.append(m)
        if stage:
            write_package(target, raw, code, m)
            continue
        ensure(
            (target / "blind.json").read_bytes() == raw
            and (target / "run_blind.py").read_bytes() == code
        )
        buf = (target / "predictions.json").read_bytes()
        hashes.append(sha(buf))
        obj = strict_json(buf)
        ensure(obj["meta"] == m and len(obj["predictions"]) == len(part))
        for rid, result in zip(part, obj["predictions"], strict=True):
            ensure(
                result["http"] == 200
                and result.get("model") == MODEL
                and "error" not in result
            )
            response = normalize(result["raw_response"])
            ensure(encoded(response) == encoded(result["response"]))
            ensure(response["delta"] == fields[rid][-1]["指数差"])
            out[rid] = response
    return out, meta, hashes


def run(path, key, folder, action, expected=None, *, evidence):
    ensure(action in ("prepare", "check", "apply", "verify"))
    box = Fernet(key)
    writing = action == "apply"
    conn = sqlite3.connect(
        path.resolve().as_uri() + ("?mode=rw" if writing else "?mode=ro"),
        uri=True,
        timeout=15,
    )
    try:
        conn.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
        records = load(conn, box)
        stage = action == "prepare"
        state = folder / "baseline.enc"
        if stage:
            prior = records
            folder.mkdir(mode=0o700, exist_ok=False)
            with state.open("xb") as f:
                f.write(box.encrypt(encoded(checkpoint(records))))
        else:
            prior = original(records, strict_json(box.decrypt(state.read_bytes())))
        fields = enrolled(prior, reviewed(evidence))
        ids = [rid for rid, vals in fields.items() if vals[-1] is not None]
        out, meta, hashes = predictions(folder, ids, fields, stage)
        summary = dict(
            records=len(records),
            owners=len({v[0] for v in records.values()}),
            model=len(ids),
            local=len(records) - len(ids),
            batches=meta,
            attachments=sum(len(r[2]["files"]) for r in records.values()),
        )
        if stage:
            return summary
        ensure(set(ids) == out.keys())
        # Bind approval to the actual sealed replies and baseline, including order.
        stamp = sha(encoded([sha(state.read_bytes()), meta, hashes]))
        updated = {}
        changed = disagree = 0
        counts = Counter()
        for rid, (uid, at, row) in prior.items():
            fresh = evaluate(row, fields[rid], out.get(rid), stamp)
            updated[rid] = (uid, at, fresh)
            changed += row["result"]["types"] != fresh["result"]["types"]
            counts.update(fresh["result"]["types"])
            disagree += bool(fresh["result"]["steps"].get("model", {}).get("disagree"))
        approval = sha(encoded([stamp, checkpoint(updated)]))
        if action in ("apply", "verify"):
            ensure(approval == expected)

        def same(rows, other):
            return encoded(rows) == encoded(other)

        done = same(records, updated)
        ensure(done or same(records, prior))
        written = 0
        if writing and not done:
            for rid, (owner, at, value) in updated.items():
                ensure(
                    conn.execute(
                        "UPDATE records SET payload=? WHERE id=? AND owner=? AND at=?",
                        (box.encrypt(encoded(value)), rid, owner, at),
                    ).rowcount
                    == 1
                )
                written += 1
            ensure(same(load(conn, box), updated))
            done = True
        ensure(action != "verify" or done)
        if written:
            conn.commit()
        return dict(
            summary,
            results=hashes,
            approval=approval,
            verified=len(updated) if done else 0,
            inserted=0,
            written=written,
            changed=changed,
            counts=dict(counts),
            model_rule_difference=disagree,
        )
    finally:
        conn.close()


def main():
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    g = cli.add_mutually_exclusive_group(required=True)
    for name in ("prepare", "check", "apply", "verify"):
        g.add_argument("--" + name, action="store_const", dest="action", const=name)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--approval")
    cli.add_argument("--evidence", required=True, type=Path)
    opts = cli.parse_args()
    keypath = (
        os.getenv("PROFILE_KEY_FILE")
        or Path(os.environ["CREDENTIALS_DIRECTORY"]) / "profile-key"
    )
    try:
        res = run(
            Path(os.environ["PROFILE_DATA"]) / "vault.sqlite",
            Path(keypath).read_bytes().strip(),
            opts.folder,
            opts.action,
            opts.approval,
            evidence=opts.evidence,
        )
        print(json.dumps(res, ensure_ascii=False))
    except Exception as exc:
        cli.exit(1, f"Reassessment stopped ({type(exc).__name__}).\n")


if __name__ == "__main__":
    main()
