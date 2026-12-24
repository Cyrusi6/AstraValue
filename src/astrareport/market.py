"""股价、股本、历史估值、同行和国债收益率：主要来源东方财富，股价和股本失败时换腾讯。"""
from __future__ import annotations

from datetime import date
from statistics import median

from .company import Company
from .datasets import F10, VALUATION, WEB, query
from .http import FetchError, Http

TENCENT = "https://qt.gtimg.cn/q="


def _valuation(http: Http, name: str, condition: str, sort: str, size: int, columns: str = "ALL") -> list[dict]:
    rows, _ = query(http, name, VALUATION, {
        "type": "RPT_VALUEANALYSIS_DET", "sty": columns, "filter": condition, "st": sort, "sr": "-1",
        "p": 1, "ps": size, "source": "HSF10", "client": "PC"})
    return rows


def _snapshot(r: dict) -> dict:
    return {"date": r["TRADE_DATE"][:10], "price": r["CLOSE_PRICE"], "total_shares": r["TOTAL_SHARES"],
            "market_cap": r["TOTAL_MARKET_CAP"], "pe_ttm": r.get("PE_TTM"), "pb": r.get("PB_MRQ"), "ps_ttm": r.get("PS_TTM")}


def fetch_quote(http: Http, company: Company) -> dict:
    """最新收盘价和总股本。总股本含港股，市值统一按 A 股价格乘总股本算。"""
    try:
        rows = _valuation(http, "最新估值", f'(SECUCODE="{company.secucode}")', "TRADE_DATE", 1)
        if rows and rows[0].get("CLOSE_PRICE") and rows[0].get("TOTAL_SHARES"):
            return {**_snapshot(rows[0]), "board": rows[0].get("BOARD_NAME"), "board_code": rows[0].get("BOARD_CODE"),
                    "source": "东方财富 RPT_VALUEANALYSIS_DET"}
        problem = "返回为空"
    except FetchError as exc:
        problem = str(exc)
    try:
        return _tencent(http, company)
    except (FetchError, IndexError, ValueError) as exc:
        raise FetchError(f"股价和总股本取不到。东方财富：{problem}；腾讯：{exc}") from exc


def _tencent(http: Http, company: Company) -> dict:
    text = http.request("GET", TENCENT + company.exchange.lower() + company.code).content.decode("gbk")
    http.save("腾讯行情.txt", text.encode("utf-8"))
    v = text.split('"')[1].split("~")
    if v[2] != company.code:
        raise ValueError("返回的不是这家公司")
    price, shares = float(v[3]), int(v[73])
    if price <= 0 or shares <= 0:
        raise ValueError("股价或总股本不是正数")
    return {"date": f"{v[30][:4]}-{v[30][4:6]}-{v[30][6:8]}", "price": price, "total_shares": shares,
            "market_cap": price * shares, "pe_ttm": float(v[39]) if v[39] else None,
            "pb": None, "ps_ttm": None,  # 腾讯的市净率口径与东方财富不同，不混用
            "board": None, "board_code": None, "source": "腾讯行情"}


def fetch_live(http: Http, companies: list[Company]) -> dict[str, dict]:
    """给网页用的最新股价：交易时间内就是当时的价格。停牌或还没开盘时报价是 0，改用上一个收盘价。"""
    if not companies:
        return {}
    text = http.request("GET", TENCENT + ",".join(c.exchange.lower() + c.code for c in companies), tries=2).content.decode("gbk")
    live = {}
    for v in (line.split('"')[1].split("~") for line in text.split(";") if line.count("~") > 32):
        before = float(v[4])
        price = float(v[3]) or before
        live[v[2]] = {"price": price, "change": price / before - 1, "time": f"{v[30][:4]}-{v[30][4:6]}-{v[30][6:8]} {v[30][8:10]}:{v[30][10:12]}"}
    return live


