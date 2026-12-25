"""把正文、数字和图表排成一个自带全部内容的网页：结论在最上面，然后八步正文，最后附录。"""
from __future__ import annotations

import base64
import re
from functools import partial
from html import escape
from pathlib import Path

import markdown

from . import charts
from .calc import Number, ReportError, evaluate, tools
from .formulas import METRIC_LABELS
from .view import number, table

STYLE = """@page{size:A4;margin:16mm 15mm;@bottom-center{content:counter(page);font-size:9pt;color:#888}}
body{font:15.5px/1.8 "Microsoft YaHei",sans-serif;color:#1d2329;margin:0}main{max-width:860px;margin:auto;padding:28px 22px 60px}
h1{font-size:27px;margin:0}h2{font-size:20px;margin:34px 0 10px;padding-bottom:5px;border-bottom:2px solid #225b72;color:#225b72}
h3{font-size:16.5px;margin:22px 0 6px}h2,h3{break-after:avoid}p{margin:9px 0}.muted{color:#6b737b;font-size:13px}
.top{border:1px solid #cfdbe0;border-top:5px solid #225b72;background:#f6f9fa;padding:16px 20px;margin:16px 0;border-radius:4px}
.top td:first-child,.top th{white-space:nowrap}.top h2{border:0;margin:0 0 4px;padding:0;font-size:19px;color:#1d2329}.rating{background:#225b72;color:#fff;padding:3px 13px;border-radius:3px;margin-right:10px}
.today{background:#fff;border:1px solid #dde5e8;border-radius:3px;margin:14px 0}.today table{margin:0}.today td b{white-space:nowrap;font-size:16px;color:#225b72}
figure{margin:16px 0;break-inside:avoid}figure img{width:100%}figcaption{font-size:13px;color:#6b737b;text-align:center}
table{border-collapse:collapse;width:100%;font-size:13.5px;margin:10px 0}th,td{padding:6px 9px;border-bottom:1px solid #e3e7ea;text-align:left;vertical-align:top}
th{background:#eaf0f3}td.n{text-align:right;white-space:nowrap}tr,article table{break-inside:avoid}tr:first-child{break-after:avoid}a{color:#225b72;word-break:break-all}
.appendix{break-before:page}.appendix table{font-size:12px}.appendix td,.appendix th{padding:4px 6px}.appendix .box td:nth-child(2){white-space:nowrap}
.steady{margin:22px 0}.steady td:first-child{white-space:nowrap}
.levers td:first-child{white-space:normal;width:38%}.levers :is(th,td):nth-child(n+2):nth-child(-n+4){white-space:nowrap}
.steady h3{margin:16px 0 4px}.before td:is(:nth-child(1),:last-child){white-space:normal}.before td:nth-child(1){width:36%}.before td:is(:nth-child(2),:nth-child(3)){white-space:nowrap}
table:has(td.n:nth-child(2)) th+th{text-align:right}p:has(+table){break-after:avoid}
@media print{.today td b{font-size:11.5pt}figure img{width:86%;display:block;margin:auto}body{font-size:10.5pt;line-height:1.7}main{padding:0;max-width:none}.top,.appendix th{-webkit-print-color-adjust:exact;print-color-adjust:exact}}"""
SLOT = re.compile(r"\{\{\s*(\w+)\s*(?:\|\s*([^}]+?)\s*)?\}\}")
CHART = re.compile(r"!\[([^\]]*)\]\(chart:(\w+)\)")


def fill(text: str, numbers: dict[str, Number]) -> str:
    """把 {{名}} 或 {{名|显示方式}} 换成算好的数字。"""
    unknown = sorted({m[1] for m in SLOT.finditer(text)} - set(numbers))
    if unknown:
        raise ReportError("正文引用了没有定义的数字：" + "、".join(unknown))

    def show(m: re.Match) -> str:
        shown, rest = numbers[m[1]].text(m[2] or ""), text[m.end():]
        unit = re.search(r"[^\d.,]*$", shown)[0]
        twice = next((unit[i:] for i in range(len(unit)) if rest.startswith(unit[i:])), "")  # 数字自带单位，后面又写了一遍，只留一个
        return shown.removesuffix(twice)

    return SLOT.sub(show, text)


