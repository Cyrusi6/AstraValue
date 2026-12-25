"""大盘参照：沪深300和中证红利当天的市盈率、股息率，取自中证指数官网，给“至少该赚多少才值得买”当比较。

只摆事实，不设门槛：要比大盘多赚还是少赚多少，由模型按这家公司的风险说清理由。
"""
from __future__ import annotations

from datetime import date

import xlrd

from .http import FetchError, Http
from .market import stats
from .view import table

INDEXES = {"沪深300": "000300", "中证红利": "000922"}
HISTORY = "https://www.csindex.com.cn/csindex-home/perf/index-perf"  # 其中的 peg 是滚动市盈率，按近四季利润算，和公司的口径一样
RATIOS = "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/indicator/{}indicator.xls"  # 最近约 20 个交易日


def fetch_indexes(http: Http, day: str) -> dict[str, dict]:
    """每个指数在 day 当天或之前最近一天的市盈率、股息率，以及近五年市盈率的高低。"""
    return {name: _index(http, name, code, day) for name, code in INDEXES.items()}


def _index(http: Http, name: str, code: str, day: str) -> dict:
    end, start = day.replace("-", ""), f"{int(day[:4]) - 5}{day[5:7]}{min(int(day[8:]), 28):02}"
    reply = http.json(f"大盘走势-{name}", HISTORY, params={"indexCode": code, "startDate": start, "endDate": end})
    days = [(r["tradeDate"], r["peg"]) for r in reply.get("data") or [] if r.get("peg")]
    file = http.request("GET", RATIOS.format(code)).content
    http.save(f"大盘股息率-{name}.xls", file)
    try:
        sheet = xlrd.open_workbook(file_contents=file).sheet_by_index(0)
    except xlrd.XLRDError as exc:
        raise FetchError(f"{name}的股息率文件打不开") from exc
    column = next((i for i, title in enumerate(sheet.row_values(0)) if title.startswith("股息率1")), None)  # 按总股本算，和公司的口径一样
    yields = {} if column is None else {str(r[0]): r[column] for r in map(sheet.row_values, range(1, sheet.nrows)) if str(r[0]) <= end and r[column]}
    if not days or not yields:
        raise FetchError(f"{name}的市盈率或股息率返回为空")
    last = days[-1][0]
    return {"date": f"{last[:4]}-{last[4:6]}-{last[6:]}", "pe_ttm": days[-1][1], "dividend_yield": round(yields[max(yields)] / 100, 6),
            "pe_5y": stats([pe for _, pe in days]), "source": "中证指数官网"}


def paid(pack: dict) -> float | None:
    """这家公司最近一年除息的每股分红，除以股价。"""
    day, rows = date.fromisoformat(pack["quote"]["date"]), (pack["datasets"].get("dividends") or {}).get("rows")
    if rows is None:
        return None
    recent = [r["每10股派现（元，含税）"] or 0 for r in rows if r["除息日"] and 0 <= (day - date.fromisoformat(r["除息日"])).days < 365]
    return sum(recent) / 10 / pack["quote"]["price"]


def section(pack: dict) -> str:
    """公司和大盘并排的一张表。以前的资料包没有大盘数据，就不排。"""
    indexes = pack.get("indexes")
    if not indexes:
        return ""
    line = lambda name, pe, cash: [name, f"{pe:.1f}倍" if pe and pe > 0 else "亏损" if pe else "—", f"{100 / pe:.1f}元" if pe and pe > 0 else "—",
                                   "—" if cash is None else f"{cash * 100:.1f}元"]
    rows = [line(pack["company"]["name"], pack["quote"]["pe_ttm"], paid(pack)), *(line(name, x["pe_ttm"], x["dividend_yield"]) for name, x in indexes.items())]
    dear = "，".join(f"{name}比 {x['pe_5y']['percentile']:.0%} 的交易日贵" for name, x in indexes.items() if x["pe_5y"])
    return ("<p>不买这家，钱也可以买整个大盘，所以拿大盘当参照：</p>"
            + table(["按当天的股价算", "近四季市盈率", "每 100 元一年对应的利润", "每 100 元最近一年的分红"], rows)
            + f"<p>这是现在的利润和分红，没算以后的增长，不能直接当成以后每年能赚多少。按市盈率和近五年比，{dear}。</p>")
