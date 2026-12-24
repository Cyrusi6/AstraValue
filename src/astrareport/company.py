"""把用户输入的名字或代码，变成唯一的一家 A 股公司。"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .http import FetchError, Http

SEARCH = "https://searchapi.eastmoney.com/api/suggest/get"
REPORT_PAGE = "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index"
PROFILE = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
NOT_SUPPORTED = {"1": "证券公司", "2": "保险公司", "3": "银行"}


class CompanyError(ValueError):
    """找不到公司、名字有歧义，或这类公司首版不支持。"""


@dataclass(frozen=True)
class Company:
    code: str
    name: str

    @property
    def exchange(self) -> str:
        return {"6": "SH", "0": "SZ", "3": "SZ"}.get(self.code[0], "BJ")

    @property
    def secucode(self) -> str:
        return f"{self.code}.{self.exchange}"


def find_company(http: Http, text: str) -> Company:
    text = text.strip()
    data = http.json("公司搜索", SEARCH, params={"input": text, "type": "14", "count": "10"})
    rows = (data.get("QuotationCodeTable") or {}).get("Data") or []
    found = [Company(r["Code"], r["Name"].replace(" ", "")) for r in rows
             if r.get("Classify") == "AStock" and re.fullmatch(r"\d{6}", r.get("Code", ""))]
    exact = [c for c in found if text in (c.code, c.name)]
    if len(exact) == 1:
        return exact[0]
    if len(found) == 1:
        return found[0]
    if not found:
        raise CompanyError(f"没有找到 A 股公司：{text}")
    raise CompanyError("名字对应多家公司，请说得具体些：" + "、".join(f"{c.name}({c.code})" for c in found))


def check_supported(http: Http, company: Company) -> str:
    """银行、保险、券商、地产开发要另一套分析办法，首版不做，提前停下。返回报表页面，里面有科目的中文名。"""
    page = http.request("GET", REPORT_PAGE, params={"type": "web", "code": company.exchange + company.code}).text
    match = re.search(r'id="hidctype"[^>]*value="(\d)"', page)
    kind = match.group(1) if match else None
    if kind in NOT_SUPPORTED:
        raise CompanyError(f"{company.name}是{NOT_SUPPORTED[kind]}，首版还不支持")
    if is_developer(http, company):
        raise CompanyError(f"{company.name}是地产开发公司，首版还不支持")
    return page


def is_developer(http: Http, company: Company) -> bool:
    """报表格式和一般公司一样，只能看行业分类。查不到行业就放行。"""
    try:
        data = http.json("行业", PROFILE, params={"reportName": "RPT_F10_ORG_BASICINFO", "columns": "SECUCODE,EM2016", "pageNumber": 1, "pageSize": 1,
                                                "filter": f'(SECUCODE="{company.secucode}")', "source": "HSF10", "client": "PC"})
    except FetchError:
        return False
    rows = (data.get("result") or {}).get("data") or [{}]
    return (rows[0].get("EM2016") or "").startswith("房地产-房地产开发")
