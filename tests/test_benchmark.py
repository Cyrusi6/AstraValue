"""大盘参照：取哪一天、哪一列，取不到怎么说，表里公司和大盘的数对不对。"""
import httpx
import pytest

from astrareport import benchmark
from astrareport.http import FetchError
from test_fetch import fake

TITLES = ["日期Date", "代码", "市盈率1（总股本）P/E1", "股息率1（总股本）D/P1", "股息率2（计算用股本）D/P2"]


class Book:
    """代替 xls 文件：新的在前，第一行是当天之后的，不能用。"""
    rows = [TITLES, ["20270105", "0", 1, 9.9, 9.9], ["20261223", "0", 14, 2.94, 2.63], ["20261222", "0", 14, 2.8, 2.6]]
    nrows = len(rows)
    sheet_by_index = lambda self, _: self
    row_values = lambda self, i: self.rows[i]


def site(days, asked):
    def handler(request):
        if request.url.path.endswith(".xls"):
            return httpx.Response(200, content=b"x")
        asked.append(dict(request.url.params))
        return httpx.Response(200, json={"code": "200", "data": days})
    return handler


def test_takes_the_day_and_total_share_yield(tmp_path, monkeypatch):
    monkeypatch.setattr(benchmark.xlrd, "open_workbook", lambda file_contents: Book())
    asked = []
    days = [{"tradeDate": "20261221", "peg": 10}, {"tradeDate": "20261222", "peg": 14}, {"tradeDate": "20261223", "peg": 12.5}, {"tradeDate": "20261224", "peg": None}]
    found = benchmark.fetch_indexes(fake(tmp_path, site(days, asked)), "2026-12-24")
    assert list(found) == ["沪深300", "中证红利"] and asked[0] == {"indexCode": "000300", "startDate": "20211224", "endDate": "20261224"}
    one = found["沪深300"]
    assert (one["date"], one["pe_ttm"], one["dividend_yield"]) == ("2026-12-23", 12.5, 0.0294) and one["pe_5y"]["percentile"] == pytest.approx(1 / 3)


def test_says_what_is_missing(tmp_path, monkeypatch):
    with pytest.raises(FetchError, match="沪深300的股息率文件打不开"):  # 网站改版，给的不是表格
        benchmark.fetch_indexes(fake(tmp_path, site([{"tradeDate": "20261223", "peg": 12}], [])), "2026-12-24")
    monkeypatch.setattr(benchmark.xlrd, "open_workbook", lambda file_contents: Book())
    with pytest.raises(FetchError, match="返回为空"):
        benchmark.fetch_indexes(fake(tmp_path, site([], [])), "2026-12-24")


def test_table_puts_company_beside_indexes():
    dividend = lambda day, cash: {"除息日": day, "每10股派现（元，含税）": cash}
    pack = {"company": {"name": "甲"}, "quote": {"date": "2026-12-23", "price": 20, "pe_ttm": 25},
            "datasets": {"dividends": {"rows": [dividend(None, None), dividend("2026-12-18", 4), dividend("2026-01-05", 2), dividend("2025-12-23", 9), dividend("2026-12-30", 9)]}},
            "indexes": {"沪深300": {"pe_ttm": 12.5, "dividend_yield": 0.0294, "pe_5y": {"percentile": 0.67}}}}
    html = benchmark.section(pack)
    cells = lambda *x: "".join(f'<td class="{"n" if i else ""}">{c}</td>' for i, c in enumerate(x))
    assert cells("甲", "25.0倍", "4.0元", "3.0元") in html  # 只算最近一年已经除息的 0.4 + 0.2 元
    assert cells("沪深300", "12.5倍", "8.0元", "2.9元") in html and "沪深300比 67% 的交易日贵" in html
    pack["quote"]["pe_ttm"], pack["datasets"] = -5, {"dividends": None}
    assert cells("甲", "亏损", "—", "—") in benchmark.section(pack)
    del pack["indexes"]
    assert benchmark.section(pack) == ""
