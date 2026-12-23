"""财务指标公式：输入一期或相邻两期的报表数字，输出比率。搬自旧项目 formulas.py。"""
from __future__ import annotations


def safe_div(a: float | None, b: float | None) -> float | None:
    """任何一边缺失或除数为 0 时返回 None，不用 0 冒充。"""
    if a is None or b is None or b == 0:
        return None
    return a / b


def cagr(begin: float, end: float, years: float) -> float | None:
    """年均复合增长率；期初不为正或期末为负时没有意义，返回 None。"""
    if begin is None or end is None or begin <= 0 or end < 0 or years <= 0:
        return None
    return (end / begin) ** (1 / years) - 1


def growth(now: float | None, before: float | None) -> float | None:
    """同比增速；上期不为正时返回 None，避免扭亏时算出没有意义的数。"""
    if now is None or before is None or before <= 0:
        return None
    return now / before - 1


def single_quarter(ytd: float | None, previous_ytd: float | None, quarter: int) -> float | None:
    """年初至今的累计数减去上一季累计数，得到单季数。"""
    if quarter not in (1, 2, 3, 4):
        raise ValueError("quarter 必须是 1 到 4")
    if quarter == 1:
        return ytd
    if ytd is None or previous_ytd is None:
        return None
    return ytd - previous_ytd


def total(*values: float | None) -> float | None:
    """求和；报表里没有的科目按没有这项处理，全部缺失才返回 None。"""
    known = [v for v in values if v is not None]
    return sum(known) if known else None


def interest_bearing_debt(v: dict) -> float | None:
    return total(v.get("short_loan"), v.get("current_part_of_debt"), v.get("long_loan"),
                 v.get("bonds"), v.get("lease_liability"))


def dupont(profit, revenue, average_assets, average_equity) -> dict[str, float | None]:
    """ROE = 净利率 × 资产周转率 × 权益乘数。"""
    margin = safe_div(profit, revenue)
    turnover = safe_div(revenue, average_assets)
    multiplier = safe_div(average_assets, average_equity)
    roe = None if None in (margin, turnover, multiplier) else margin * turnover * multiplier
    return {"net_margin": margin, "asset_turnover": turnover, "equity_multiplier": multiplier, "roe": roe}


def period_metrics(now: dict, before: dict | None = None) -> dict[str, float | None]:
    """一个完整年度的指标。before 是上一年，用于增速和平均余额。"""
    before = before or {}
    revenue = now.get("revenue")
    ocf, capex = now.get("operating_cash_flow"), now.get("capex")
    average = lambda key: ((now[key] + before[key]) / 2
                           if now.get(key) is not None and before.get(key) is not None else None)
    cost = now.get("operating_cost")
    result = {
        "revenue_growth": growth(revenue, before.get("revenue")),
        "parent_profit_growth": growth(now.get("parent_net_profit"), before.get("parent_net_profit")),
        "gross_margin": safe_div(None if revenue is None or cost is None else revenue - cost, revenue),
        "parent_net_margin": safe_div(now.get("parent_net_profit"), revenue),
        "selling_ratio": safe_div(now.get("selling_expense"), revenue),
        "admin_ratio": safe_div(now.get("admin_expense"), revenue),
        "rd_ratio": safe_div(now.get("rd_expense"), revenue),
        "adjusted_profit_share": safe_div(now.get("adjusted_profit"), now.get("parent_net_profit")),
        "free_cash_flow": None if ocf is None or capex is None else ocf - abs(capex),
        "cash_to_profit": safe_div(ocf, now.get("net_profit")),
        "debt_to_assets": safe_div(now.get("total_liabilities"), now.get("total_assets")),
        "current_ratio": safe_div(now.get("current_assets"), now.get("current_liabilities")),
        "interest_bearing_debt": interest_bearing_debt(now),
        "goodwill_to_equity": safe_div(now.get("goodwill"), now.get("total_equity")),
        "roe": safe_div(now.get("parent_net_profit"), average("parent_equity")),
    }
    split = dupont(now.get("parent_net_profit"), revenue, average("total_assets"), average("parent_equity"))
    result["asset_turnover"], result["equity_multiplier"] = split["asset_turnover"], split["equity_multiplier"]
    return result


METRIC_LABELS = {  # 名称, 显示方式（% 百分比，亿 金额，倍）
    "revenue_growth": ("营业收入增速", "%"), "parent_profit_growth": ("归母净利润增速", "%"),
    "gross_margin": ("毛利率", "%"), "parent_net_margin": ("归母净利率", "%"),
    "selling_ratio": ("销售费用率", "%"), "admin_ratio": ("管理费用率", "%"), "rd_ratio": ("研发费用率", "%"),
    "adjusted_profit_share": ("扣非占归母净利润", "%"), "free_cash_flow": ("自由现金流", "亿"),
    "cash_to_profit": ("经营现金流/净利润", "倍"), "debt_to_assets": ("资产负债率", "%"),
    "current_ratio": ("流动比率", "倍"), "interest_bearing_debt": ("有息负债", "亿"),
    "goodwill_to_equity": ("商誉/净资产", "%"), "roe": ("ROE（归母，平均净资产）", "%"),
    "asset_turnover": ("资产周转率", "倍"), "equity_multiplier": ("权益乘数", "倍"),
}
