"""用虚构公司走一遍：算数、排版、检查；重点看改假设会不会一起变、写错会不会被拦下。"""
import json
from pathlib import Path

import pytest

from astrareport import calc, check, layout, report

TOML = """
plain_words = ["甲1号"]
[filing.fee]
label = "商标费"
file = "年报"
page = 2
find = "商标费 3,000.50"
times = 10000
show = "亿"
[web.price]
label = "批价"
value = 90
show = "元"
source = "某网"
date = "2026-01-02"
url = "https://example.com/a?b=1&c=2"
[assume.pe]
label = "市盈率"
value = 20
show = "倍"
why = "理由"
[assume.need]
label = "至少该赚"
value = 0.05
show = "%"
why = "风险低"
[calc]
eps = { label = "每股收益", expr = "annual(2025, 'parent_net_profit') / pack['quote']['total_shares']", show = "2元" }
value = { label = "价值", expr = "multiple(eps, pe)", show = "元" }
high = { label = "上限", expr = "value * 1.2", show = "元" }
back = { label = "回报", expr = "expected_return(pack['quote']['price'], value)", show = "+%" }
long = { label = "长期年回报", expr = "implied_return(pack['quote']['price'], lambda r: eps / r, 0)", show = "%" }
low = { label = "买入价", expr = "value * 0.7", show = "元" }
top = { label = "卖出价", expr = "value * 1.3", show = "元" }
[charts]
bars = "compare('对比', [('现价', pack['quote']['price']), ('价值', value)], '元')"
[conclusion]
rating = "中性"
headline = "价值 {{value}}"
summary = "一句话"
waiting = "等批价"
new_money = "{{low}}以下买"
holding = "{{top}}以上卖"
buy = "low"
sell = "top"
watch = [{ date = 2027-08-31, what = "中报" }, { date = 2027-04-30, what = "年报，价值 {{value}}" }]
value_low = "value"
value_high = "high"
return = "back"
long_return = "long"
hurdle = "need"
hurdle_moves = ["need"]
value_note = "{{pe}}市盈率"
long_note = "靠分红"
hurdle_note = "风险低"
why = "便宜但看不清"
scenarios = [{ name = "悲观", what = "差", value = "value", return = "back" }, { name = "基准", what = "平", value = "value", return = "back" }, { name = "乐观", what = "好", value = "value", return = "back" }]
"""
BODY = "\n\n".join(f"## {i}. {t}\n\n甲1号在 2025 年值 {{{{value}}}}，商标费 {{{{fee|2亿}}}}，批价 {{{{price}}}}。" for i, t in enumerate(check.STEPS, 1))
BODY = BODY.replace("## 7.", "### 风险与反证\n\n有风险。\n\n![价值 {{value}}](chart:bars)\n\n## 7.")


def write(tmp_path: Path, toml: str = TOML, body: str = BODY) -> Path:
    data, out = tmp_path / "data" / "1-甲", tmp_path / "output" / "1-甲"
    data.mkdir(parents=True, exist_ok=True), out.mkdir(parents=True, exist_ok=True)
    metric = dict.fromkeys(layout.METRIC_LABELS, 0.1)
    pack = {"company": {"code": "1", "name": "甲"}, "fetched_on": "2026-01-03", "labels": {},
            "annual": {"2025-12-31": {"parent_net_profit": 500}}, "annual_metrics": {"2025-12-31": metric}, "quarterly": {},
            "quote": {"date": "2026-01-02", "price": 80, "total_shares": 100, "pe_ttm": 16}, "peers": [], "datasets": {}, "filings": []}
    pack["labels"] = {k: k for k in ("revenue", "parent_net_profit", "adjusted_profit", "operating_cash_flow", "capex", "dividends_paid",
                                     "cash", "inventory", "contract_liability", "total_assets", "parent_equity")}
    (data / "pack.json").write_text(json.dumps(pack), "utf-8")
    (data / "年报.txt").write_text("【第 1 页】\n目录\n\n【第 2 页】\n商标费\n3,000.50\n2,000.00\n\n【第 3 页】\n完", "utf-8")
    (out / "假设.toml").write_text(toml, "utf-8")
    (out / "研报.md").write_text(body, "utf-8")
    return out


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.setattr(report, "html_to_pdf", lambda page, target: target.write_bytes(b"pdf"))
    return lambda *a, **k: report.make(write(tmp_path, *a, **k), tmp_path / "data")


