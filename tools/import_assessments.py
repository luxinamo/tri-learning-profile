"""One approved V5 replay into the existing assessment tables. No HTTP or startup hooks."""

import argparse
import hashlib
import hmac
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rules import FLAGS, W4, W5
from profile_review import Review
from strategy import model_types

BATCH = "4e64ca3e76bb5debd336217104ec56b2e13dfe7163d1ad5983881e90e59e909e"
PREFIX = "survey-v5:"
METHODS = {"原九题", "既有直录", "既有单一线索", "既有相关描述", "模拟", "未知"}


def require(condition):
    if not condition:
        raise ValueError("批次校验未通过，未改动任何记录。")


def encoded(x):
    return json.dumps(
        x, ensure_ascii=False, separators=(",", ":"), allow_nan=False, sort_keys=True
    ).encode()


class ImportReview(Review):
    """Reproduce the immutable original batch only. Never used on new submissions."""

    art_missing = "作品未同时满足两项评分、独立完成和投入时间的条件。"

    def artwork_evidence(self):
        # This sealed batch had zero qualifying works in the original run.
        # Fail instead of letting the current criteria mutate its signed hash.
        require(
            not any(
                w.get("valid")
                and min(w["complexity"], w["detail"]) >= 8
                and self.d.get("solo") == "独立完成"
                and (self.d.get("artTime") or 0) >= 30
                for w in self.works
            )
        )
        return None


def prepare(raw):
    require(hashlib.sha256(raw).hexdigest() == BATCH)
    rows = json.loads(raw)
    require(len(rows) == 170)
    result = {}
    for n, row in enumerate(rows, 1):
        code = f"P{n:03}"
        require(row["code"] == code)
        a, reports, works = row["answers"], row["verifiedReports"], row["works"]
        require(
            a["scale"] == "four-v1"
            and set(a)
            <= {
                "attention",
                "chinese",
                "detail",
                "hand",
                "math",
                "quiz",
                "schoolLevel",
                "schoolType",
                "scores",
                "scale",
                "sex",
                "grade",
                "sources",
                "minutes",
                "goals",
                "solo",
                "artTime",
            }
        )
        require(
            a["grade"]
            in {s + "年级" for s in "一二三四五六"}
            | {"幼儿园", "初中", "初一", "Year7"}
            and a["sex"] in {"男", "女"}
        )
        for r in reports:
            require(set(r) == {"indices", "flags"} and set(r["flags"]) <= set(FLAGS))
            require(
                set(r["indices"]) <= set(W4 + W5)
                and all(
                    type(v) is int and 30 <= v <= 170 for v in r["indices"].values()
                )
            )
        for w in works:
            require(
                set(w) == {"valid", "complexity", "detail"}
                and w["valid"] is True
                and all(
                    type(w[k]) is int and 0 <= w[k] <= 10
                    for k in ("complexity", "detail")
                )
            )
        source = row["source"]
        require(set(source["scores"]) == set(a["scores"]))
        require(set(source["scores"].values()) <= METHODS)
        require(
            len(source["original"]) == 9
            and all(
                type(v) is int and 0 <= v <= 10 for v in source["original"].values()
            )
        )
        require(
            {k: set(v) for k, v in source["options"].items()}
            == {k: set(v) for k, v in a["detail"].items() if v}
        )
        require(all(set(t.values()) <= METHODS for t in source["options"].values()))
        model_types(row["model"])
        # Reproduce the sealed offline run in memory. No simulated consent is stored.
        replay = dict(a, accept=True, ai=False, imageConsent=False)
        final = ImportReview(replay, reports, works, model=row["model"]).decide()
        require(
            final["steps"]["model"]["deltaMatch"]
            and hashlib.sha256(encoded(final)).hexdigest() == row["resultHash"]
        )
        result[code] = dict(
            answers=a,
            files=[],
            result=final,
            verifiedReports=reports,
            works=works,
            simulation=source,
        )
    return result


