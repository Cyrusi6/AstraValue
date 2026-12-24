"""东方财富的其他数据：每类用哪个接口、留哪些字段，都在下面这张表里。接口参数搬自旧项目 datasets.v1.json。"""
from __future__ import annotations

from dataclasses import dataclass

from .company import Company
from .http import FetchError, Http

F10 = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
WEB = "https://datacenter-web.eastmoney.com/api/data/v1/get"
VALUATION = "https://datacenter.eastmoney.com/securities/api/data/get"


@dataclass(frozen=True)
class Dataset:
    title: str
    url: str
    report: str
    sort: str
    fields: dict[str, str]          # 接口字段 -> 中文名（含单位）
    code_field: str = "SECUCODE"    # 有的接口用 600519.SH，有的用 600519
    limit: int = 50
    empty_means: str = ""           # 返回为空时要提醒的话


CHECK_REPORT = "接口没有记录，不等于没有发生，要用年报确认"
DATASETS = {
    "segments": Dataset("分产品和地区收入", F10, "RPT_F10_FN_SEGMENTSV", "REPORT_DATE,MAINOP_TYPE,MAIN_BUSINESS_INCOME", {
        "REPORT_DATE": "报告期", "BUSINESS_TYPE": "分类方式", "ACTUAL_ITEM_NAME": "项目", "MAIN_BUSINESS_INCOME": "收入（元）",
        "MBI_RATIO": "占收入比例", "MAIN_BUSINESS_COST": "成本（元）", "GROSS_RPOFIT_RATIO": "毛利率"}, limit=200),
    "dividends": Dataset("分红", WEB, "RPT_SHAREBONUS_DET", "REPORT_DATE", {
        "REPORT_DATE": "报告期", "PRETAX_BONUS_RMB": "每10股派现（元，含税）", "ASSIGN_PROGRESS": "进度",
        "EX_DIVIDEND_DATE": "除息日", "IMPL_PLAN_PROFILE": "方案"}, "SECURITY_CODE", 20),
    "repurchases": Dataset("回购", WEB, "RPTA_WEB_GETHGLIST_NEW", "DIM_DATE", {
        "REPURSTARTDATE": "开始日", "REPURENDDATE": "截止日", "REPUROBJECTIVE": "目的", "REPURAMOUNTLOWER": "计划下限（元）",
        "REPURAMOUNTLIMIT": "计划上限（元）", "REPURAMOUNT": "已回购金额（元）", "REPURNUM": "已回购股数（股）", "UPDATEDATE": "更新日"},
        "DIM_SCODE", 20),
    "holder_trades": Dataset("股东增减持", WEB, "RPT_SHARE_HOLDER_INCREASE", "END_DATE", {
        "END_DATE": "截止日", "HOLDER_NAME": "股东", "DIRECTION": "方向", "CHANGE_NUM": "变动（万股）",
        "AFTER_CHANGE_RATE": "变动占总股本（%）", "MARKET": "方式"}, "SECURITY_CODE", 20),
    "holders": Dataset("前十大股东", F10, "RPT_F10_EH_HOLDERS", "END_DATE,HOLD_NUM", {
        "END_DATE": "截止日", "HOLDER_NAME": "股东", "HOLD_NUM": "持股（股）", "HOLD_NUM_RATIO": "占总股本（%）",
        "HOLD_NUM_CHANGE": "较上期"}, limit=20),
    "controller": Dataset("控股股东和实际控制人", F10, "RPT_F10_EH_RELATION", "", {
        "HOLDER_NAME": "名称", "RELATED_RELATION": "关系", "HOLD_RATIO": "持股（%）", "END_DATE": "数据日期"}),
    "pledges": Dataset("股权质押", WEB, "RPTA_APP_ACCUMDETAILS", "NOTICE_DATE", {
        "NOTICE_DATE": "公告日", "HOLDER_NAME": "股东", "PF_NUM": "质押（股）", "PF_TSR": "占总股本（%）",
        "UNFREEZE_STATE": "状态", "PF_ORG": "质权人"}, "SECURITY_CODE", 20, CHECK_REPORT),
    "guarantees": Dataset("对外担保", WEB, "RPT_F10_ORGRES_GUARANTEE", "REPORT_DATE,GUARANTEE_AMT", {
        "REPORT_DATE": "报告期", "GUARANTEED_NAME": "被担保方", "GUARANTEED_ORG_RELATION": "关系",
        "GUARANTEE_AMT": "实际担保金额（万元）"}, limit=20, empty_means=CHECK_REPORT),
    "violations": Dataset("处罚和监管措施", WEB, "RPT_HSF9_OP_VIOLATION", "NOTICE_DATE", {
        "NOTICE_DATE": "公告日", "SOLVE_ORG": "处理机构", "PUNISH_OBJECT": "对象", "PUNISH_TYPE": "措施",
        "VIOLATE_BEHAVIOUR": "事由"}, limit=20, empty_means=CHECK_REPORT),
    "salaries": Dataset("管理层薪酬", F10, "RPT_F10_ORGINFO_SALARY", "", {
        "END_DATE": "年度", "PERSON_NAME": "姓名", "POSITION": "职务", "SALARY": "薪酬（元）"}, limit=50),
    "schedule": Dataset("财报披露日", WEB, "RPT_PUBLIC_BS_APPOIN", "REPORT_DATE", {
        "REPORT_DATE": "报告期", "REPORT_TYPE_NAME": "财报", "APPOINT_PUBLISH_DATE": "预约披露日", "ACTUAL_PUBLISH_DATE": "实际披露日"}, "SECURITY_CODE", 6),
}
DAY_FIELDS = ("日", "报告期", "年度", "数据日期")


