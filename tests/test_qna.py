"""公开稿与出处分离，历史位置和交叉匹配保持一致。"""
import json
import os
import re
from pathlib import Path

import pytest

from tools.build_qna import PICKS, ROOT, read_copy, render


def test_parent_copy():
    rows = json.loads((ROOT / "static/qna.json").read_text(encoding="utf-8"))
    assert rows == read_copy()
    doc = (ROOT / "QNA.md").read_text(encoding="utf-8")
    public = doc + json.dumps(rows, ensure_ascii=False)
    assert not re.search(r"话术库|讲述人|原库编号|卢叔|韩老师|LUX\d+|Q\d{3}-", public)
    assert sum(len(r["for"]) == 2 for r in rows) == 7
    assert all(set(r) == {"q", "a", "for"} for r in rows)
    assert all(r["q"].endswith("？") and r["a"].strip() for r in rows)
    assert len(rows) == len(PICKS) == len(set(r["q"] for r in rows))
    assert [r["for"] for r in rows[:21]] == (
        [["2E"]] * 3 + [["边缘智力"]] * 2 + [["ADHD"]] * 2 + [["谱系"]] * 3
        + [["读写障碍"]] * 2 + [["天赋"]] * 2
        + [["2E", "读写障碍"], ["谱系", "读写障碍"], ["边缘智力", "读写障碍"],
           ["谱系", "2E"], ["2E", "边缘智力"], [], []]
    )
    assert [r["for"] for r in rows[21:]] == [
        ["ADHD"], ["ADHD"], ["读写障碍"], ["2E"], ["谱系"], ["天赋"], ["边缘智力"],
        ["2E", "读写障碍"], ["谱系", "2E"], ["边缘智力"], ["天赋"]
    ]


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
