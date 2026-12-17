"""家长问答与原始选段、历史匹配位置一致。"""
import json
import os
from pathlib import Path

import pytest

from tools.build_qna import PICKS, ROOT, render


def test_public_excerpts():
    rows = json.loads((ROOT / "static/qna.json").read_text(encoding="utf-8"))
    doc = (ROOT / "QNA.md").read_text(encoding="utf-8")
    assert len(rows) == len(PICKS) == len(set(r["q"] for r in rows))
    assert [r["for"] for r in rows[:21]] == (
        [["2E"]] * 3 + [["边缘智力"]] * 2 + [["ADHD"]] * 2 + [["谱系"]] * 3
        + [["读写障碍"]] * 2 + [["天赋"]] * 2
        + [["2E", "读写障碍"], ["谱系", "读写障碍"], ["边缘智力", "读写障碍"],
           ["谱系", "2E"], ["2E", "边缘智力"], [], []]
    )
    for row, (label, question, *picks) in zip(rows, PICKS):
        assert set(row) == {"q", "a", "refs", "for", "speakers"}
        assert row["q"] == question and " × ".join(row["for"]) == label
        assert row["refs"] == [p if isinstance(p, str) else p[0] for p in picks]
        assert len(row["refs"]) == len(set(row["refs"]))
        parts = row["a"].split("\n\n")
        assert len(parts) == len(picks) == len(row["speakers"])
        assert f"## {label or '通用'}　{question}\n" in doc
        for part, who, key in zip(parts, row["speakers"], row["refs"]):
            assert part and who and key
            assert f"> {part}\n\n《话术库》 · {who} · {key}\n" in doc


def test_source_match():
    source = os.getenv("TRI_SPEECH_LIBRARY")
    if not source:
        pytest.skip("正式话术库仅在维护机核验")
    for name, expected in render(Path(source)).items():
        assert (ROOT / name).read_text(encoding="utf-8") == expected
