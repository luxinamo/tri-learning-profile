"""Attach private originals to the exact sealed 170-record replay. No application startup."""

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import sqlite3
import sys
import zipfile
from datetime import date
from pathlib import Path

from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.import_assessments import PREFIX, encoded, prepare, require

ORIGINALS = "c7c05a213e3e5bc0cb23ff2d308d5897dce00111a8ff3ae8a4a88bf8a0588f27"
MB = 1024**2
FROZEN_INDEX = "e162d10828ada165c03cb9b0644c341f991cdaec98a4685cc4a0e1ee6aa05e23"
FORMATS = {
    "pdf": {"pdf", "doc", "docx"},
    "image/jpeg": {"jpg", "jpeg", "png", "webp", "heic"},
    "image/png": {"png", "jpg", "jpeg"},
    "image/webp": {"webp", "jpg", "jpeg"},
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def index(z, batch):
    members = z.infolist()
    require(
        len(members) == len(set(z.namelist()))
        and all(
            0 < m.file_size <= 96 * MB and m.compress_type == zipfile.ZIP_STORED
            for m in members
        )
    )
    require(z.getinfo("index.json").file_size <= 4 * MB)
    raw = z.read("index.json")
    rows = json.loads(raw)
    require(encoded(rows) == raw and list(rows) == list(batch))
    frozen = sha(raw) == FROZEN_INDEX
    used = {"index.json"}
    expected, refs = {}, {}
    for code, row in rows.items():
        require(set(row) == {"dob", "files"} and type(row["files"]) is list)
        dob = row["dob"]
        require(dob is None or date.fromisoformat(dob).isoformat() == dob)
        files = []
        for n, source in enumerate(row["files"], 1):
            require(
                set(source)
                == {"kind", "ext", "view", "pages", "dx", "iq", "raw", "preview"}
            )
            kind, ext, view = (source[k] for k in ("kind", "ext", "view"))
            # The sealed source also contains 60 non-uploadable items. Exclude
            # them without changing file IDs or renumbering retained originals.
            if frozen and ext in {"mp4", "mov", "mp3", "xlsx"}:
                used.add(source["raw"])
                if source["preview"]:
                    used.add(source["preview"])
                continue
            require(kind in ("art", "report") and ext in FORMATS.get(view, ()))
            require(type(source["pages"]) is int and 1 <= source["pages"] <= 1000)
            require(view == "pdf" or source["pages"] == 1)
            require(all(type(source[k]) is bool for k in ("dx", "iq")))
            require(kind == "report" or not (source["dx"] or source["iq"]))
            original, preview = source["raw"], source["preview"]
            require(preview is None or preview != original)
            require(ext not in ("doc", "docx", "heic") or preview)
            for ref in (original, preview):
                if ref is None:
                    continue
                require(re.fullmatch("[a-f0-9]{64}", ref))
                if ref == original:
                    require(ref not in used)
                used.add(ref)
            # File identifiers are scoped to a single assessment. No source paths in the API.
            fid = sha((PREFIX + code + ":" + original).encode())[:32]
            label = "作品" if kind == "art" else "报告"
            meta = dict(
                id=fid,
                name=f"{code}-{label}{n:02}.{ext}",
                kind=kind,
                size=z.getinfo(original).file_size,
                view=view,
                pages=source["pages"],
                teacherOnly=True,
                dx=source["dx"],
                iq=source["iq"],
            )
            require(fid not in refs)
            refs[fid] = (PREFIX + code, meta, original, preview)
            files.append(meta)
        expected[code] = dict(batch[code], files=files, archive={"dob": dob})
    require(used == set(z.namelist()) and refs)
    if frozen:
        require(len(refs) == 1442)
    return expected, refs


def sync(path, key, batch, z, action):
    require(action in ("check", "apply", "verify") and len(batch) == 170)
    expected, refs = index(z, batch)
    box = Fernet(key)
    mode = "rw" if action == "apply" else "ro"

    def unseal(value):
        return json.loads(box.decrypt(value))

    def digest(value):
        return hmac.new(key, value.encode(), "sha256").hexdigest()

    def source(ref):
        data = z.read(ref)
        require(sha(data) == ref)
        return data

    # Verify every original and rendition before acquiring the production write lock.
    for name in z.namelist():
        if name != "index.json":
            source(name)
    c = sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=15)
    scope = PREFIX + "*"
    try:
        c.execute("BEGIN IMMEDIATE" if mode == "rw" else "BEGIN")
        people = c.execute(
            "SELECT id,phone,family,name FROM owners WHERE id GLOB ?", (scope,)
        ).fetchall()
        require({u for u, *_ in people} == {PREFIX + k for k in batch})
        for uid, phone, family, name in people:
            require(
                unseal(name) == uid[len(PREFIX) :]
                and phone == digest("nonlogin-phone:" + uid)
                and family == digest("nonlogin-family:" + uid)
            )
        for table, field in (
            ("devices", "owner"),
            ("sessions", "subject"),
            ("transfers", "owner"),
        ):
            require(
                not c.execute(
                    f"SELECT 1 FROM {table} WHERE {field} GLOB ? LIMIT 1", (scope,)
                ).fetchone()
            )
        records = c.execute(
            "SELECT id,owner,at,payload FROM records WHERE owner GLOB ? OR id GLOB ?",
            (scope, scope),
        ).fetchall()
        require(len(records) == len(batch) and len({r[2] for r in records}) == 1)
        at = records[0][2]
        applied = "archive" in unseal(records[0][3])
        require(action != "verify" or applied)
        for rid, uid, _, payload in records:
            require(uid.startswith(PREFIX) and rid == uid + ":1")
            code = uid[len(PREFIX) :]
            require(
                encoded(unseal(payload))
                == encoded((expected if applied else batch)[code])
            )
        docs = "SELECT id,owner,entry,at,size,info,data FROM docs WHERE owner GLOB ? OR entry GLOB ?"
        if not applied:
            require(c.execute(docs + " LIMIT 1", (scope, scope)).fetchone() is None)
            for fid in refs:
                require(
                    not c.execute("SELECT 1 FROM docs WHERE id=?", (fid,)).fetchone()
                )
        inserted = 0
        if not applied and mode == "rw":
            for fid, (uid, meta, original, preview) in refs.items():
                info = dict(meta)
                if preview:
                    info["_preview"] = base64.b64encode(source(preview)).decode()
                c.execute(
                    "INSERT INTO docs VALUES(?,?,?,?,?,?,?)",
                    (
                        fid,
                        uid,
                        uid + ":1",
                        at,
                        meta["size"],
                        box.encrypt(encoded(info)),
                        box.encrypt(source(original)),
                    ),
                )
                inserted += 1
            for code, record in expected.items():
                uid = PREFIX + code
                require(
                    c.execute(
                        "UPDATE records SET payload=? WHERE owner=? AND id=?",
                        (box.encrypt(encoded(record)), uid, uid + ":1"),
                    ).rowcount
                    == 1
                )
            applied = True
        verified = 0
        if applied:
            for fid, uid, rid, t, size, info, data in c.execute(docs, (scope, scope)):
                owner, meta, original, preview = refs[fid]
                require(
                    uid == owner
                    and rid == uid + ":1"
                    and t == at
                    and size == meta["size"]
                )
                info = unseal(info)
                view = info.pop("_preview", None)
                require(
                    encoded(info) == encoded(meta)
                    and sha(box.decrypt(data)) == original
                )
                require(
                    (sha(base64.b64decode(view, validate=True)) if view else None)
                    == preview
                )
                verified += 1
            require(verified == len(refs))
            for code, record in expected.items():
                (payload,) = c.execute(
                    "SELECT payload FROM records WHERE id=?", (PREFIX + code + ":1",)
                ).fetchone()
                require(encoded(unseal(payload)) == encoded(record))
        if inserted:
            c.commit()
        return dict(
            owners=len(batch),
            withFiles=sum(bool(v["files"]) for v in expected.values()),
            files=len(refs),
            inserted=inserted,
            verified=verified,
        )
    finally:
        c.close()


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    mutually = parser.add_mutually_exclusive_group(required=True)
    for name in ("check", "apply", "verify"):
        mutually.add_argument(
            "--" + name, action="store_const", dest="action", const=name
        )
    parser.add_argument("batch", type=Path)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    batch = prepare(args.batch.read_bytes())
    keyfile = (
        os.getenv("PROFILE_KEY_FILE")
        or Path(os.environ["CREDENTIALS_DIRECTORY"]) / "profile-key"
    )
    with args.bundle.open("rb") as stream:
        require(
            hashlib.file_digest(stream, "sha256").hexdigest()
            == args.sha256
            == ORIGINALS
        )
        stream.seek(0)
        with zipfile.ZipFile(stream) as z:
            print(
                json.dumps(
                    sync(
                        Path(os.environ["PROFILE_DATA"]) / "vault.sqlite",
                        Path(keyfile).read_bytes().strip(),
                        batch,
                        z,
                        args.action,
                    )
                )
            )


if __name__ == "__main__":
    main()
