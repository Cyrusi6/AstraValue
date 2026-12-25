"""把资料包排成一页网页，方便人直接看数字。"""
from __future__ import annotations

from html import escape

from .formulas import METRIC_LABELS

STYLE = """body{font:15px/1.6 "Microsoft YaHei",sans-serif;color:#1d1f23;background:#f7f7f5;margin:0}
main{max-width:1180px;margin:auto;padding:28px 20px 60px}h1{margin:0}h2{margin:34px 0 8px;font-size:20px}
.box{overflow-x:auto;background:#fff;border:1px solid #e2e3e0;border-radius:8px}
table{border-collapse:collapse;width:100%;font-size:13.5px}th,td{padding:6px 10px;border-bottom:1px solid #eee;text-align:left;vertical-align:top}
th{background:#eaf0f3;white-space:nowrap}td.n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
.muted{color:#777;font-size:13px}.bad{color:#b4541a;font-weight:600}.ok{color:#2f7d4f}"""


def number(value, kind: str = "") -> str:
    """亿：元换成亿元；%：小数换成百分比；空着表示没有这个数。"""
    if value is None or value == "":
        return "—"
    if not isinstance(value, (int, float)):
        return escape(str(value))
    if kind == "亿":
        return f"{value / 1e8:,.2f}"
    if kind == "%":
        return f"{value:.1%}"
    if kind == "倍":
        return f"{value:,.2f}"
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.4g}" if abs(value) < 1 else f"{value:,.2f}"