def sync(path, key, batch, action):
    require(action in ("check", "apply", "verify") and len(batch) == 170)
    box = Fernet(key)

    def digest(x):
        return hmac.new(key, x.encode(), "sha256").hexdigest()

    def seal(x):
        return box.encrypt(json.dumps(x, ensure_ascii=False, allow_nan=False).encode())

    def unseal(blob):
        return json.loads(box.decrypt(blob))

    owners = {}
    for code in batch:
        uid = PREFIX + code
        # Neither key has a parent login preimage in the application's tel: domain.
        owners[uid] = (
            digest("nonlogin-phone:" + uid),
            digest("nonlogin-family:" + uid),
            code,
        )
    mode = "rw" if action == "apply" else "ro"
    db = sqlite3.connect(
        path.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=15
    )
    try:
        db.execute("BEGIN IMMEDIATE" if mode == "rw" else "BEGIN")

        def verify():
            found = db.execute(
                "SELECT id,phone,family,name FROM owners WHERE id GLOB ?",
                (PREFIX + "*",),
            ).fetchall()
            records = db.execute(
                "SELECT id,owner,at,payload FROM records WHERE owner GLOB ? OR id GLOB ?",
                (PREFIX + "*", PREFIX + "*"),
            ).fetchall()
            for table, field in [
                ("devices", "owner"),
                ("sessions", "subject"),
                ("docs", "owner"),
                ("transfers", "owner"),
            ]:
                require(
                    not db.execute(
                        f"SELECT 1 FROM {table} WHERE {field} GLOB ? LIMIT 1",
                        (PREFIX + "*",),
                    ).fetchone()
                )
            if not found and not records:
                return None
            require(set(x[0] for x in found) == set(owners))
            for uid, phone, family, name in found:
                require((phone, family, unseal(name)) == owners[uid])
            require(
                len(records) == len(batch) and {x[1] for x in records} == set(owners)
            )
            require(len({x[2] for x in records}) == 1)
            for rid, uid, at, encrypted in records:
                require(
                    rid == uid + ":1"
                    and encoded(unseal(encrypted)) == encoded(batch[owners[uid][2]])
                )
            return records[0][2]

        before = verify()
        if before is None and mode == "rw":
            at = int(time.time())
            for uid, (phone, family, code) in owners.items():
                require(
                    not db.execute(
                        "SELECT 1 FROM owners WHERE phone=? OR family=? LIMIT 1",
                        (phone, family),
                    ).fetchone()
                )
                db.execute(
                    "INSERT INTO owners(id,phone,family,name) VALUES (?,?,?,?)",
                    (uid, phone, family, seal(code)),
                )
                db.execute(
                    "INSERT INTO records(id,owner,at,payload) VALUES (?,?,?,?)",
                    (uid + ":1", uid, at, seal(batch[code])),
                )
            require(verify() == at)
            db.commit()
            return {"inserted": len(batch), "verified": len(batch), "at": at}
        require(action != "verify" or before is not None)
        return {
            "inserted": 0,
            "verified": len(batch) if before is not None else 0,
            "at": before,
        }
    finally:
        db.close()


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    options = parser.add_mutually_exclusive_group(required=True)
    for name in ("check", "apply", "verify"):
        options.add_argument(
            "--" + name, action="store_const", const=name, dest="action"
        )
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    batch = prepare(args.path.read_bytes())
    keyfile = (
        os.getenv("PROFILE_KEY_FILE")
        or Path(os.environ["CREDENTIALS_DIRECTORY"]) / "profile-key"
    )
    path = Path(os.environ["PROFILE_DATA"]) / "vault.sqlite"
    print(
        json.dumps(
            dict(
                validated=len(batch),
                **sync(path, Path(keyfile).read_bytes().strip(), batch, args.action),
            )
        )
    )


if __name__ == "__main__":
    main()
