"""组装资料包：按顺序取数、算指标、自查，写成 pack.json（给模型）和 资料包.html（给人看）。"""
from __future__ import annotations

import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from . import benchmark, datasets, filings, formulas, market, notices, statements, subjects
from .company import check_supported, find_company
from .http import FetchError, Http
from .view import render


class MissingData(RuntimeError):
    """必须有的数据缺了，不能动笔。"""


def build_pack(text: str, data_root: Path, peers: list[str] | None = None, http: Http | None = None) -> Path:
    """返回资料包所在的文件夹。先取到临时文件夹，成了再整个换进去：中途失败，原来的资料一点不动；换进去的也不会混着旧文件。"""
    http = http or Http(data_root / "_搜索")
    company = find_company(http, text)
    final = data_root / f"{company.code}-{company.name.replace('*', '')}"
    folder = data_root / "_取数" / final.name
    shutil.rmtree(folder, ignore_errors=True)
    http.raw_dir = folder / "原始返回"
    page = check_supported(http, company)

    # 必须有：取不到就停下。
    try:
        reports, report_sources = statements.fetch_statements(http, company)
        quote = market.fetch_quote(http, company)
    except FetchError as exc:
        raise MissingData(str(exc)) from exc
    problems = statements.missing(reports)
    if problems:
        raise MissingData("报表不完整：" + "；".join(problems[:10]))

    # 应该有：Http 已经重试过，仍取不到就记进缺口，继续往下走。
    gaps: list[dict] = []

    def optional(title: str, load):
        try:
            return load()
        except (FetchError, KeyError, TypeError, ValueError) as exc:
            gaps.append({"item": title, "reason": str(exc) or type(exc).__name__})
            return None

    jobs = {
        "profile": ("公司概况", lambda: datasets.fetch_profile(http, company)),
        "shares": ("股本结构", lambda: market.fetch_shares(http, company)),
        "history": ("历史估值", lambda: market.fetch_history(http, company)),
        "bond10": ("十年期国债收益率", lambda: market.fetch_bond(http, quote["date"])),
        "indexes": ("大盘参照", lambda: benchmark.fetch_indexes(http, quote["date"])),
        "peers": ("同行", lambda: market.fetch_peers(http, company, quote, peers)),
        **{kind: (kind + "原文", lambda kind=kind: filings.fetch_filing(http, company, kind, folder)) for kind in filings.KINDS},
        "notices": ("近一年公告", lambda: notices.fetch_notices(http, company, folder)),
        "subjects": ("更多科目", lambda: subjects.write(folder, subjects.collect(http.raw_dir, page, report_sources))),
        **{key: (d.title, lambda key=key: datasets.fetch_dataset(http, company, key)) for key, d in datasets.DATASETS.items()},
    }
    with ThreadPoolExecutor(4) as pool:  # 同时取 4 样，再多容易被网站断开
        got = dict(zip(jobs, pool.map(lambda job: optional(*job), jobs.values())))

    if got["notices"] and (problem := got["notices"]["markdown_problem"]):
        gaps.append({"item": "公告转 Markdown", "reason": problem + "。公告的文字版不受影响"})
    years, quarters = statements.annual(reports), statements.quarterly(reports)
    pack = {
        "company": {"code": company.code, "name": company.name, "exchange": company.exchange,
                    "profile": got["profile"]},
        "fetched_on": date.today().isoformat(),
        "notes": ["金额单位是元，比例是小数（0.25 表示 25%），字段名里写了单位的除外。",
                  "annual 是全年数；quarterly 的利润表和现金流量表是单季数，资产负债表是季末数。",
                  "市值按 A 股价格乘总股本计算，总股本包含港股。",
                  "同行的 latest 是最近一期：revenue_growth 是年初至今，quarter_ 开头的是单季。",
                  "报表其余科目在 更多科目.json，近一年公告在 公告/，全部标题在 公告/目录.json。"],
        "labels": statements.LABELS, "metric_labels": {k: v[0] for k, v in formulas.METRIC_LABELS.items()},
        "annual": years, "annual_metrics": _annual_metrics(years), "quarterly": quarters,
        "ttm": {k: statements.trailing(quarters, k) for k in
                ("revenue", "parent_net_profit", "adjusted_profit", "operating_cash_flow", "capex")},
        "quote": quote,
        "bond10": got["bond10"],
        "indexes": got["indexes"],
        "shares": got["shares"],
        "valuation_history": got["history"],
        "peers": got["peers"],
        "datasets": {key: got[key] for key in datasets.DATASETS},
        "filings": [got[kind] for kind in filings.KINDS if got[kind]],
        "notices": got["notices"],
        "more_subjects": got["subjects"],
        "statement_sources": report_sources,
    }
    pack["checks"], pack["gaps"] = _checks(pack), gaps
    (folder / "pack.json").write_text(json.dumps(pack, ensure_ascii=False, indent=1), "utf-8")
    (folder / "资料包.html").write_text(render(pack), "utf-8")
    replace(folder, final)
    return final


def replace(fresh: Path, final: Path) -> None:
    """整个换掉旧资料。换不成就把旧的放回去。"""
    old = fresh.with_name(fresh.name + "-旧")
    shutil.rmtree(old, ignore_errors=True)
    try:
        if final.exists():
            final.rename(old)
        try:
            fresh.rename(final)
        except OSError:
            if old.exists():
                old.rename(final)
            raise
    except OSError as exc:
        raise MissingData(f"新资料取好了，但换不进 {final}，多半是里面有文件正被别的程序打开。关掉再试一次。") from exc
    shutil.rmtree(old, ignore_errors=True)


def _annual_metrics(years: dict[str, dict]) -> dict[str, dict]:
    periods = list(years)
    return {now: formulas.period_metrics(years[now], years[before]) for before, now in zip(periods, periods[1:])}


def _checks(pack: dict) -> list[dict]:
    """数字之间互相核对：对不上不会拦住流程，但会在资料包里标出来。"""
    result = []

    def check(name: str, left: float | None, right: float | None, tolerance: float):
        if left is None or not right:
            return
        gap = abs(left / right - 1)
        result.append({"name": name, "left": left, "right": right, "difference": gap, "ok": gap <= tolerance})

    for period, row in {**pack["annual"], **pack["quarterly"]}.items():
        if row.get("total_equity") is not None:
            check(f"{period} 资产 = 负债 + 权益", row["total_assets"], row["total_liabilities"] + row["total_equity"], 0.0001)
    quote, shares, profit = pack["quote"], pack["shares"], pack["ttm"]["parent_net_profit"]
    check("市值 = 股价 × 总股本", quote["market_cap"], quote["price"] * quote["total_shares"], 0.001)
    if shares:
        check("行情总股本 = 股本结构总股本", quote["total_shares"], shares["total"], 0.001)
    if profit and profit > 0:
        check("市盈率 = 市值 ÷ 近四季归母净利润", quote["pe_ttm"], quote["market_cap"] / profit, 0.01)
    return result
