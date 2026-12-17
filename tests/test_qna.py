"""教师回答与出处分离，六类分别核验。"""

import json
import os
import re
from pathlib import Path

import pytest

from tools.build_qna import PICKS, ROOT, read_copy, render


def test_parent_copy():
    rows = json.loads((ROOT / "qna.json").read_text(encoding="utf-8"))
    assert rows == read_copy()
    doc = (ROOT / "QNA.md").read_text(encoding="utf-8")
    public = doc + json.dumps(rows, ensure_ascii=False)
    assert not re.search(r"话术库|讲述人|原库编号|卢叔|韩老师|LUX\d+|Q\d{3}-", public)
    assert all(len(r["for"]) == 1 for r in rows)
    assert all(set(r) == {"q", "a", "for"} for r in rows)
    assert all(r["q"].endswith("？") and r["a"].strip() for r in rows)
    assert len(rows) == len(PICKS) == len(set(r["q"] for r in rows))
    from collections import Counter
    from roles import ROLES

    counts = Counter(r["for"][0] for r in rows)
    assert set(counts) == set(ROLES)
    assert counts == {
        "ADHD": 54,
        "谱系": 35,
        "2E": 31,
        "边缘智力": 42,
        "读写障碍": 28,
        "天赋": 27,
    }
    assert not any(w in doc for w in ("双分型", "交叉问题", " × "))


def test_sources_are_internal():
    index = json.loads((ROOT / "tools/qna_sources.json").read_text(encoding="utf-8"))
    assert len(index) == len(PICKS)
    assert not (ROOT / "static/qna_sources.json").exists()
    for item, (_, q, *picks) in zip(index, PICKS):
        assert item["question"] == q and picks
        assert [s["id"] for s in item["sources"]] == [
            pick if isinstance(pick, str) else pick[0] for pick in picks
        ]
        assert all(s["speaker"] and len(s["sha256"]) == 64 for s in item["sources"])


def test_source_match():
    source = os.getenv("TRI_SPEECH_LIBRARY")
    if not source:
        pytest.skip("正式话术库仅在维护机核验")
    for name, expected in render(Path(source)).items():
        assert (ROOT / name).read_text(encoding="utf-8") == expected
