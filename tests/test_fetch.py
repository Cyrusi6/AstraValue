"""取数流程：用假的网站返回，检查重试、换备选、停下和只记缺口这几种情况。"""
import json

import httpx
import pytest

from astrareport import datasets, filings, market, statements
from astrareport.company import Company, CompanyError, check_supported, find_company
from astrareport.http import FetchError, Http
from astrareport.pack import _checks

MAOTAI = Company("600519", "贵州茅台")


def fake(tmp_path, handler):
    return Http(tmp_path, httpx.Client(transport=httpx.MockTransport(handler)), wait=0)


def search_rows(*rows):
    return {"QuotationCodeTable": {"Data": [{"Code": c, "Name": n, "Classify": k} for c, n, k in rows]}}


def test_retry_after_disconnect_and_raw_copy(tmp_path):
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            raise httpx.ConnectError("断线")
        return httpx.Response(200, json={"a": 1})

    assert fake(tmp_path, handler).json("样例", "https://x.test/a") == {"a": 1}
    assert len(calls) == 3 and json.loads((tmp_path / "样例.json").read_text("utf-8")) == {"a": 1}


def test_find_company(tmp_path):
    http = fake(tmp_path, lambda r: httpx.Response(200, json=search_rows(("000333", "美的集团", "AStock"), ("00300", "美的集团", "HK"))))
    assert find_company(http, "美的集团").secucode == "000333.SZ"
    http = fake(tmp_path, lambda r: httpx.Response(200, json=search_rows(("600000", "甲一", "AStock"), ("600001", "甲二", "AStock"))))
    with pytest.raises(CompanyError, match="多家"):
        find_company(http, "甲")


def test_bank_is_rejected(tmp_path):
    http = fake(tmp_path, lambda r: httpx.Response(200, text='<input id="hidctype" type="hidden" value="3" />'))
    with pytest.raises(CompanyError, match="银行"):
        check_supported(http, Company("600036", "招商银行"))


def test_developer_is_rejected_but_property_service_is_not(tmp_path):
    def site(industry, status=200):
        return lambda r: httpx.Response(200, text='value="4"') if "emweb" in r.url.host else httpx.Response(status, json={"result": {"data": [{"EM2016": industry}]}})
    with pytest.raises(CompanyError, match="地产开发"):
        check_supported(fake(tmp_path, site("房地产-房地产开发-房地产开发")), Company("600002", "乙"))
    check_supported(fake(tmp_path, site("房地产-房地产服务-房地产服务")), Company("600002", "乙"))
    check_supported(fake(tmp_path, site("房地产-房地产开发-房地产开发", 500)), Company("600002", "乙"))  # 查不到行业就放行


def test_schedule_prefers_the_actual_day(tmp_path):
    row = lambda code, period, booked, actual=None: {"SECURITY_CODE": code, "REPORT_DATE": period + " 00:00:00", "APPOINT_PUBLISH_DATE": booked and booked + " 00:00:00", "ACTUAL_PUBLISH_DATE": actual}
    rows = [row("600001", "2026-09-30", "2026-10-30", "2026-10-31 00:00:00"), row("600001", "2026-12-31", "2027-04-26"), row("600002", "2026-12-31", None)]
    http = fake(tmp_path, lambda r: httpx.Response(200, json={"code": 0, "result": {"data": rows, "count": 3}}))
    assert market.fetch_schedule(http, ["600001", "600002"], "2026-09-30") == {"600001": {"2026-09-30": "2026-10-31", "2026-12-31": "2027-04-26"}, "600002": {}}
    assert market.fetch_schedule(http, [], "2026-09-30") == {}


def sina_reply(request):
    if "eastmoney" in request.url.host:
        return httpx.Response(500)
    titles = {spec[2]: "10" for _, _, fields in statements.TABLES.values() for spec in fields.values() if spec[2]}
    items = [{"item_title": t, "item_value": v} for t, v in titles.items()]
    return httpx.Response(200, json={"result": {"data": {"report_list": {"20251231": {"data": items}}}}})


def test_statements_fall_back_to_sina(tmp_path):
    rows, used = statements.fetch_statements(fake(tmp_path, sina_reply), MAOTAI)
    assert set(used.values()) == {"新浪财经"} and rows["2025-12-31"]["revenue"] == 10.0
    assert rows["2025-12-31"]["adjusted_profit"] is None


def test_statements_keep_notes(tmp_path):
    def handler(request):
        if "DateAjax" in str(request.url):
            return httpx.Response(200, json={"data": [{"REPORT_DATE": "2025-12-31 00:00:00"}]})
        return httpx.Response(200, json={"data": [{"REPORT_DATE": "2025-12-31 00:00:00", "NOTE_RECE": 3, "FINANCE_RECE": 7}]})

    row = statements.fetch_statements(fake(tmp_path, handler), MAOTAI)[0]["2025-12-31"]
    assert (row["notes_receivable"], row["notes_to_discount"]) == (3, 7)