def fetch_payouts(http: Http, items: list[tuple[str, str]]) -> dict[str, list[dict]]:
    """每家从某天之后的除权除息，早的在前。items 是（代码，那天的日期）；cash 是每股派现，extra 是每股送转多少股。"""
    if not items:
        return {}
    codes, since = ",".join(f'"{code}"' for code, _ in items), dict(items)
    rows, _ = query(http, "除息", WEB, {
        "reportName": "RPT_SHAREBONUS_DET", "columns": "ALL", "filter": f"(SECURITY_CODE in ({codes}))(EX_DIVIDEND_DATE>'{min(since.values())}')",
        "sortColumns": "EX_DIVIDEND_DATE", "sortTypes": "1", "pageNumber": 1, "pageSize": 500, "source": "WEB", "client": "WEB"})
    found: dict[str, list[dict]] = {code: [] for code in since}
    for r in rows:
        day = r["EX_DIVIDEND_DATE"][:10]
        if day > since[r["SECURITY_CODE"]]:
            found[r["SECURITY_CODE"]].append({"date": day, "cash": (r["PRETAX_BONUS_RMB"] or 0) / 10, "extra": (r["BONUS_IT_RATIO"] or 0) / 10})
    return found


def fetch_schedule(http: Http, codes: list[str], since: str) -> dict[str, dict[str, str]]:
    """每家财报哪天披露：{代码: {报告期: 日期}}，已经披露的是实际日期，没披露的是公司最近一次预约的。since 是最早要哪个报告期。"""
    if not codes:
        return {}
    listed = ",".join(f'"{code}"' for code in codes)
    rows, _ = query(http, "财报披露日", WEB, {
        "reportName": "RPT_PUBLIC_BS_APPOIN", "columns": "ALL", "filter": f"(SECURITY_CODE in ({listed}))(REPORT_DATE>='{since}')",
        "sortColumns": "REPORT_DATE", "sortTypes": "1", "pageNumber": 1, "pageSize": 500, "source": "WEB", "client": "WEB"})
    found: dict[str, dict[str, str]] = {code: {} for code in codes}
    for r in rows:
        if day := r.get("ACTUAL_PUBLISH_DATE") or r.get("APPOINT_PUBLISH_DATE"):
            found[r["SECURITY_CODE"]][r["REPORT_DATE"][:10]] = day[:10]
    return found


def fetch_bond(http: Http, day: str) -> dict:
    """十年期国债到期收益率，取 day 当天或之前最近的一个。“至少该赚多少”从它加起，不能靠模型的印象。"""
    rows, _ = query(http, "国债收益率", WEB, {
        "reportName": "RPTA_WEB_TREASURYYIELD", "columns": "SOLAR_DATE,EMM00166466", "sortColumns": "SOLAR_DATE", "sortTypes": "-1",
        "filter": f"(SOLAR_DATE<='{day}')", "pageNumber": 1, "pageSize": 10, "source": "WEB", "client": "WEB"})
    r = next((r for r in rows if r.get("EMM00166466")), None)
    if r is None:
        raise FetchError("国债收益率返回为空")
    return {"date": r["SOLAR_DATE"][:10], "value": round(r["EMM00166466"] / 100, 6), "source": "东方财富 RPTA_WEB_TREASURYYIELD"}


def fetch_shares(http: Http, company: Company) -> dict:
    """股本构成，用来看有没有港股。"""
    rows, _ = query(http, "股本结构", F10, {
        "reportName": "RPT_F10_EH_EQUITY", "columns": "ALL", "filter": f'(SECUCODE="{company.secucode}")',
        "sortColumns": "END_DATE", "sortTypes": "-1", "pageNumber": 1, "pageSize": 1, "source": "HSF10", "client": "PC"})
    if not rows:
        raise FetchError("股本结构返回为空")
    r = rows[0]
    a_shares = r.get("TOTAL_A_SHARES")
    return {"date": r["END_DATE"][:10], "total": r["TOTAL_SHARES"], "a_shares": a_shares,
            "other_shares": None if a_shares is None else r["TOTAL_SHARES"] - a_shares}