def draw_charts(spec: dict, numbers: dict[str, Number], pack: dict, folder: Path) -> dict[str, Path]:
    """[charts] 里每张图是一个算式，调用 charts.py 的函数，数据和正文同源。"""
    made = {}
    for name, expr in spec.get("charts", {}).items():
        path = folder / f"{name}.png"
        draw = {f.__name__: partial(f, path) for f in (charts.trend, charts.multiple_history, charts.compare, charts.heatmap)}
        made[name] = evaluate(expr, tools(pack) | {n: x.value for n, x in numbers.items()} | draw, f"图 {name}")
    return made


def to_html(text: str, numbers: dict[str, Number], images: dict[str, Path]) -> str:
    def figure(m: re.Match) -> str:
        if m[2] not in images:
            raise ReportError(f"正文引用了没有定义的图：{m[2]}")
        data = base64.b64encode(images[m[2]].read_bytes()).decode()
        caption = escape(fill(m[1], numbers))
        return f'<figure><img alt="{caption}" src="data:image/png;base64,{data}"><figcaption>{caption}</figcaption></figure>'

    return markdown.markdown(fill(CHART.sub(figure, text), numbers), extensions=["tables"])


def price_gap(price: float, low: float, high: float) -> tuple[str, str]:
    """现价和今天的合理价值区间比，返回（一眼能看懂的说法，和两头各差多少）。"""
    to_low, to_high = price / low - 1, price / high - 1
    if to_high > 0:
        return f"贵 {to_high:.1%}—{to_low:.1%}", "前一个数和区间上限比，后一个和下限比"
    if to_low < 0:
        return f"便宜 {-to_low:.1%}—{-to_high:.1%}", "前一个数和区间下限比，后一个和上限比"
    return "在合理区间内", f"比下限贵 {to_low:.1%}，比上限便宜 {-to_high:.1%}"


def today(c: dict, numbers: dict[str, Number], quote: dict) -> str:
    """每份研报都有的同一张表：全部按今天的股价算。"""
    n = lambda key: numbers[c[key]].text() if c.get(key) in numbers else "—"
    note = lambda key: escape(fill(c.get(key, ""), numbers))
    ends = [numbers[c[k]].value for k in ("value_low", "value_high") if c.get(k) in numbers]
    gap = price_gap(quote["price"], *ends) if len(ends) == 2 else ("—", "")
    pe = quote["pe_ttm"]
    others = "，".join(f"{s['name']} {numbers[s['return']].text()}" for s in c.get("scenarios", []) if s["name"] != "基准")
    rows = [("现价", f"{quote['price']:,.2f}元", quote["date"] + (f"，近四季市盈率 {pe:.1f}倍" if pe and pe > 0 else "")),
            ("今天大概值多少", f"{n('value_low').removesuffix('元')}—{n('value_high')}", note("value_note")),
            ("现价贵或便宜多少", *gap),
            ("未来一年大概赚多少", n("return"), "基准情景，含分红；" + others),
            ("长期拿着每年大概赚多少", n("long_return"), note("long_note")),
            ("至少该赚多少才值得买", n("hurdle"), note("hurdle_note"))]
    return '<div class="today">' + table(["按今天的股价算", "", "怎么来的"], [[a, f"<b>{b}</b>", d] for a, b, d in rows], 3) + "</div>"


def conclusion(c: dict, numbers: dict[str, Number], pack: dict) -> str:
    """最上面的结论：评级、一句话、统一的几项、理由、两类资金怎么做、三种情景。"""
    say = lambda text: escape(fill(text, numbers))
    rows = [[escape(s["name"]), say(s["what"]), numbers[s["value"]].text(), numbers[s["return"]].text()] for s in c["scenarios"]]
    todo = [(k, c[key]) for k, key in ((f"为什么是{c['rating']}", "why"), ("已有持仓", "holding"), ("新增资金", "new_money"), ("在等什么", "waiting"))
            if c.get(key)]
    return (f'<section class="top"><h2><span class="rating">{escape(c["rating"])}</span>{say(c["headline"])}</h2><p>{say(c["summary"])}</p>'
            + today(c, numbers, pack["quote"])
            + "".join(f"<p><b>{k}：</b>{say(v)}</p>" for k, v in todo)
            + table(["情景", "发生什么", "12 个月后每股价值", "含分红回报"], rows, 2) + "</section>")


