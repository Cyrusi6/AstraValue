"""估值公式：假设全部由模型给出，这里只负责算。搬自旧项目 valuation.py，去掉默认假设和保险专用方法。"""
from __future__ import annotations

import math


class ValuationError(ValueError):
    """输入缺失或不合理，算不出有意义的结果。"""


def _positive(**values: float) -> None:
    bad = [name for name, v in values.items() if v is None or not math.isfinite(v) or v <= 0]
    if bad:
        raise ValuationError("必须是大于 0 的数：" + "、".join(bad))


def multiple(per_share: float, target_multiple: float) -> float:
    """每股指标 × 倍数，市盈率、市净率、市销率通用。"""
    _positive(per_share=per_share, target_multiple=target_multiple)
    return per_share * target_multiple


def sensitivity(per_share: float, growths: list[float], multiples: list[float]) -> list[dict]:
    """盈利增长和倍数各取几个值时的每股价值，用来画敏感性图。"""
    return [{"growth": g, "multiple": m, "value": multiple(per_share * (1 + g), m)}
            for g in growths for m in multiples]


def project(base: float, growth_rates: list[float]) -> list[float]:
    if not growth_rates:
        raise ValuationError("至少要有一年的增长率")
    if any(g <= -1 for g in growth_rates):
        raise ValuationError("增长率不能小于等于 -100%")
    flows, current = [], base
    for g in growth_rates:
        current *= 1 + g
        flows.append(current)
    return flows


def present_value(flows: list[float], discount_rate: float, terminal_growth: float) -> float:
    """逐年折现，加上永续增长的终值。"""
    if discount_rate <= 0 or discount_rate <= terminal_growth:
        raise ValuationError("折现率必须为正，并且大于永续增长率")
    if not flows or flows[-1] <= 0:
        raise ValuationError("最后一年的现金流必须为正")
    explicit = sum(v / (1 + discount_rate) ** year for year, v in enumerate(flows, 1))
    terminal = flows[-1] * (1 + terminal_growth) / (discount_rate - terminal_growth)
    return explicit + terminal / (1 + discount_rate) ** len(flows)


def dcf(base_cash_flow: float, growth_rates: list[float], discount_rate: float, terminal_growth: float,
        shares: float, net_debt: float = 0.0) -> float:
    """现金流折现的每股价值。

    企业自由现金流配 WACC 并扣净负债；股权自由现金流配股权成本，net_debt 填 0。
    """
    _positive(base_cash_flow=base_cash_flow, shares=shares)
    value = present_value(project(base_cash_flow, growth_rates), discount_rate, terminal_growth) - net_debt
    if value <= 0:
        raise ValuationError("算出的股权价值不为正")
    return value / shares


def dividend_discount(dividend_per_share: float, growth_rates: list[float], cost_of_equity: float,
                      terminal_growth: float) -> float:
    """股利折现的每股价值。"""
    _positive(dividend_per_share=dividend_per_share)
    return present_value(project(dividend_per_share, growth_rates), cost_of_equity, terminal_growth)


def implied_growth(price: float, shares: float, base_cash_flow: float, discount_rate: float,
                   terminal_growth: float, years: int, net_debt: float = 0.0) -> float:
    """反推：现在的股价相当于市场假设未来 years 年现金流每年增长多少。"""
    _positive(price=price, shares=shares, base_cash_flow=base_cash_flow)
    if not 1 <= years <= 30:
        raise ValuationError("years 要在 1 到 30 之间")
    target = price * shares + net_debt
    value = lambda g: present_value(project(base_cash_flow, [g] * years), discount_rate, terminal_growth)
    low, high = -0.5, 1.0
    if not value(low) <= target <= value(high):
        raise ValuationError("在每年 -50% 到 100% 之间找不到对应的增长率")
    for _ in range(100):
        middle = (low + high) / 2
        low, high = (middle, high) if value(middle) < target else (low, middle)
    return (low + high) / 2


def implied_return(price: float, value_at, terminal_growth: float) -> float:
    """反推：按现价买入、一直拿着，每年大概赚多少。

    value_at 是“要求的年回报 → 每股价值”的函数，例如 lambda r: dcf(现金流, [0.04] * 5, r, 0.03, 股数)。
    回报越高价值越低，找到价值正好等于现价的那个；它必须高于长期增速，否则价值没有上限。
    """
    _positive(price=price)
    low, high = terminal_growth + 0.0001, 0.5
    if not value_at(high) <= price <= value_at(low):
        raise ValuationError("在长期增速到 50% 之间找不到对应的年回报")
    for _ in range(100):
        middle = (low + high) / 2
        low, high = (middle, high) if value_at(middle) > price else (low, middle)
    return (low + high) / 2


def residual_income(book_per_share: float, roe: float, cost_of_equity: float, payout: float, years: int,
                    terminal_growth: float) -> float:
    """剩余收益：净资产加上未来超过股权成本的那部分收益。"""
    _positive(book_per_share=book_per_share, roe=roe, cost_of_equity=cost_of_equity)
    if not 0 <= payout <= 1 or years < 1 or cost_of_equity <= terminal_growth:
        raise ValuationError("分红率要在 0 到 1 之间，年数至少为 1，股权成本要大于永续增长率")
    book, value, excess = book_per_share, book_per_share, 0.0
    for year in range(1, years + 1):
        excess = book * (roe - cost_of_equity)
        value += excess / (1 + cost_of_equity) ** year
        book += book * roe * (1 - payout)
    terminal = excess * (1 + terminal_growth) / (cost_of_equity - terminal_growth)
    return value + terminal / (1 + cost_of_equity) ** years


def sum_of_parts(values: list[float], shares: float, net_debt: float = 0.0) -> float:
    """分部估值：各业务价值相加，扣净负债，除以股数。"""
    _positive(shares=shares)
    if not values:
        raise ValuationError("至少要有一项业务")
    return (sum(values) - net_debt) / shares


def expected_return(price: float, value: float, dividend_per_share: float = 0.0) -> float:
    """含分红的预期回报。"""
    _positive(price=price)
    return (value + dividend_per_share) / price - 1
