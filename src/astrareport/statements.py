"""三大报表：主要来源东方财富，失败时换新浪。金额单位都是元，利润表和现金流量表是年初至今累计数。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from .company import Company
from .formulas import single_quarter
from .http import FetchError, Http

EASTMONEY = "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/"
SINA = "https://quotes.sina.cn/cn/api/openapi.php/CompanyFinanceService.getFinanceReport2022"

# 我们的字段: (中文名, 东方财富字段, 新浪科目名)
BALANCE = {
    "cash": ("货币资金", "MONETARYFUNDS", "货币资金"),
    "lend_fund": ("拆出资金", "LEND_FUND", "拆出资金"),
    "trading_assets": ("交易性金融资产", "TRADE_FINASSET_NOTFVTPL", "交易性金融资产"),
    "notes_receivable": ("应收票据", "NOTE_RECE", "应收票据"),
    "notes_to_discount": ("应收款项融资", "FINANCE_RECE", "应收款项融资"),
    "receivables": ("应收账款", "ACCOUNTS_RECE", "应收账款"),
    "prepayment": ("预付款项", "PREPAYMENT", "预付款项"),
    "inventory": ("存货", "INVENTORY", "存货"),
    "contract_assets": ("合同资产", "CONTRACT_ASSET", "合同资产"),
    "noncurrent_due_1y": ("一年内到期的非流动资产", "NONCURRENT_ASSET_1YEAR", "一年内到期的非流动资产"),
    "current_assets": ("流动资产合计", "TOTAL_CURRENT_ASSETS", "流动资产合计"),
    "fixed_assets": ("固定资产", "FIXED_ASSET", "固定资产及清理合计"),
    "construction": ("在建工程", "CIP", "在建工程合计"),
    "intangible": ("无形资产", "INTANGIBLE_ASSET", "无形资产"),
    "goodwill": ("商誉", "GOODWILL", "商誉"),
    "total_assets": ("资产总计", "TOTAL_ASSETS", "资产总计"),
    "short_loan": ("短期借款", "SHORT_LOAN", "短期借款"),
    "payables": ("应付账款", "ACCOUNTS_PAYABLE", "应付账款"),
    "contract_liability": ("合同负债", "CONTRACT_LIAB", "合同负债"),
    "current_part_of_debt": ("一年内到期的非流动负债", "NONCURRENT_LIAB_1YEAR", "一年内到期的非流动负债"),
    "current_liabilities": ("流动负债合计", "TOTAL_CURRENT_LIAB", "流动负债合计"),
    "long_loan": ("长期借款", "LONG_LOAN", "长期借款"),
    "bonds": ("应付债券", "BOND_PAYABLE", "应付债券"),
    "lease_liability": ("租赁负债", "LEASE_LIAB", "租赁负债"),
    "total_liabilities": ("负债合计", "TOTAL_LIABILITIES", "负债合计"),
    "parent_equity": ("归母净资产", "TOTAL_PARENT_EQUITY", "归属于母公司股东权益合计"),
    "minority_equity": ("少数股东权益", "MINORITY_EQUITY", "少数股东权益"),
    "total_equity": ("所有者权益合计", "TOTAL_EQUITY", "所有者权益(或股东权益)合计"),
}
INCOME = {
    "total_revenue": ("营业总收入", "TOTAL_OPERATE_INCOME", "营业总收入"),
    "revenue": ("营业收入", "OPERATE_INCOME", "营业收入"),
    "operating_cost": ("营业成本", "OPERATE_COST", "营业成本"),
    "taxes": ("税金及附加", "OPERATE_TAX_ADD", "营业税金及附加"),
    "selling_expense": ("销售费用", "SALE_EXPENSE", "销售费用"),
    "admin_expense": ("管理费用", "MANAGE_EXPENSE", "管理费用"),
    "rd_expense": ("研发费用", "RESEARCH_EXPENSE", "研发费用"),
    "finance_expense": ("财务费用", "FINANCE_EXPENSE", "财务费用"),
    "invest_income": ("投资收益", "INVEST_INCOME", "投资收益"),
    "fair_value_change": ("公允价值变动收益", "FAIRVALUE_CHANGE_INCOME", "公允价值变动收益"),
    "asset_impairment": ("资产减值损失", "ASSET_IMPAIRMENT_INCOME", "资产减值损失"),
    "credit_impairment": ("信用减值损失", "CREDIT_IMPAIRMENT_INCOME", "信用减值损失"),
    "operating_profit": ("营业利润", "OPERATE_PROFIT", "营业利润"),
    "pretax_profit": ("利润总额", "TOTAL_PROFIT", "利润总额"),
    "income_tax": ("所得税费用", "INCOME_TAX", "所得税费用"),
    "net_profit": ("净利润", "NETPROFIT", "净利润"),
    "parent_net_profit": ("归母净利润", "PARENT_NETPROFIT", "归属于母公司所有者的净利润"),
    "adjusted_profit": ("扣非归母净利润", "DEDUCT_PARENT_NETPROFIT", None),
    "eps": ("基本每股收益", "BASIC_EPS", "基本每股收益"),
}
CASHFLOW = {
    "cash_from_sales": ("销售商品收到的现金", "SALES_SERVICES", "销售商品、提供劳务收到的现金"),
    "operating_cash_flow": ("经营现金流净额", "NETCASH_OPERATE", "经营活动产生的现金流量净额"),
    "capex": ("购建长期资产支付的现金", "CONSTRUCT_LONG_ASSET", "购建固定资产、无形资产和其他长期资产所支付的现金"),
    "investing_cash_flow": ("投资现金流净额", "NETCASH_INVEST", "投资活动产生的现金流量净额"),
    "dividends_paid": ("分红和付息支付的现金", "ASSIGN_DIVIDEND_PORFIT", "分配股利、利润或偿付利息所支付的现金"),
    "financing_cash_flow": ("筹资现金流净额", "NETCASH_FINANCE", "筹资活动产生的现金流量净额"),
    "ending_cash": ("期末现金及等价物", "END_CCE", "期末现金及现金等价物余额"),
}
TABLES = {"资产负债表": ("zcfzb", "fzb", BALANCE), "利润表": ("lrb", "lrb", INCOME), "现金流量表": ("xjllb", "llb", CASHFLOW)}
LABELS = {key: spec[0] for _, _, fields in TABLES.values() for key, spec in fields.items()}
KEY_FIELDS = ("total_assets", "total_liabilities", "parent_equity", "revenue", "parent_net_profit", "operating_cash_flow")
FLOW_FIELDS = [k for k in (*INCOME, *CASHFLOW) if k not in ("eps", "ending_cash")]


def _eastmoney(http: Http, company: Company, table: str, count: int) -> tuple[dict[str, dict], list[str]]:
    """返回（各期数据，该有却没给的报告期）。"""
    path, _, fields = TABLES[table]
    common = {"companyType": "4", "reportDateType": "0", "code": company.exchange + company.code}
    listed = http.json(f"{table}-报告期", EASTMONEY + path + "DateAjaxNew", params=common).get("data") or []
    dates = [row["REPORT_DATE"][:10] for row in listed][:count]
    result = {}
    for start in range(0, len(dates), 5):  # 接口一次最多给 5 期
        batch = dates[start:start + 5]
        rows = http.json(f"{table}-{batch[0]}", EASTMONEY + path + "AjaxNew",
                         params={**common, "reportType": "1", "dates": ",".join(batch)}).get("data") or []
        for row in rows:
            result[row["REPORT_DATE"][:10]] = {k: row.get(spec[1]) for k, spec in fields.items()}
    return result, [d for d in dates if d not in result]


def _sina(http: Http, company: Company, table: str, count: int) -> tuple[dict[str, dict], list[str]]:
    _, source, fields = TABLES[table]
    data = http.json(f"{table}-新浪", SINA, params={
        "paperCode": company.exchange.lower() + company.code, "source": source, "type": "0", "page": "1", "num": str(count)})
    reports = ((data.get("result") or {}).get("data") or {}).get("report_list") or {}
    result = {}
    for day, report in reports.items():
        values: dict[str, str] = {}
        for item in report["data"]:
            values.setdefault(item["item_title"], item["item_value"])
        result[f"{day[:4]}-{day[4:6]}-{day[6:]}"] = {
            k: float(values[spec[2]]) if values.get(spec[2]) not in (None, "") else None for k, spec in fields.items()}
    return result, []


def fetch_statements(http: Http, company: Company, count: int = 25) -> tuple[dict[str, dict], dict[str, str]]:
    """返回 {报告期: {字段: 数值}} 和每张表用了哪个来源。取不到就抛 FetchError。"""
    with ThreadPoolExecutor(3) as pool:
        loaded = list(pool.map(lambda table: _load(http, company, table, count), TABLES))
    merged: dict[str, dict] = {}
    for _, rows in loaded:
        for period, values in rows.items():
            merged.setdefault(period, {}).update(values)
    return dict(sorted(merged.items())), {table: source for table, (source, _) in zip(TABLES, loaded)}


def _load(http: Http, company: Company, table: str, count: int) -> tuple[str, dict[str, dict]]:
    """先东方财富，取不到或者缺了几期，再试新浪；都不全就用期数多的那份。"""
    problems, partial = [], []
    for source, load in (("东方财富", _eastmoney), ("新浪财经", _sina)):
        try:
            rows, lost = load(http, company, table, count)
            if rows and not lost and all(len(rows) >= len(x[1]) for x in partial):
                return source, rows
            problems.append(f"{source}：返回为空" if not rows else f"{source}：缺 {'、'.join(lost)}")
            partial += [(source, rows)] if rows else []
        except FetchError as exc:
            problems.append(f"{source}：{exc}")
    if partial:
        return max(partial, key=lambda x: len(x[1]))
    raise FetchError(f"{table}取不到。" + "；".join(problems))


def annual(statements: dict[str, dict], years: int = 6) -> dict[str, dict]:
    """最近几个完整年度；多取一年是为了算增速和平均余额。"""
    periods = [p for p in statements if p.endswith("12-31")][-years:]
    return {p: statements[p] for p in periods}


def quarterly(statements: dict[str, dict], quarters: int = 12) -> dict[str, dict]:
    """最近几个单季：利润表和现金流量表换成单季数，资产负债表仍是季末数。"""
    result = {}
    for period in list(statements)[-quarters:]:
        quarter = int(period[5:7]) // 3
        previous = {2: "03-31", 3: "06-30", 4: "09-30"}.get(quarter)
        before = statements.get(f"{period[:4]}-{previous}", {}) if previous else {}
        row = dict(statements[period])
        for key in FLOW_FIELDS:
            row[key] = single_quarter(row.get(key), before.get(key), quarter)
        row.pop("eps", None)
        result[period] = row
    return result


def missing(statements: dict[str, dict]) -> list[str]:
    """必须有的部分还缺什么：近 5 个年度和最近 12 季的关键科目。"""
    problems = []
    years, quarters = annual(statements, 5), quarterly(statements)
    if len(years) < 5:
        problems.append(f"只有 {len(years)} 个完整年度")
    if len(quarters) < 12:
        problems.append(f"只有 {len(quarters)} 个季度")
    for period, row in {**years, **quarters}.items():
        problems += [f"{period} 缺{LABELS[k]}" for k in KEY_FIELDS if row.get(k) is None]
    return problems


def trailing(quarters: dict[str, dict], key: str) -> float | None:
    """最近四个单季之和（TTM）。"""
    values = [row.get(key) for row in list(quarters.values())[-4:]]
    return None if len(values) < 4 or None in values else sum(values)
