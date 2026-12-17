"""Synthetic checks only. No provider credential or external traffic."""

import json
import runpy
import subprocess
import sys

import pytest

from rules import ITEMS, OPT, W4
from strategy import PROMPT, normalize
from tools import runner_template as worker
from tools.assess_profiles import blind, replay
from tools.freeze_blind import freeze


def row(key="private-pairing-token"):
    fields = {
        k: OPT[k][-1]
        for k in ("hand", "schoolType", "schoolLevel", "quiz", "attention")
    }
    return {
        "key": key,
        "answers": {
            **fields,
            "scores": dict.fromkeys(ITEMS, 5),
            "detail": {k: v["choices"] for k, v in ITEMS.items() if v["choices"]},
            "math": OPT["grades"][1],
            "chinese": OPT["grades"][4],
            "accept": True,
            "ai": False,
        },
    }


def response(delta):
    return {**dict.fromkeys(worker.TAGS, 0), "注意": 1, "delta": delta}


def test_worker_is_standalone_and_only_questionnaire_is_sent(tmp_path):
    models = [row("pair-a"), row("pair-b")]
    models[0]["verifiedReports"] = [{"indices": dict.fromkeys(W4, 100)}]
    out = tmp_path / "freeze"
    meta = freeze(models, out)
    assert sorted(f.name for f in out.iterdir()) == ["blind.json", "run_blind.py"]
    assert out.stat().st_mode & 0o777 == 0o700
    assert all(not (f.stat().st_mode & 0o077) for f in out.iterdir())
    payload = (out / "blind.json").read_bytes()
    assert payload == blind(models)
    data = json.loads(payload)
    assert data["prompt"] == PROMPT
    assert [item["指数差"] for item in data["items"]] == [[0], []]
    assert all(list(item)[-1] == "指数差" for item in data["items"])
    for f in out.iterdir():
        assert all(
            token not in f.read_text() for token in ["pair-a", "pair-b", str(tmp_path)]
        )
    body = json.loads(worker.request_data(PROMPT, data["items"][1]))
    assert len(body["messages"]) == 2 and body["temperature"] == 0
    assert json.loads(body["messages"][1]["content"]) == data["items"][1]
    assert "韦氏" not in body["messages"][1]["content"]
    args = [sys.executable, "-I", "-B", str(out / "run_blind.py"), "--check"]
    assert json.loads(subprocess.check_output(args, env={})) == meta
    assert not (out / "predictions.json").exists()
    with pytest.raises(FileExistsError):
        freeze(models, out)
    (out / "blind.json").write_bytes(payload + b" ")
    wrong = subprocess.run(args, env={}, check=False, capture_output=True)
    assert wrong.returncode and b"pair-a" not in wrong.stderr


@pytest.mark.parametrize(
    "change",
    [
        {"student": "private"},
        {"legacy": {"strength": True}},
        {"targets": ["2E"]},
        {"verifiedReports": [{"indices": {}, "source": "private"}]},
        {"verifiedReports": [{"flags": ["freeform"]}]},
        {"works": [{"valid": True, "text": "private"}]},
    ],
)
def test_reject_extra_fields(tmp_path, change):
    with pytest.raises(ValueError):
        freeze([{**row(), **change}], tmp_path / "out")
    assert not list(tmp_path.iterdir())


def test_reject_personal_details_and_foreign_choices(tmp_path):
    for update in (
        {"med": "private"},
        {"dob": "2011-01-01"},
        {"detail": {"read": ["不得外发"]}},
    ):
        sample = row()
        sample["answers"].update(update)
        with pytest.raises(ValueError):
            freeze([sample], tmp_path / "out")


def test_limit_and_pairing(tmp_path):
    for rows, limit in (
        ([], 1),
        ([row()], 0),
        ([row()], 171),
        ([row("x"), row("y")], 1),
        ([row(), row()], 2),
    ):
        with pytest.raises(ValueError):
            freeze(rows, tmp_path / "out", limit)
    assert not list(tmp_path.iterdir())


def test_worker_revalidates_fields_and_derived_values(tmp_path):
    out = tmp_path / "freeze"
    freeze([row()], out)
    seal = runpy.run_path(str(out / "run_blind.py"))["SEAL"]
    item = json.loads((out / "blind.json").read_bytes())["items"][0]
    for update in (
        {"extra": "private"},
        {"指数差": [0]},
        {"指数差": [False]},
        {"项间差": {"读题减听后处理": 0}},
        {"勾选读题": ["private"]},
        {"计算": True},
    ):
        item2 = {**item, **update}
        item2["指数差"] = item2.pop("指数差")
        with pytest.raises(ValueError):
            worker.check_item(item2, seal)
    item.pop("指数差")
    with pytest.raises(ValueError):
        worker.check_item(item, seal)


@pytest.mark.parametrize(
    "raw", ["[] trailing", '{"a":1,"a":2}', "NaN", "Infinity", "1e99999"]
)
def test_non_json_and_duplicates(raw):
    with pytest.raises(ValueError):
        worker.strict_json(raw)


@pytest.mark.parametrize(
    ("change", "kind"),
    [
        ({"注意": True}, "schema"),
        ({"注意": "1"}, "schema"),
        ({"delta": [False]}, "schema"),
        ({"delta": [-1]}, "schema"),
        ({"边缘": 2}, "schema"),
        ({"delta": []}, "wrong_count"),
        ({"delta": [19]}, "wrong_delta"),
        ({"extra_private": "private_value"}, "schema"),
    ],
)
def test_reject_mismatches_and_no_free_text(change, kind):
    record = worker.inspect_result({"指数差": [20]}, {**response([20]), **change})
    assert record["response"] is None and record["error"] == kind
    assert "private" not in json.dumps(record)
    if kind == "wrong_delta":
        assert record["raw_response"]["delta"] == [19]


def test_output_order_replay_and_single_execution(tmp_path, monkeypatch):
    rows = [row(str(i)) for i in range(7)]
    for i, r in enumerate(rows):
        r["answers"]["scores"]["calc"] = i + 1
    out = tmp_path / "batch"
    meta = freeze(rows, out)
    data = json.loads((out / "blind.json").read_bytes())
    seen = []

    def one(prompt, item, _secret):
        seen.append(item["计算"])
        result = response([])
        result["注意"] = int(item["计算"] % 2)
        return {
            "http": 200,
            "model": worker.MODEL,
            **worker.inspect_result(item, result),
        }

    monkeypatch.setattr(worker, "one", one)
    result = worker.run(out, meta, PROMPT, data["items"], None)
    assert result["calls_this_run"] == len(rows) and result["retries"] == 0
    with pytest.raises(FileExistsError):
        worker.run(out, meta, PROMPT, data["items"], None)
    assert sorted(seen) == list(range(1, 8))
    results = json.loads((out / "predictions.json").read_bytes())
    assert [r["response"]["v"][0] for r in results["predictions"]] == [
        1,
        0,
        1,
        0,
        1,
        0,
        1,
    ]
    assert all(
        normalize(r["raw_response"]) == r["response"] for r in results["predictions"]
    )
    assert [r["key"] for r in replay(rows, results)] == [x["key"] for x in rows]
    assert not (out / "predictions.tmp").exists()


def test_stop_after_first_transport_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(
        worker, "one", lambda *a: {"http": 503, "response": None, "error": "http"}
    )
    result = worker.run(tmp_path, {"n": 2}, PROMPT, [{}, {}], None)
    assert result["calls_this_run"] == 1 and result["retries"] == 0
    assert (
        json.loads((tmp_path / "predictions.json").read_text())["predictions"][1][
            "error"
        ]
        == "not_sent"
    )
