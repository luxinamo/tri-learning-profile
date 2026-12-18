"""Verify contacts or restore their legacy format during an offline code rollback."""

import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys

from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app  # noqa: E402


def verify(c):
    entries = {}
    for key, stored, linked in c.execute(
        "SELECT lookup, number, EXISTS(SELECT 1 FROM owners WHERE phone=lookup) FROM contacts"
    ):
        if not linked:
            raise ValueError("联系人无关联家庭")
        entries[key] = (app.contact_number(key, stored), isinstance(stored, bytes))
    return entries


def run(path, restore=False):
    mode = "rw" if restore else "ro"
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=10)
    try:
        with db:
            if restore:
                db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE" if restore else "BEGIN")
            before = verify(db)
            if restore:
                db.executemany("UPDATE contacts SET number=? WHERE lookup=?",
                               ((n, k) for k, (n, sealed) in before.items() if sealed))
                if verify(db) != {k: (n, False) for k, (n, _) in before.items()}:
                    raise ValueError("联系人回退校验不符")
        encrypted = sum(sealed for _, sealed in before.values())
        return dict(rows=len(before), encryptedBefore=encrypted, restored=encrypted if restore else 0)
    finally:
        db.close()


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--restore-for-rollback", action="store_true")
    args = parser.parse_args()
    app.KEY = app.credential("PROFILE_KEY_FILE", "profile-key").encode()
    app.BOX = Fernet(app.KEY)
    print(json.dumps(run(app.HOME / "vault.sqlite", args.restore_for_rollback)))