def fetch_history(http: Http, company: Company, years: int = 5) -> dict:
    """近几年的市盈率和市净率：逐月只留最后一个交易日，统计用全部交易日；pe_ttm_2y 只看近两年。"""
    today = date.today()
    start = date(today.year - years, today.month, min(today.day, 28)).isoformat()
    rows = _valuation(http, "历史估值", f"(SECUCODE=\"{company.secucode}\")(TRADE_DATE>='{start}')", "TRADE_DATE", 2000,
                      "TRADE_DATE,PE_TTM,PB_MRQ")
    if not rows:
        raise FetchError("历史估值返回为空")
    rows.reverse()
    monthly = {r["TRADE_DATE"][:7]: {"date": r["TRADE_DATE"][:10], "pe_ttm": r["PE_TTM"], "pb": r["PB_MRQ"]} for r in rows}
    last = rows[-1]["TRADE_DATE"][:10]
    recent = [r for r in rows if r["TRADE_DATE"][:10] >= f"{int(last[:4]) - 2}{last[4:]}"]
    return {"from": rows[0]["TRADE_DATE"][:10], "to": last, "days": len(rows),
            "pe_ttm": _stats([r["PE_TTM"] for r in rows]), "pe_ttm_2y": _stats([r["PE_TTM"] for r in recent]), "pb": _stats([r["PB_MRQ"] for r in rows]),
            "monthly": list(monthly.values()), "source": "东方财富 RPT_VALUEANALYSIS_DET"}


def _stats(values: list) -> dict | None:
    """最低、中位、最高，以及现在处在什么位置（比多少比例的交易日贵）。亏损时的负倍数不参与。"""
    good = [v for v in values if v is not None and v > 0]
    if not good or values[-1] is None or values[-1] <= 0:
        return None
    now = values[-1]
    return {"now": now, "low": min(good), "median": median(good), "high": max(good),
            "percentile": sum(v < now for v in good) / len(good)}


def fetch_peers(http: Http, company: Company, quote: dict, codes: list[str] | None = None, count: int = 3) -> list[dict]:
    """同行：默认取同一行业板块里市值最大的几家；模型觉得不合适，可以直接指定代码。"""
    if codes:
        wanted = ",".join(f'"{c}"' for c in codes)
        condition, count = f"(SECURITY_CODE in ({wanted}))", len(codes)
    elif quote.get("board_code"):
        condition = f'(BOARD_CODE="{quote["board_code"]}")'
    else:
        raise FetchError("不知道所属行业板块，无法自动选同行")
    rows = _valuation(http, "同行估值", condition + f"(TRADE_DATE='{quote['date']}')", "TOTAL_MARKET_CAP", count + 1)
    peers = [r for r in rows if r["SECURITY_CODE"] != company.code][:count]
    if not peers:
        raise FetchError("没有找到同行")
    return [{"code": r["SECURITY_CODE"], "name": r["SECURITY_NAME_ABBR"], **_snapshot(r), **_peer_finance(http, r)} for r in peers]


def _peer_finance(http: Http, r: dict) -> dict:
    """同行最近一个完整年度的主要指标；latest 是最近一期，增速有年初至今的，也有单季的。"""
    rows, _ = query(http, f"同行财务-{r['SECURITY_CODE']}", VALUATION, {
        "type": "RPT_F10_FINANCE_MAINFINADATA", "sty": "APP_F10_MAINFINADATA", "filter": f'(SECUCODE="{r["SECUCODE"]}")',
        "st": "REPORT_DATE", "sr": "-1", "p": 1, "ps": 8, "source": "HSF10", "client": "PC"})
    year = next((x for x in rows if x["REPORT_DATE"][5:10] == "12-31"), None)
    if year is None:
        raise FetchError(f"{r['SECURITY_NAME_ABBR']}没有年度财务数据")
    percent = lambda key, row=year: None if row.get(key) is None else row[key] / 100
    now = rows[0]
    latest = {"period": now["REPORT_DATE"][:10], "revenue": now.get("TOTALOPERATEREVE"), "parent_net_profit": now.get("PARENTNETPROFIT"),
              "revenue_growth": percent("TOTALOPERATEREVETZ", now), "parent_profit_growth": percent("PARENTNETPROFITTZ", now),
              "quarter_revenue_growth": percent("DJD_TOI_YOY", now), "quarter_parent_profit_growth": percent("DJD_DPNP_YOY", now),
              "gross_margin": percent("XSMLL", now)}
    return {"year": year["REPORT_DATE"][:4], "revenue": year.get("TOTALOPERATEREVE"), "parent_net_profit": year.get("PARENTNETPROFIT"),
            "revenue_growth": percent("TOTALOPERATEREVETZ"), "parent_profit_growth": percent("PARENTNETPROFITTZ"),
            "gross_margin": percent("XSMLL"), "roe_weighted": percent("ROEJQ"), "latest": latest}
