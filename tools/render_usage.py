"""Render an offline, aggregate-only table from evidence_usage.py output."""

import argparse
import csv
import json
import os
import sys
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from rules import NAMES, TYPES
from tools.evidence_usage import FIELDS

PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>每项他评对最终分型的贡献</title>
<style>
*{box-sizing:border-box}html{color:#102f44;background:#f2f6f8;font:16px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
body{margin:0}main{max-width:1392px;margin:auto;padding:32px 36px 60px}
header{background:#0b3446;color:white;border-radius:16px;padding:28px 32px;display:grid;grid-template-columns:1.8fr 1fr 1fr;gap:32px;align-items:center}
h1{font-size:clamp(24px,2.1vw,32px);line-height:1.25;margin:4px 0 10px}header p{font-size:15px;color:#d2e8ee;margin:0}header b{display:block;color:#89eddf;font-size:34px;line-height:1.25}
header>div+div{border-left:1px solid #34616e;padding-left:28px}
h2{font-size:21px;margin:0}section{margin:22px 0 12px}p{margin:8px 0}aside{font-size:15px;color:#405e70;line-height:1.8}
nav{display:flex;align-items:center;flex-wrap:wrap;gap:8px;margin:14px 0}
button,input,select{border:1px solid #bfd0d9;background:#fff;min-height:44px;cursor:pointer;border-radius:9px;font:inherit;padding:7px 15px;color:inherit}
input{cursor:text;min-width:0;width:195px}button[aria-pressed="true"]{background:#006c64;border-color:#006c64;color:white}
button:focus-visible,select:focus-visible,input:focus-visible{outline:3px solid #0a958b;outline-offset:2px}
#number{color:#506b7a;font-size:14px;margin-right:auto;padding-left:4px}
.table{max-height:70vh;overflow:auto;border:1px solid #d6e1e6;border-radius:12px;background:white}
table{border-spacing:0;min-width:1110px;width:100%;font-size:15px;line-height:1.42}
th,td{padding:11px 8px;text-align:center;border-bottom:1px solid #e2ebee;white-space:nowrap}
thead th{background:#173d51;color:white;position:sticky;top:0;z-index:2;font-weight:550;font-size:14px}
th:first-child{text-align:left;position:sticky;left:0;white-space:normal;max-width:265px;width:22%;padding-left:16px;z-index:1}
thead th:first-child{z-index:3}
tbody th{background:#fff;font-weight:580}
td:nth-child(4){font-weight:750;color:#075a54;background:#e0f5f0}
td:nth-child(5),td:nth-child(9){border-left:1px solid #d8e6ea}
.sub th{font-weight:400;color:#39596c;background:#f8fbfc;font-size:14px}
.sub th span{display:block;font-size:12px;color:#587484}
td.zero{color:#7b909e}td.hit{font-weight:650;color:#035951}
tr:hover td,tr:hover th{box-shadow:inset 0 -2px #23a797}
details{margin-top:18px;padding:14px 18px;border-radius:12px;background:white}
summary{cursor:pointer;font-weight:650;color:#006c64}details p{font-size:15px}
#none{text-align:center;padding:35px}
@media(max-width:800px){main{padding:16px 12px}header{grid-template-columns:1fr 1fr;gap:16px;padding:20px}
header div:first-child{grid-column:1/-1}header>div+div{padding:0;border:none}header b{font-size:27px}
nav{gap:6px}button,input,select{padding:7px 10px;font-size:14px}input{flex:1;min-width:130px}
#number{order:4;width:100%;margin:0}th:first-child{width:136px;max-width:136px;padding-left:10px}table{min-width:960px;font-size:14px}
th,td{padding:9px 6px}aside{font-size:14px}.table{max-height:67vh}}
@media print{main{padding:0}body,.table{overflow:visible;background:white}.table{max-height:none;border:0}nav{display:none}tr[hidden]{display:table-row}table{min-width:0;font-size:10px}thead th,.sub th,.sub th span{font-size:10px}th,td{padding:5px 2px}th,td,header{print-color-adjust:exact}th,thead th,th:first-child{position:static}tr{break-inside:avoid}header{padding:14px}header p{font-size:11px}header b{font-size:22px}h1{font-size:20px}@page{size:landscape;margin:12mm}}
</style>
<main>
<header><div><h1>哪些回答支撑了最终分型？</h1><p>@@N 人回放 · 25 道评分题 · 45 个子选项</p></div>
<div><b>@@ALL 人</b><p>有他评分型证据</p></div>
<div><b>@@NEW 人</b><p>补录项支撑最终分型</p></div></header>
<section><h2>逐项贡献人数</h2>
<aside>同一学生同一项只计一次。右侧六列按方向分别计数，双类可同时出现。评分与勾选分开统计。<br>
未入选的方向、仅解释子型的项目计 0。移除后失去原方向的人数列在「失去」中，完整口径见表后。窄屏可左右滑动。</aside></section>
<nav aria-label="筛选"><button data-kind="all" aria-pressed="true">全部</button><button data-kind="score" aria-pressed="false">评分题</button><button data-kind="sub" aria-pressed="false">子选项</button>
<span id="number" aria-live="polite">70 项</span>
<select id="sort" aria-label="排序"><option value="0">问卷顺序</option><option value="3">贡献人数从高到低</option><option value="6">失去人数从高到低</option><option value="1">有记录人数从高到低</option></select>
<input type="search" aria-label="搜索题目或选项" placeholder="搜索题目或选项"></nav>
<div class="table" tabindex="0" role="region" aria-label="他评贡献统计">
<table><thead><tr>@@HEAD</tr></thead><tbody>@@BODY</tbody></table>
<div id="none" hidden>没有匹配的条目，请换一个关键词。</div></div>
<details open><summary>怎样读这张表</summary>
<p><b>有记录</b> 为实际有分或勾选的人数，其中来自 Dashboard 的人数单列在「补录」。补录保留原评分和原选项，无法从历史材料判断的项目仍为空。</p>
<p><b>贡献</b> 为这项被最终保留方向明确采用的人数，等于「原表」加「补录贡献」。题内勾选只有在判断实际用到该勾选时才单计。报告、作品、成绩、默认候选均不增加他评计数。</p>
<p><b>失去</b> 指移除该项后，其原本支持的方向至少少了一个。「变动」包括因限制解除而新增方向。移除评分也移除所属勾选，移除勾选则保留分值。模型回包保持不变，逐项只重算分型规则。</p>
<p><b>来源</b> 按具体分值或勾选的来源区分。补录的行为可能来自课堂、访谈或其他时期，分值用于调试。单项为零可能因为缺记录、未满足组合、其他证据优先，或该项只用于教学说明。</p>
</details></main>
<script>
const pick=s=>document.querySelector(s),body=pick('tbody'),rows=[...body.rows],buttons=[...document.querySelectorAll('button')];let kind='all';
function render(){
const q=pick('input').value.trim(),ix=Number(pick('select').value);
const ordered=ix?[...rows].sort((a,b)=>Number(b.cells[ix].textContent)-Number(a.cells[ix].textContent)):rows;
let found=0;
ordered.forEach(row=>{row.hidden=(kind!=='all'&&!row.classList.contains(kind))||!row.cells[0].textContent.includes(q);if(!row.hidden)found++;body.append(row)});
pick('#number').textContent=found+' 项';pick('#none').hidden=!!found;pick('.table').scrollTo(0,0);
}
buttons.forEach(b=>b.onclick=()=>{kind=b.dataset.kind;buttons.forEach(x=>x.setAttribute('aria-pressed',String(x===b)));render()});
pick('input').oninput=render;pick('select').onchange=render;
</script></html>"""


def render(metrics, dest):
    n = metrics["n"]
    assert type(n) is int and n > 0
    fields = metrics["fields"]
    if [(d["item"], d["choice"]) for d in fields] != FIELDS:
        raise ValueError("题项与当前问卷不一致")
    heads = [
        "项目",
        "有记录",
        "补录",
        "贡献",
        "原表",
        "补录贡献",
        "失去",
        "变动",
        *TYPES,
    ]
    rows = []
    writerows = [["评分题", "子选项", *heads[1:], "原表条件下贡献", "支持人次"]]
    for r in fields:
        name = NAMES[r["item"]]
        sub = r["choice"]
        vals = [
            r[k]
            for k in (
                "observed",
                "supplement",
                "people",
                "originalSource",
                "proxySource",
                "lost",
                "changed",
            )
        ] + [r["byType"][t] for t in TYPES]
        if not all(type(v) is int and 0 <= v <= n for v in vals + [r["before"]]):
            raise ValueError("人数超界")
        writerows.append([name, sub or "", *vals, r["before"], sum(vals[7:])])
        label = (
            f"<span>{escape(name)} · 子选项</span>{escape(sub)}"
            if sub
            else escape(name)
        )
        kind = "sub" if sub else "score"
        row = f'<tr class="{kind}"><th scope="row">{label}</th>'
        for i, v in enumerate(vals):
            style = (
                f' class="hit" style="background:rgba(44,183,155,{min(0.4, 0.07 + v / n * 0.7):.3f})"'
                if i >= 7 and v
                else (' class="zero"' if not v else "")
            )
            row += f"<td{style}>{v}</td>"
        rows.append(row + "</tr>")
    doc = PAGE.replace(
        "@@HEAD", "".join(f'<th scope="col">{h}</th>' for h in heads)
    ).replace("@@BODY", "".join(rows))
    for key, num in (
        ("N", n),
        ("ALL", metrics["coverage"]["contributed"]),
        ("NEW", metrics["coverage"]["proxy"]),
    ):
        assert type(num) is int and 0 <= num <= n
        doc = doc.replace("@@" + key + " ", str(num) + " ")
    for suffix in (".html", ".csv"):
        p = Path(str(dest) + suffix)
        with os.fdopen(
            os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
            "w",
            encoding="utf-8-sig" if suffix == ".csv" else "utf-8",
            newline="",
        ) as f:
            if suffix == ".csv":
                csv.writer(f).writerows(writerows)
            else:
                f.write(doc)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input", type=Path)
    cli.add_argument("dest", type=Path)
    args = cli.parse_args()
    render(json.loads(args.input.read_bytes()), args.dest)