def test_statements_stop_when_both_sources_fail(tmp_path):
    with pytest.raises(FetchError, match="东方财富.*新浪财经"):
        statements.fetch_statements(fake(tmp_path, lambda r: httpx.Response(500)), MAOTAI)


def test_quote_falls_back_to_tencent(tmp_path):
    v = [""] * 80
    v[2], v[3], v[30], v[39], v[46], v[73] = "600519", "1500", "20261222161421", "20", "7", "1000"

    def handler(request):
        return httpx.Response(200, content=f'v="{"~".join(v)}";'.encode("gbk")) if "gtimg" in request.url.host else httpx.Response(500)

    quote = market.fetch_quote(fake(tmp_path, handler), MAOTAI)
    assert quote["source"] == "腾讯行情" and quote["market_cap"] == 1_500_000 and quote["date"] == "2026-12-22"


def test_history_keeps_two_year_daily_stats(tmp_path):
    days = [("2026-12-22", 23), ("2026-12-21", 30), ("2025-06-30", 18), ("2024-12-22", 20), ("2024-12-21", 90), ("2022-01-04", 50)]
    rows = [{"TRADE_DATE": f"{d} 00:00:00", "PE_TTM": pe, "PB_MRQ": 5} for d, pe in days]
    history = market.fetch_history(fake(tmp_path, lambda r: httpx.Response(200, json={"code": 0, "result": {"data": rows}})), MAOTAI)
    assert history["pe_ttm_2y"] == {"now": 23, "low": 18, "median": 21.5, "high": 30, "percentile": 0.5}
    assert history["pe_ttm"]["high"] == 90 and [m["pe_ttm"] for m in history["monthly"]][-1] == 23


def test_quarterly_and_missing():
    rows = {p: {"revenue": r, "cash": c, "eps": 1} for p, r, c in
            (("2025-03-31", 10, 1), ("2025-06-30", 25, 2), ("2025-09-30", 45, 3), ("2025-12-31", 70, 4))}
    quarters = statements.quarterly(rows)
    assert [q["revenue"] for q in quarters.values()] == [10, 15, 20, 25]
    assert quarters["2025-12-31"]["cash"] == 4 and "eps" not in quarters["2025-12-31"]
    assert statements.trailing(quarters, "revenue") == 70
    assert any("完整年度" in p for p in statements.missing(rows))


def test_empty_is_not_failure(tmp_path):
    empty = fake(tmp_path, lambda r: httpx.Response(200, json={"code": 9201, "result": None, "message": "返回数据为空"}))
    result = datasets.fetch_dataset(empty, MAOTAI, "pledges")
    assert result["rows"] == [] and "年报" in result["note"]
    broken = fake(tmp_path, lambda r: httpx.Response(200, json={"code": 9501, "result": None, "message": "报表不存在"}))
    with pytest.raises(FetchError, match="报表不存在"):
        datasets.fetch_dataset(broken, MAOTAI, "pledges")


def test_pick_latest_full_report():
    a = lambda title, t: {"announcementTitle": title, "announcementTime": t}
    items = [a("2025年年度报告", 1), a("2025年年度报告摘要", 2), a("2025年年度报告（英文版）", 3), a("2025年年度报告（更正后）", 4), a("2026年半年度报告", 5)]
    assert filings.pick(items, filings.KINDS["年报"][1])["announcementTime"] == 4
    assert filings.pick(items, filings.KINDS["中报"][1])["announcementTime"] == 5
    items = [a("2026年第一季度报告", 6), a("甲公司2026年第三季度报告", 7), a("2026年第三季度报告（英文版）", 8), a("2026年三季报披露提示性公告", 9)]
    assert filings.pick(items, filings.KINDS["季报"][1])["announcementTime"] == 7


def test_checks_flag_mismatch():
    pack = {"annual": {"2025-12-31": {"total_assets": 100, "total_liabilities": 40, "total_equity": 50}}, "quarterly": {},
            "quote": {"market_cap": 1000, "price": 10, "total_shares": 100, "pe_ttm": 20}, "shares": {"total": 100},
            "ttm": {"parent_net_profit": 50}}
    assert [c["name"] for c in _checks(pack) if not c["ok"]] == ["2025-12-31 资产 = 负债 + 权益"]


def test_bond_yield_skips_days_without_a_number(tmp_path):
    rows = [{"SOLAR_DATE": "2026-12-23 00:00:00", "EMM00166466": None}, {"SOLAR_DATE": "2026-12-22 00:00:00", "EMM00166466": 1.5207}]
    asked = []
    http = fake(tmp_path, lambda r: asked.append(r.url.params["filter"]) or httpx.Response(200, json={"code": 0, "result": {"data": rows, "count": 2}}))
    found = market.fetch_bond(http, "2026-12-23")
    assert (found["date"], found["value"]) == ("2026-12-22", 0.015207) and asked == ["(SOLAR_DATE<='2026-12-23')"]
    with pytest.raises(FetchError, match="国债"):
        market.fetch_bond(fake(tmp_path, lambda r: httpx.Response(200, json={"code": 9201, "result": None})), "2026-12-23")