def test_display():
    assert calc.display(168838102514.79, "亿") == "1,688.4亿元" and calc.display(-0.0453, "+%") == "-4.5%"
    assert calc.display(0.0509, "+0%") == "+5%" and calc.display(-0.0001, "%") == "0.0%" and calc.display(46750.66, "吨") == "46,751吨"


def test_good_report_passes_and_one_assumption_moves_everything(run):
    page, problems, _ = run()
    html = page.read_text("utf-8")
    assert problems == [] and page.with_suffix(".pdf").exists()
    assert "值 100元" in html and "价值 100元</figcaption>" in html and "+25.0%" in html and "0.30亿元" in html
    brief = json.loads((page.parent / "摘要.json").read_text("utf-8"))
    assert (brief["buy"], brief["sell"], brief["rating"], brief["return"]) == (70, 130, "中性", "+25.0%")
    assert [w["date"] for w in brief["watch"]] == ["2027-04-30", "2027-08-31"] and brief["watch"][0]["what"] == "年报，价值 100元"
    assert "80.00元" in html and "便宜 20.0%—33.3%" in html and "6.2%" in html and "为什么是中性：" in html
    assert "b=1&amp;c=2" in html and "src=\"data:image/png" in html
    html = run(TOML.replace("value = 20", "value = 30"))[0].read_text("utf-8")
    assert "值 150元" in html and "价值 150元</figcaption>" in html and "+87.5%" in html and "100元" not in html


@pytest.mark.parametrize("old, new, message", [
    ("page = 2", "page = 3", "没有这段原文"), ("3,000.50\"", "3,000.51\"", "没有这段原文"),
    ("multiple(eps, pe)", "multiple(eps, nothing)", "算不出来"), ("[calc]", "[calc]\npe = { label = '', expr = '1', show = '' }", "重名")])
def test_wrong_numbers_stop(run, old, new, message):
    with pytest.raises(calc.ReportError, match=message):
        run(TOML.replace(old, new))


def test_notice_can_be_quoted_and_checked(run, tmp_path):
    folder = tmp_path / "data" / "1-甲" / "公告"
    folder.mkdir(parents=True)
    (folder / "2026-01-01 提价.txt").write_text("【第 1 页】\n商标费\n3,000.50\n2,000.00", "utf-8")
    (folder / "目录.json").write_text(json.dumps([{"file": "公告/2026-01-01 提价", "url": "https://x.test/1.PDF"}]), "utf-8")
    quoted = TOML.replace('file = "年报"', 'file = "公告/2026-01-01 提价"').replace("page = 2", "page = 1")
    assert quoted != TOML
    html = run(quoted)[0].read_text("utf-8")
    assert "https://x.test/1.PDF" in html and "2026-01-01 提价第 1 页" in html
    with pytest.raises(calc.ReportError, match="资料里没有"):
        run(quoted.replace("提价", "降价"))


def test_unknown_slot_stops(run):
    with pytest.raises(calc.ReportError, match="没有定义"):
        run(body=BODY + "{{missing}}")