def appendix(numbers: dict[str, Number], pack: dict) -> str:
    """自动附录：假设和理由、历年财务、同行、财报和公告摘录、公开报道。"""
    pick = lambda kind: [x for x in numbers.values() if x.kind == kind]
    link = lambda x: f'<a href="{escape(x.url)}">{escape(x.source)}</a>' if x.url else escape(x.source)
    years, metrics = pack["annual"], pack["annual_metrics"]
    periods = list(metrics)
    money = [(k, pack["labels"][k]) for k in ("revenue", "parent_net_profit", "adjusted_profit", "operating_cash_flow", "capex",
             "dividends_paid", "cash", "inventory", "contract_liability", "total_assets", "parent_equity")]
    finance = [[label] + [number(years[p].get(k), "亿") for p in periods] for k, label in money]
    finance += [[label] + [number(metrics[p][k], kind) for p in periods] for k, (label, kind) in METRIC_LABELS.items()
                if any(metrics[p][k] is not None for p in periods)]
    peers = [[escape(p["name"]), number(p["market_cap"], "亿"), number(p["pe_ttm"], "倍"), number(p["pb"], "倍"), number(p["revenue"], "亿"),
              number(p["revenue_growth"], "%"), number(p["parent_profit_growth"], "%"), number(p["gross_margin"], "%")] for p in pack["peers"] or []]
    parts = [("主要假设和理由", table(["假设", "取值", "理由"], [[escape(x.label), x.text(), escape(x.source)] for x in pick("assume")], 3)),
             ("历年财务（金额为亿元）", table(["", *(p[:4] for p in periods)], finance)),
             (f"同行（市值和估值为 {pack['quote']['date']}，财务为最近完整年度，金额为亿元）",
              table(["公司", "市值", "市盈率", "市净率", "营收", "营收增速", "净利增速", "毛利率"], peers)),
             ("取自财报和公司公告的数字", table(["项目", "数字", "出处"], [[escape(x.label), x.text(), link(x)] for x in pick("filing")], 3)),
             ("取自公开报道的数字", table(["项目", "数字", "来源"], [[escape(x.label), x.text(), link(x)] for x in pick("web")], 3))]
    files = "；".join(f'<a href="{escape(f["url"])}">{escape(f["title"])}</a>（{f["published"]}）' for f in pack["filings"])
    return ("".join(f"<h3>{title}</h3>{body}" for title, body in parts)
            + f'<p class="muted">财务报表、行情、分红和股东数据取自东方财富；公告原文：{files}。</p>')


def build(spec: dict, text: str, numbers: dict[str, Number], pack: dict, image_dir: Path, steady: str = "") -> str:
    """steady 是排在结论后面的几块：和上一稿比、这个判断有多牢、主要靠哪几条假设，由各自的模块排好。"""
    company = pack["company"]
    title = f"{company['name']}（{company['code']}）投资研究报告"
    images = draw_charts(spec, numbers, pack, image_dir)
    body, _, extra = text.partition("\n## 附录")
    return (f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><base target="_blank"><title>{escape(title)}</title>'
            f'<style>{STYLE}</style><main><h1>{escape(title)}</h1><p class="muted">{pack["fetched_on"]}　股价和市值截至 {pack["quote"]["date"]}</p>'
            f'{conclusion(spec["conclusion"], numbers, pack)}{steady}<article>{to_html(body, numbers, images)}</article>'
            f'<section class="appendix"><h2>附录</h2>{to_html(extra, numbers, images)}{appendix(numbers, pack)}</section></main></html>')
