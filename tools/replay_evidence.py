"""Offline evidence-only replay, frozen December cohort. No model or database client."""

import argparse
import csv
import hashlib
import io
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from advice import parse_artwork, unique_fields
from evidence import artwork_signals
from patterns import ORDER
from profile_review import Observations, Review, project_archive
from rules import FLAGS, W4, W5, B, E, R, CONTEXTS, TASKS, ITEMS, CURRENT
from strategy import report_fields, complete
from tools.import_assessments import ImportReview

SHA = {
    "deep-original-20261218/SHA256SUMS": "7ea2601fa1bee3d0030c839d9aa40712cb1acad8d8127bc656cd7c94bd92ded0",
    "intake-20261218/batch.json": "4e64ca3e76bb5debd336217104ec56b2e13dfe7163d1ad5983881e90e59e909e",
    "reassess-20261218/evidence.json": "bd62b0167145e5d7c371cac373ceb862e1ab29a54a94b0ab6722babc71d3523e",
    "reassess-20261218/逐份核对.csv": "2254fee5fb29dc719bbf030458633d2aaf50b30c930ae4288a4f8e80fc38e816",
    "art-reading-20261218/SHA256SUMS": "ce029cd6a1ce7364be6ab9a1515023cfe99576d333efb8654fd5b33d0127b733",
}
CODES = [f"P{i:03}" for i in range(1, 171)]
DX = "确诊ADHD"
NAMES = W4 + W5[1:3]
ENGLISH = [
    "Verbal Comprehension",
    "Perceptual Reasoning",
    "Working Memory",
    "Processing Speed",
    "Visual Spatial",
    "Fluid Reasoning",
]
SHORT = ["VCI", "PRI", "WMI", "PSI", "VSI", "FRI"]
COLUMNS = {"合成分数", "合成分", "主指数合成分", "指数分数", "COMPOSITESCORE"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def checked(base, path, hashes=SHA):
    data = (base / path).read_bytes()
    require(digest(data) == hashes[path], "摘要不符 " + path)
    return data


def clean(s):
    return re.sub(r"\s+", "", s).upper().replace("/", "／")


def indices(page):
    if clean(page.get("column") or "") not in COLUMNS:
        return {}
    table = {}
    for title, score in page.get("indices", {}).items():
        label = clean(title).removesuffix("指数")
        for name, eng, short in zip(NAMES, ENGLISH, SHORT, strict=True):
            if label in {
                name,
                clean(eng),
                short,
                clean(eng) + "INDEX",
                clean(eng) + "INDEX(" + short + ")",
            }:
                if isinstance(score, str):
                    # Some second reads repeat the row name inside the cell.
                    # Reject mismatched names, decimal values, ranges and mixed columns.
                    cell = re.fullmatch(
                        rf"(?:(?:{name}(?:指数)?|{short})\s*[:：]?\s*)?([1-9][0-9]{{1,2}})",
                        score.strip(),
                    )
                    if not cell:
                        return {}
                    score = int(cell[1])
                if type(score) is not int or not 30 <= score <= 170 or name in table:
                    return {}
                table[name] = score
    if not any(table.keys() <= set(v) for v in (W4, W5)):
        return {}
    return table


def report_pair(first, second):
    """Conservative replay filter, not a replacement for confirmation by a reader."""
    rx = {"indices": {}, "flags": []}
    if not second:
        return rx, False
    titles = clean(
        " ".join(str(p.get(k) or "") for p in (first, second) for k in ("t", "type"))
    )
    if re.search(r"韦氏|WISC|WECHSLER", titles) and not re.search(
        r"非韦氏|幼儿|学龄前|WPPSI|成人|WAIS|估计值|简版|剖析图", titles
    ):
        left = indices(first)
        if left and left == indices(second):
            rx["indices"] = left

    def flags(p):
        return {clean(x) for x in p.get("flags", [])}

    agreement = flags(first) & flags(second)
    if re.search(
        r"待查|疑似|待排|不排除|未达|不符合|倾向|转述|可能|尚未确诊",
        "".join(str(p.get("e") or "") for p in (first, second)),
    ):
        agreement.clear()
    if DX in flags(first) | flags(second) and clean(FLAGS[0]) in flags(first) | flags(
        second
    ):
        agreement.difference_update({DX, clean(FLAGS[0])})
    rx["flags"] = [x for x in FLAGS if clean(x) in agreement]
    return rx, DX in agreement


def work(page, location):
    a, b = page.get("a"), page.get("b")
    if all(type(n) is int and 0 <= n <= 10 for n in (a, b)):
        return {"valid": True, "complexity": a, "detail": b, "location": location}


def load_sealed(base, counts):
    root = base / "deep-original-20261218"
    manifest = checked(base, "deep-original-20261218/SHA256SUMS")
    hashes = {
        name: sha
        for sha, name in (
            line.split("  ", 1) for line in manifest.decode().splitlines()
        )
    }

    def read(name):
        return json.loads(checked(root, name + ".json", hashes))

    files = read("originals")
    first, again = read("requests"), read("check-requests")

    def response(name, key, requests):
        raw = read(name + "/" + key)
        require(
            raw["http"] == 200
            and raw["request"] == requests[key]
            and raw["model"] == "deepseek-flash",
            "读取回执不匹配",
        )
        counts[name] += 1
        return json.loads(raw["raw"])

    seen = set()
    by_code = defaultdict(list)
    for fid, f in files.items():
        code, kind = f["p"], f["kind"]
        require(
            code in CODES
            and f["fid"] == fid
            and kind in ("art", "report")
            and f["ext"].lower() in {"pdf", "jpg", "jpeg", "png", "doc", "docx", "webp"}
            and f["pages"] > 0,
            "不在本次原件范围",
        )
        pages = []
        counts[kind + "Files"] += 1
        for number in range(1, f["pages"] + 1):
            key = f"{fid}-{number:03}"
            sources = [x for x in ("pass1", "pass2") if f"{x}/{key}.json" in hashes]
            require(len(sources) == 1 and key not in seen, "缺页或重复页")
            seen.add(key)
            raw = response(sources[0], key, first)
            secondary = response("double", key, again) if key in again else None
            require(secondary is None or kind == "report", "复读页类型不符")
            loc = (
                ("报告" if kind == "report" else "作品")
                + str(f["n"])
                + "第"
                + str(number)
                + "页"
            )
            pages.append((loc, raw, secondary))
            counts[kind + "Pages"] += 1
        by_code[code].append((f, pages))
    require(
        seen == set(first)
        and again.keys() <= seen
        and (len(files), len(by_code), len(first), len(again))
        == (1442, 153, 2028, 372),
        "本批人数、文件或页数不符",
    )
    return by_code


def new_art_pages(base, files):
    root = base / "art-reading-20261218"
    manifest = checked(base, "art-reading-20261218/SHA256SUMS")
    hashes = {
        name: sha
        for sha, name in (
            line.split("  ", 1) for line in manifest.decode().splitlines()
        )
    }

    def read(path):
        return json.loads(checked(root, path, hashes), object_pairs_hook=unique_fields)

    prompts = read("prompts.json")
    require(
        digest(prompts["system"].encode())
        == "2f71db10cff0b45c8211c27dfde4ce36833c01805fdb52ad425758ff51c0c192"
        and json.loads(prompts["user"]) == {"task": "作品结构与细节"},
        "作品提示不一致",
    )
    requests = read("raw-requests.json")
    expected = {
        f"{f['fid']}-{j:03}"
        for docs in files.values()
        for f, pages in docs
        if f["kind"] == "art"
        for j in range(1, len(pages) + 1)
    }
    require(len(expected) == 582 and expected == requests.keys(), "作品页数或归属不符")
    observations = {}
    for key in expected:
        row = read(f"raw/{key}.json")
        require(
            row["request"] == requests[key]
            and row["model"] == "deepseek-flash"
            and row["http"] == 200,
            "作品读图回执不一致",
        )
        obj = json.loads(row["raw"], object_pairs_hook=unique_fields)
        parsed = parse_artwork(obj, historical=True)
        require(parsed or obj.get("valid") is False, "有作品字段需要核对 " + key)
        observations[key] = parsed
    return observations


def run(form, reports=(), works=(), dx=False):
    return Review(
        form, reports, works, project_v1=True, observed=Observations(diagnosed=dx)
    ).decide()


def compare(left, right):
    return {
        "ordered": left == right,
        "exact": set(left) == set(right),
        "overlap": bool(set(left) & set(right)),
        "first": bool(left and left[:1] == right[:1]),
    }


def without_simulation(form, source, only=None):
    """Sensitivity control. Remove guesses in a copy, without inventing a low rating."""
    scores, options = form["scores"].copy(), {}
    for key in scores:
        selected = form.get("detail", {}).get(key, [])
        if only and key != only:
            options[key] = list(selected)
        elif source["scores"][key] == "模拟":
            scores[key] = None
        else:
            options[key] = [
                opt for opt in selected if source["options"][key][opt] != "模拟"
            ]
    return dict(form, scores=scores, detail={k: v for k, v in options.items() if v})


PAGE_CHECKS = {
    "report-checked-20261218/indices.json": "58c9c3aec980347615b896a1b67a891a56b1f2342d9561b8cba274fa84c5e545"
}


def page_indices(original, check):
    require(
        check.keys() == {"original", "indices", "note"}
        and check["original"] == original,
        "指标与原件不符",
    )
    ix = check["indices"]
    require(
        isinstance(ix, dict) and (not ix or complete(ix)),
        "复核只能使用完整主指数表或明确排除",
    )
    report_fields([{"indices": ix}])
    return ix


def replay(base, *, reviewed=False):
    verified = (
        json.loads(
            checked(base, next(iter(PAGE_CHECKS)), PAGE_CHECKS),
            object_pairs_hook=unique_fields,
        )
        if reviewed
        else {}
    )

    counts = Counter()
    files = load_sealed(base, counts)
    batch = json.loads(checked(base, "intake-20261218/batch.json"))
    require([r["code"] for r in batch] == CODES, "问卷编号不符")
    pictures = new_art_pages(base, files)
    old_dx = set(
        json.loads(checked(base, "reassess-20261218/evidence.json"))[
            "attentionDiagnosis"
        ]
    )
    results, log = {}, []
    for row in batch:
        code = row["code"]
        form = dict(row["answers"], accept=True, ai=False, imageConsent=False)
        projected = project_archive(form)
        counts["known"] += sum(v is not None for v in projected["scores"].values())
        counts["unknown"] += sum(v is None for v in projected["scores"].values())
        reports, works, refs, previous_reads = [], [], [], []
        dx = prior_dx = False
        local = Counter()
        for f, pages in files.get(code, ()):
            key = digest(("survey-v5:" + code + ":" + f["raw"]).encode())[:32]
            prior_dx |= f["kind"] == "report" and key in old_dx
            valid = high = detail = structure = repeated = False
            local[f["kind"]] += 1
            for number, (location, raw, again) in enumerate(pages, 1):
                if f["kind"] == "art":
                    old = work(raw, location)
                    if old:
                        previous_reads.append(old)
                    w = pictures[f"{f['fid']}-{number:03}"]
                    state = "未识别为可评作品"
                    if w:
                        works.append(dict(w, location=location))
                        valid = True
                        tags = artwork_signals(w)
                        state = f"结构 {w['complexity']}，细节 {w['detail']}，" + JOIN(
                            w["features"]
                        )
                        if tags:
                            refs.append(location)
                            high = True
                            detail |= w["detail"] >= 8
                            structure |= w["complexity"] >= 8
                            repeated |= "重复单元" in w["features"]
                else:
                    rx, positive = report_pair(raw, again)
                    check = verified.pop(f"{f['fid']}-{number:03}", None)
                    if check:
                        rx["indices"] = page_indices(f["raw"], check)
                        local["reviewed"] += 1
                    dx |= positive
                    any_ix = any(p.get("indices") for p in (raw, again or {}))
                    any_flag = any(p.get("flags") for p in (raw, again or {}))
                    picked = bool(positive or rx["flags"])
                    local["ix"] += bool(rx["indices"])
                    local["flag"] += picked
                    local["ixPending"] += bool(
                        any_ix and not rx["indices"] and not check
                    )
                    local["flagPending"] += any_flag and not picked
                    if rx["indices"] or rx["flags"]:
                        reports.append(rx)
                    if rx["indices"] or picked:
                        refs.append(location)
                    state = (
                        "同页指数一致"
                        if rx["indices"]
                        else "指数待核"
                        if any_ix
                        else ""
                    )
                    if check:
                        state = "核对原页，" + check["note"]
                    state += " 结论一致" if picked else " 结论待核" if any_flag else ""
                    state = state.strip() or "无可取分项或结论"
                log.append((code, location, state))
            local["validArt"] += valid
            local["highArt"] += high
            local["rich"] += detail
            local["complex"] += structure
            local["repetition"] += repeated
            local["both"] += detail and structure
            local["patternOnly"] += repeated and not (detail or structure)
        local["priorDx"] += prior_dx
        local["validArtPages"] += len(works)
        answers = run(form)
        baseline = ImportReview(
            form,
            row["verifiedReports"],
            row["works"],
            observed=Observations(diagnosed=prior_dx),
            project_v1=True,
        ).decide()
        no_art = run(form, reports, (), dx)
        earlier = run(form, reports, previous_reads, dx)
        numeric = run(form, reports, [dict(w, features=[]) for w in works], dx)
        reread = run(form, reports, works, dx)
        # Separate additive control. Existing verified report scores
        # take priority. Never fill a missing index from another sheet.
        original = row["verifiedReports"]
        has_block = bool(report_fields(original)[1])
        additions = [dict(r, indices={}) for r in reports] if has_block else reports
        supplemented = run(form, original + additions, works, prior_dx or dx)
        factual = run(without_simulation(form, row["source"]), reports, works, dx)
        interest = run(
            without_simulation(form, row["source"], "absorb"), reports, works, dx
        )
        local["guessInterest"] += row["source"]["scores"]["absorb"] == "模拟" and form[
            "scores"
        ]["absorb"] in (3, 4)
        require(reread["art"] == bool(local["highArt"]), "作品条件未正确执行")
        local["artUsable"] += reread["art"]
        local["artSupport"] += any(
            "art" in w["other"]
            for group in reread["steps"]["support"].values()
            for w in group
        )
        local["artMarginal"] += reread["types"] != no_art["types"]
        local["patternMarginal"] += reread["types"] != numeric["types"]
        local["artCandidate"] += (
            reread["steps"]["signals"] != no_art["steps"]["signals"]
        )
        require(
            local["artMarginal"] <= local["artSupport"] <= local["artUsable"],
            "作品归因不符",
        )
        local["conflict"] += reread["steps"]["ability"] == "conflict"
        s = projected["scores"]
        bits = reread["steps"]["signals"]
        require(len(bits) == 6 and "model" not in reread["steps"], "不应存在模型分型")
        if s["read"] in (3, 4) and s["write"] in (3, 4):
            local["bothHigh"] += 1
            require(bits[4] == 1, "漏掉读写双高")
        if (bits[1] or bits[2]) and bits[4]:
            local["priority"] += 1
            require(reread["types"] == [B if bits[2] else E, R], "能力与读写次序错误")
        counts.update(local)
        counts.update({k + "People": 1 for k, v in local.items() if v})
        results[code] = {
            "form": answers,
            "baseline": baseline,
            "reread": reread,
            "no_art": no_art,
            "earlier": earlier,
            "numeric": numeric,
            "supplemented": supplemented,
            "factual": factual,
            "interest": interest,
            "counts": dict(local),
            "refs": refs,
        }
    require(counts["priorDx"] == len(old_dx) == 1 and len(log) == 2028, "校验未通过")
    require(not verified, "原页复核清单有未用项")
    return results, log, counts


ARMS = {
    "form": "只用问卷",
    "baseline": "上次后台",
    "no_art": "问卷和重读报告",
    "earlier": "上一轮遮挡版读数套用新规则",
    "numeric": "作品只看两项分数",
    "reread": "问卷与逐页证据",
    "supplemented": "保留已核再补证",
    "interest": "仅去除猜填的兴趣专注",
    "factual": "去除模拟评分及选项",
}
JOIN = "、".join


def scoring(base, frozen):
    # The comparison uses only the ID and the two reference columns.
    data = checked(base, "reassess-20261218/逐份核对.csv").decode("utf-8-sig")
    reference = list(csv.DictReader(io.StringIO(data)))
    require([r["评测编号"] for r in reference] == CODES, "对照顺序不符")
    history = {}
    for r in reference:
        code = r["评测编号"]
        labels = r["历史分组"].split("、")
        require(set(labels) <= set(ORDER), "对照方向未知")
        history[code] = labels
        require(
            r["本轮最终分型"] == JOIN(frozen[code]["baseline"]["types"]),
            "未复原原有分型 " + code,
        )
    require(Counter(map(len, history.values())) == {1: 129, 2: 41}, "参照人数不一致")
    metrics = {}
    for name in ARMS:
        stats, details = Counter(), {}
        for code, r in frozen.items():
            target, result = history[code], r[name]
            tags = result["types"]
            paired = compare(tags, target)
            stats.update(paired)
            stats["empty"] += not tags
            for prior in ("form", "baseline", "reread", "no_art", "earlier"):
                same = compare(r[prior]["types"], target)["exact"]
                stats["gain_" + prior] += paired["exact"] and not same
                stats["loss_" + prior] += not paired["exact"] and same
                stats["changes_" + prior] += tags != r[prior]["types"]
                stats["candidate_changes_" + prior] += (
                    result["steps"]["signals"] != r[prior]["steps"]["signals"]
                )
        for i, label in enumerate(ORDER):
            expected = {k for k, t in history.items() if label in t}
            selected = {k for k, r in frozen.items() if label in r[name]["types"]}
            matched = {k for k, r in frozen.items() if r[name]["steps"]["signals"][i]}
            details[label] = {
                "reference": len(expected),
                "candidate": len(matched),
                "selected": len(selected),
                "same": len(expected & selected),
                "eligible": len(expected & matched),
            }
        metrics[name] = {"total": dict(stats), "by_type": details}
    return history, metrics


def save_csv(path, header, rows):
    with path.open("x", encoding="utf-8-sig", newline="") as fp:
        out = csv.writer(fp)
        out.writerow(header)
        out.writerows(rows)


def encoded(obj):
    return json.dumps(
        obj, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode()


def contributions(form, result):
    """Count each selected answer at most once per retained type and person."""
    paths = defaultdict(set)
    for label, witnesses in result["steps"]["support"].items():
        require(label in result["types"], "引用了未保留的候选")
        for w in witnesses:
            for key in w["items"]:
                context = int(key.endswith("Life"))
                item = key.removesuffix("Life")
                require(form["scores"][item] is not None, "缺失评分不能贡献")
                paths[item, ""].add(label)
                if item in TASKS and form["scores"][item] in (3, 4):
                    choice = CONTEXTS[context]
                    require(choice in form["detail"][item], "引用了未选择的任务场景")
                    paths[item, choice].add(label)
            for item, option in w["options"]:
                require(option in form["detail"][item], "引用了未选择的子项")
                paths[item, option].add(label)
    return paths


def tally(base, results):
    votes = defaultdict(Counter)
    for row in json.loads(checked(base, "intake-20261218/batch.json")):
        form = project_archive(
            dict(row["answers"], accept=True, ai=False, imageConsent=False)
        )
        paths = contributions(form, results[row["code"]]["reread"])
        for pair, labels in paths.items():
            votes[pair]["any"] += 1
            votes[pair].update(labels)
    rows = []
    for item, spec in ITEMS.items():
        if item not in CURRENT:
            continue
        name = TASKS.get(item, spec["text"])
        for option in ["", *(CONTEXTS if item in TASKS else spec.get("choices", []))]:
            c = votes.pop((item, option), Counter())
            rows.append([name, option or "主项评分", c["any"], *(c[t] for t in ORDER)])
    require(not votes and len(rows) == 69, "题目或选项清单不完整")
    return rows


def execute(base, out, *, reviewed=False):
    results, log, counts = replay(base, reviewed=reviewed)
    out.mkdir(mode=0o700, parents=False, exist_ok=False)
    sealed = out / "规则输出.json"
    sealed.write_bytes(encoded(results))
    saved = sealed.read_bytes()
    require(saved == encoded(results), "封存不完整")
    history, metrics = scoring(base, json.loads(saved))
    summary = {
        "counts": dict(counts),
        "metrics": metrics,
        "evidenceHash": digest(saved),
        "inputs": SHA | PAGE_CHECKS if reviewed else SHA,
    }
    (out / "汇总.json").write_bytes(encoded(summary))
    save_csv(
        out / "他评贡献.csv",
        ["题目", "项目", "贡献最终分型人数", *ORDER],
        tally(base, results),
    )
    save_csv(out / "逐页核对.csv", ["编号", "原件页码", "核对结果"], log)
    save_csv(
        out / "逐人对照.csv",
        [
            "编号",
            "历史分组",
            *ARMS.values(),
            "重读与后台差异",
            "重读候选",
            "重读保留依据",
            "报告与达标作品页码",
            "重读极差",
            "不同指数组待核",
            "有读数待核的页数",
            "有结论待核的页数",
            "作品达标件数",
            "达标结构件数",
            "细节分达标件数",
            "重复图案件数",
            "有作品证据",
            "作品支持最终方向",
            "移除作品后分型改变",
            "单靠重复图案达标件数",
            "移除重复图案单独通路后分型改变",
            "兴趣专注高档来自猜填",
        ],
        (
            [
                k,
                JOIN(history[k]),
                *(JOIN(r[name]["types"]) or "未分型" for name in ARMS),
                "变化" if r["reread"]["types"] != r["baseline"]["types"] else "相同",
                JOIN(z["name"] for z in r["reread"]["steps"]["checks"] if z["matched"]),
                " / ".join(
                    t + "　" + JOIN(i["rule"] for i in why)
                    for t, why in r["reread"]["steps"]["support"].items()
                ),
                JOIN(r["refs"]),
                JOIN(map(str, r["reread"]["steps"]["delta"])),
                *[
                    r["counts"].get(key, 0)
                    for key in (
                        "conflict",
                        "ixPending",
                        "flagPending",
                        "highArt",
                        "complex",
                        "rich",
                        "repetition",
                        "artUsable",
                        "artSupport",
                        "artMarginal",
                        "patternOnly",
                        "patternMarginal",
                        "guessInterest",
                    )
                ],
            ]
            for k, r in results.items()
        ),
    )
    save_csv(
        out / "六步核对.csv",
        ["编号", "方向", "候选", "最终保留", "规则检查"],
        (
            [k, z["name"], int(z["matched"]), int(z["kept"]), z["reason"]]
            for k, r in results.items()
            for z in r["reread"]["steps"]["checks"]
        ),
    )
    print(
        "原有分型复原",
        len(results),
        "逐页核对",
        len(log),
        "重读规则输出",
        digest(saved),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="新的私有目录")
    parser.add_argument(
        "--reviewed",
        action="store_true",
        help="采用已对照完整原页的分数，保留模型原始回包",
    )
    args = parser.parse_args()
    os.umask(0o077)
    store = Path.home() / "Library/Application Support/tri-learning-profile/review-data"
    execute(store, args.output, reviewed=args.reviewed)
