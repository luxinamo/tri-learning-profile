"""Synthetic model packets only. Unit coverage is independent of the speech library."""
import pytest
from speech_guard import permits_script, validate_batch


@pytest.mark.parametrize("flags,expected", [
    (dict(accept=True, scale="four-v2"), True),
    (dict(accept=False, scale="four-v2"), False),
    (dict(accept=True, scale="four-v1", ai=False), False),
    (dict(accept=True, scale="four-v1"), False),
    (dict(accept=True, scale="four-v1", ai=True), True),
    (dict(accept=True, scale="four-v1", ai=1), False),
    (dict(accept=True, ai=True), False),
])
def test_before_projection(flags, expected):
    assert permits_script(dict(answers=flags)) is expected


def test_imported_simulation_records_permitted_without_family_consent():
    sim_answers = {"scale": "four-v1", "scores": {}}
    assert permits_script({"answers": sim_answers, "simulation": {"scores": {}}}) is True
    assert permits_script({"answers": sim_answers, "archive": {"dob": "2016-01-01"}}) is True
    # Legacy 0-10 records (no four-v1/four-v2 scale) remain unsupported even with archive
    assert permits_script({"answers": {"scores": {}}, "simulation": {"scores": {}}}) is False


CHUNK = [dict(id=i, paragraphs=[dict(index=0), dict(index=1)]) for i in ("a", "b")]
FACTS = {"F1": "分心，生活任务，严重"}
YES = dict(entryId="a", confidence="high", highGrade="medium", keepParagraphs=[1],
           evidenceIds=["F1"])
NO = dict(entryId="b", confidence="low")


def test_preserve_sources_and_full_coverage():
    answer = validate_batch(dict(evaluations=[NO, YES]), CHUNK, FACTS)
    assert [r["entryId"] for r in answer] == ["a", "b"]
    assert answer[0]["evidence"] == [FACTS["F1"]]
    assert answer[0]["keepParagraphs"] == [1]
    both = validate_batch(dict(evaluations=[dict(YES, keepParagraphs=[1, 0]), NO]), CHUNK, FACTS)
    assert both[0]["keepParagraphs"] == [0, 1]
    low = validate_batch(dict(evaluations=[dict(NO, entryId="a"), NO]), CHUNK, FACTS)
    assert len(low) == 2 and all(row["confidence"] == "low" for row in low)


@pytest.mark.parametrize("replies", [
    [], [YES], [YES, YES], [YES, NO, NO], [YES, dict(NO, entryId="outside")],
    [YES, dict(NO, keepParagraphs=[0])], [dict(YES, highGrade="other"), NO],
    [dict(YES, confidence="other"), NO], [dict(YES, evidence=["虚构事件"]), NO],
    [dict(YES, types=[]), NO], [{k:v for k,v in YES.items() if k != "keepParagraphs"}, NO],
    *[[dict(YES, keepParagraphs=x), NO] for x in
      ([], [999], [0, 2], [0, 0], [-1], [False], ["1"], None)],
    *[[dict(YES, evidenceIds=x), NO] for x in
      ([], ["F2"], ["F1", "F1"], ["F1", "F2"], [True], "F1")],
])
def test_incomplete_or_invented_data_cannot_select_text(replies):
    with pytest.raises(ValueError):
        validate_batch(dict(evaluations=replies), CHUNK, FACTS)
