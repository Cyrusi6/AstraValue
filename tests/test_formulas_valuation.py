"""公式用能手算的数字核对。"""
import pytest

from astrareport import formulas as f, valuation as v


def test_single_quarter_and_missing():
    assert f.single_quarter(300, 180, 3) == 120
    assert f.single_quarter(80, None, 1) == 80
    assert f.single_quarter(300, None, 3) is None


def test_missing_values_never_become_zero():
    assert f.safe_div(1, 0) is None and f.safe_div(None, 5) is None
    assert f.growth(5, -3) is None and f.cagr(-1, 5, 3) is None
    assert f.period_metrics({"revenue": 100})["gross_margin"] is None


def test_period_metrics():
    before = {"revenue": 100, "parent_net_profit": 20, "total_assets": 200, "parent_equity": 100}
    now = {"revenue": 120, "operating_cost": 60, "parent_net_profit": 30, "net_profit": 32, "total_assets": 280,
           "parent_equity": 140, "operating_cash_flow": 40, "capex": 10, "short_loan": 5, "bonds": 7}
    m = f.period_metrics(now, before)
    assert m["revenue_growth"] == pytest.approx(0.2) and m["gross_margin"] == 0.5
    assert m["free_cash_flow"] == 30 and m["cash_to_profit"] == 1.25 and m["interest_bearing_debt"] == 12
    assert m["roe"] == pytest.approx(30 / 120)
    assert m["parent_net_margin"] * m["asset_turnover"] * m["equity_multiplier"] == pytest.approx(m["roe"])


def test_multiple_and_sensitivity():
    assert v.multiple(67.83, 19.5) == pytest.approx(1322.685)
    assert v.sensitivity(10, [0, 0.1], [20])[1]["value"] == pytest.approx(220)


def test_dcf_matches_perpetuity():
    # 每年 100、永不增长、折现率 10%，价值就是 1000；扣 200 净负债，除以 10 股。
    assert v.dcf(100, [0, 0, 0], 0.10, 0.0, shares=10, net_debt=200) == pytest.approx(80)
    assert v.dividend_discount(5, [0], 0.10, 0.0) == pytest.approx(50)


def test_implied_growth_reverses_dcf():
    price = v.dcf(100, [0.07] * 5, 0.09, 0.02, shares=10, net_debt=50)
    assert v.implied_growth(price, 10, 100, 0.09, 0.02, 5, net_debt=50) == pytest.approx(0.07)


def test_implied_return_reverses_dcf():
    value_at = lambda r: v.dcf(100, [0.05] * 5, r, 0.02, shares=10, net_debt=-50)
    assert v.implied_return(value_at(0.083), value_at, 0.02) == pytest.approx(0.083)
    with pytest.raises(v.ValuationError):
        v.implied_return(1, value_at, 0.02)


def test_residual_income_equals_book_when_roe_is_cost():
    assert v.residual_income(20, 0.1, 0.1, 0.5, 5, 0.02) == pytest.approx(20)
    # 全部分红、不增长时，价值 = 每股盈利 ÷ 股权成本。
    assert v.residual_income(20, 0.15, 0.1, 1, 5, 0.0) == pytest.approx(30)


def test_return_includes_dividend_and_bad_inputs_fail():
    assert v.expected_return(100, 105, 4) == pytest.approx(0.09)
    assert v.sum_of_parts([600, 500], 10, 100) == 100
    for bad in (lambda: v.multiple(-1, 20), lambda: v.dcf(100, [0], 0.02, 0.03, 10), lambda: v.dcf(100, [], 0.1, 0, 10)):
        with pytest.raises(v.ValuationError):
            bad()