def query(http: Http, name: str, url: str, params: dict) -> tuple[list[dict], int]:
    data = http.json(name, url, params=params)
    result = data.get("result") or {}
    rows = result.get("data") or []
    if not rows and data.get("code") not in (0, 9201):  # 9201 表示查询正常、没有记录
        raise FetchError(f"{name}：{data.get('message')}")
    return rows, result.get("count") or len(rows)


def fetch_dataset(http: Http, company: Company, key: str) -> dict:
    """取一类数据，只留表里列出的字段，字段名换成中文。"""
    d = DATASETS[key]
    code = company.secucode if d.code_field == "SECUCODE" else company.code
    web = d.url == WEB
    rows, count = query(http, d.title, d.url, {
        "reportName": d.report, "columns": "ALL", "filter": f'({d.code_field}="{code}")', "sortColumns": d.sort,
        "sortTypes": ",".join("-1" for c in d.sort.split(",") if c), "pageNumber": 1, "pageSize": d.limit,
        "source": "WEB" if web else "HSF10", "client": "WEB" if web else "PC"})
    clean = [{label: _tidy(label, row.get(field)) for field, label in d.fields.items()} for row in rows]
    note = d.empty_means if not rows else f"共 {count} 条，这里取最近 {len(rows)} 条" if count > len(rows) else ""
    return {"title": d.title, "source": f"东方财富 {d.report}", "rows": clean, "note": note}


def _tidy(label: str, value):
    if isinstance(value, str):
        return value[:10] if label.endswith(DAY_FIELDS) else value.strip()
    return value


def fetch_profile(http: Http, company: Company) -> dict:
    rows, _ = query(http, "公司概况", F10, {
        "reportName": "RPT_F10_ORG_BASICINFO", "columns": "ALL", "filter": f'(SECUCODE="{company.secucode}")',
        "pageNumber": 1, "pageSize": 1, "source": "HSF10", "client": "PC"})
    if not rows:
        raise FetchError("公司概况返回为空")
    r = rows[0]
    return {"公司全称": r.get("ORG_NAME"), "行业": r.get("EM2016"), "主营业务": r.get("MAIN_BUSINESS"),
            "简介": (r.get("ORG_PROFIE") or "").strip(), "董事长": r.get("CHAIRMAN"), "总经理": r.get("PRESIDENT"),
            "员工人数": r.get("TOTAL_NUM"), "上市日": (r.get("LISTING_DATE") or "")[:10], "H股代码": r.get("STR_CODEH"),
            "注册地址": r.get("REG_ADDRESS")}