@pytest.mark.parametrize("toml, body, message", [
    (TOML, BODY.replace("## 3.", "### 3."), "八步"),
    (TOML.replace('"中性"', '"谨慎偏空"'), BODY, "评级"),
    (TOML.replace('waiting = "等批价"', ""), BODY, "在等什么"),
    (TOML.replace('why = "便宜但看不清"', ""), BODY, "why"),
    (TOML.replace('holding = "{{top}}以上卖"', ""), BODY, "holding"),
    (TOML.replace('buy = "low"', ""), BODY, "缺少 buy"),
    (TOML.replace('buy = "low"', 'buy = "high"'), BODY, "没有写出 buy"),
    (TOML.replace("value * 0.7", "value * 1.4"), BODY, "买入价不小于卖出价"),
    (TOML.replace("date = 2027-08-31", 'date = "明年八月"'), BODY, "watch"),
    (TOML.replace('long_return = "long"', ""), BODY, "long_return"),
    (TOML.replace('hurdle = "need"', 'hurdle = "8%"'), BODY, "定义过的数字"),
    (TOML, BODY + "字" * 3900, "超过 4000 字"),
    (TOML, BODY.replace("有风险。", "险" * 301), "超过 300 字"),
    (TOML, BODY + "\n\n### 风险与反证\n\n又来", "2 处"),
    (TOML, BODY + "\n\n由 GPT-5 撰写", "内部信息"),
    (TOML, BODY + "\n\n毛利率 91.2%，增长三倍", "没有出处的数字：91.2%"),
    (TOML.replace("等批价", "等批价到 1700 元"), BODY, "1700"),
], ids=["steps", "rating", "waiting", "why", "holding", "no_buy", "other_buy", "buy_above_sell", "watch", "long", "undefined", "too_long", "risk_long", "risk_twice", "internal", "bare", "bare_top"])
def test_bad_reports_are_caught(run, toml, body, message):
    page, problems, _ = run(toml, body)
    assert any(message in p for p in problems), problems
    assert not page.with_suffix(".pdf").exists() and not (page.parent / "摘要.json").exists()


def test_no_pdf_only_checks(tmp_path):
    out = write(tmp_path)
    assert report.main([str(out), "--data", str(tmp_path / "data"), "--no-pdf"]) == 0
    assert (out / "甲研报.html").exists() and not (out / "甲研报.pdf").exists() and not (out / "摘要.json").exists()


def test_only_generated_appendix_tables_keep_second_column_on_one_line(run):
    """手写表的第二列可能是长句子，不换行会撑破 PDF 页面。"""
    html = run(body=BODY + "\n\n## 附录\n\n| 项目 | 依据 |\n|---|---|\n| 甲 | 很长的一句话 |\n")[0].read_text("utf-8")
    assert ".appendix .box td:nth-child(2){white-space:nowrap}" in html
    written = html.split("很长的一句话")[0]
    assert written.rfind("<table>") > written.rfind("</div>") and '<div class="box"><table>' in html.split("很长的一句话")[1]


def test_price_gap_says_dear_cheap_or_inside():
    assert layout.price_gap(110, 80, 100)[0] == "贵 10.0%—37.5%" and layout.price_gap(60, 80, 100)[0] == "便宜 25.0%—40.0%"
    assert layout.price_gap(90, 80, 100) == ("在合理区间内", "比下限贵 12.5%，比上限便宜 10.0%")


def test_length_skips_tables_charts_and_appendix():
    html = '头<section class="top"><p>一二 3%</p><table><tr><td>表</td></tr></table></section><figure>图</figure>四。<section class="appendix">附'
    assert check.length(html) == 6


def test_plain_numbers_need_no_source(run):
    body = BODY + "\n\n2025 年 12 月 18 日，2024—2026 年，年报第 10 页，未来 12 个月，前 3 季度。"
    assert run(body=body)[1] == []


def test_reminds_of_repeats_and_needless_digits(run):
    said = lambda *a: "\n".join(run(*a)[2])
    assert "同一个数说得太多" in said() and "（value）" in said()  # 每一步都写了一遍
    once = BODY
    for slot in ("{{value}}", "{{fee|2亿}}", "{{price}}"):
        once = once.replace(slot, "", 7)
    assert "说得太多" not in said(TOML, once) and "太细" not in said()
    fine = TOML.replace('why = "便宜但看不清"', 'why = "每年 {{long|2%}}"')
    page, problems, notes = run(fine)
    assert problems == [] and any("太细，按用途取整：6.25%" in x for x in notes)


def test_unit_written_twice_is_shown_once(run):
    page, problems, _ = run(TOML.replace('why = "便宜但看不清"', 'why = "值{{value}}元，商标费{{fee|2亿}}元，每年{{long}}%，共{{value}}"'))
    html = page.read_text("utf-8")
    assert problems == [] and "值100元，商标费0.30亿元，每年6.2%，共100元" in html