def table(headers: list[str], rows: list[list], left: int = 1) -> str:
    head = "".join(f"<th>{escape(str(h))}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f'<td class="{"" if i < left else "n"}">{c}</td>' for i, c in enumerate(r)) + "</tr>" for r in rows)
    return f'<div class="box"><table><tr>{head}</tr>{body}</table></div>'


def _statements(rows: dict[str, dict], labels: dict[str, str]) -> str:
    periods = list(rows)[::-1]
    lines = [[escape(name)] + [number(rows[p].get(key), "" if key == "eps" else "亿") for p in periods]
             for key, name in labels.items() if any(rows[p].get(key) is not None for p in periods)]
    return table(["亿元（每股收益为元）", *periods], lines)


def _dataset(d: dict) -> str:
    note = f'<p class="muted">{escape(d["note"])}　来源：{escape(d["source"])}</p>'
    if not d["rows"]:
        return note
    headers = list(d["rows"][0])
    kind = lambda h: "%" if h in ("占收入比例", "毛利率") else ""
    return note + table(headers, [[number(r[h], kind(h)) for h in headers] for r in d["rows"]], len(headers))


def render(pack: dict) -> str:
    c, q = pack["company"], pack["quote"]
    out = [f"<h1>{escape(c['name'])}（{c['code']}）资料包</h1>",
           f'<p class="muted">取数日 {pack["fetched_on"]}　行情日 {q["date"]}</p>']
    add = lambda title, body: out.append(f"<h2>{escape(title)}</h2>{body}")

    failed = [x for x in pack["checks"] if not x["ok"]]
    lines = [f'<p class="ok">数字互相核对：{len(pack["checks"]) - len(failed)} 项对得上。</p>']
    lines += [f'<p class="bad">对不上：{escape(x["name"])}，两边是 {number(x["left"])} 和 {number(x["right"])}，差 {x["difference"]:.2%}</p>' for x in failed]
    lines += [f'<p class="bad">没取到：{escape(g["item"])}（{escape(g["reason"])}）</p>' for g in pack["gaps"]]
    add("先看这里", "".join(lines))

    add("行情", table(["股价（元）", "总股本（亿股）", "总市值（亿元）", "市盈率 TTM", "市净率", "市销率 TTM", "来源"], [[
        number(q["price"], "倍"), number(q["total_shares"], "亿"), number(q["market_cap"], "亿"), number(q["pe_ttm"], "倍"),
        number(q["pb"], "倍"), number(q["ps_ttm"], "倍"), escape(q["source"])]], 0))
    if s := pack["shares"]:
        out.append(f'<p class="muted">A 股 {number(s["a_shares"], "亿")} 亿股，其他（主要是港股）{number(s["other_shares"], "亿")} 亿股，'
                   f'截至 {s["date"]}。市值统一按 A 股价格计算。</p>')
    if b := pack["bond10"]:
        out.append(f'<p class="muted">十年期国债收益率 {b["value"]:.2%}（{b["date"]}）。</p>')
    if pack["indexes"]:
        add("大盘参照", table(["指数", "日期", "市盈率 TTM", "近五年中位数", "比多少交易日贵", "股息率"], [
            [name, x["date"], number(x["pe_ttm"], "倍"), number(x["pe_5y"]["median"], "倍"), number(x["pe_5y"]["percentile"], "%"),
             number(x["dividend_yield"], "%")] for name, x in pack["indexes"].items()], 2))
    if h := pack["valuation_history"]:
        add(f"历史估值（{h['from']} 至 {h['to']}，{h['days']} 个交易日）", table(["", "现在", "最低", "中位数", "最高", "比多少交易日贵"], [
            [name, *(number(x[k], "倍") for k in ("now", "low", "median", "high")), number(x["percentile"], "%")]
            for name, x in (("市盈率 TTM", h["pe_ttm"]), ("市净率", h["pb"])) if x]))
    if pack["peers"]:
        add("同行", table(["公司", "市值（亿元）", "市盈率 TTM", "市净率", "年度", "营收（亿元）", "营收增速", "归母净利（亿元）", "净利增速", "毛利率", "ROE（加权）"], [
            [escape(p["name"]), number(p["market_cap"], "亿"), number(p["pe_ttm"], "倍"), number(p["pb"], "倍"), p["year"],
             number(p["revenue"], "亿"), number(p["revenue_growth"], "%"), number(p["parent_net_profit"], "亿"),
             number(p["parent_profit_growth"], "%"), number(p["gross_margin"], "%"), number(p["roe_weighted"], "%")] for p in pack["peers"]]))
        out.append(table(["公司", "最近一期", "营收增速（年初至今）", "净利增速（年初至今）", "营收增速（单季）", "净利增速（单季）", "毛利率（年初至今）"], [
            [escape(p["name"]), p["latest"]["period"], *(number(p["latest"][k], "%") for k in ("revenue_growth", "parent_profit_growth",
             "quarter_revenue_growth", "quarter_parent_profit_growth", "gross_margin"))] for p in pack["peers"]], 2))

    metrics = pack["annual_metrics"]
    periods = list(metrics)[::-1]
    add("年度指标", table(["", *periods], [[name + ("（亿元）" if kind == "亿" else ""), *(number(metrics[p][key], kind) for p in periods)]
                                      for key, (name, kind) in METRIC_LABELS.items()]))
    add("年度报表", _statements(pack["annual"], pack["labels"]))
    add("单季报表（资产负债表为季末数）", _statements(pack["quarterly"], pack["labels"]))
    for key, d in pack["datasets"].items():
        if d:
            add(d["title"], _dataset(d))
    if pack["filings"]:
        add("公告原文", table(["类型", "标题", "发布日", "页数", "文件"], [[f["kind"], escape(f["title"]), f["published"], f["pages"],
            f'<a href="{f["pdf"]}">PDF</a>　<a href="{f["text"]}">文字</a>'] for f in pack["filings"]], 5))
    if n := pack["notices"]:
        out.append(f'<p class="muted">近一年公告和调研记录共 {n["count"]} 条，{n["saved"]} 条存成了文字，放在“公告”文件夹；例行文件只列在 <a href="{n["index"]}">目录</a> 里。</p>')
    if m := pack["more_subjects"]:
        out.append(f'<p class="muted">报表里另有 {m["count"]} 个科目，在 <a href="{m["file"]}">{m["file"]}</a>。</p>')
    if c["profile"]:
        add("公司概况", table(["项目", "内容"], [[k, number(v)] for k, v in c["profile"].items() if v], 2))
    return (f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>{escape(c["name"])} 资料包</title>'
            f"<style>{STYLE}</style><main>{''.join(out)}</main></html>")
