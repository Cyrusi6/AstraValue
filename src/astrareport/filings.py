"""最新年报、中报和季报原文：从巨潮资讯下载 PDF，再转成带页码的文字给模型读。"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import fitz

from .company import Company
from .http import FetchError, Http

CNINFO = "https://www.cninfo.com.cn/new/"
FILES = "https://static.cninfo.com.cn/"
KINDS = {"年报": ("category_ndbg_szsh", r"(?<!半)年度报告|年年度报告|年报"), "中报": ("category_bndbg_szsh", r"半年度报告|中期报告"),
         "季报": ("category_yjdbg_szsh;category_sjdbg_szsh", r"[一三]季(?:度)?报")}  # 季报取一季报和三季报里最新的一份
SKIP = re.compile(r"摘要|英文|取消|提示性|说明|English", re.I)


def pick(announcements: list[dict], pattern: str) -> dict | None:
    """最新一份中文全文；有更正后的版本时，发布更晚的排在前面。"""
    good = [a for a in announcements if re.search(pattern, a["announcementTitle"]) and not SKIP.search(a["announcementTitle"])]
    return max(good, key=lambda a: a["announcementTime"], default=None)


def fetch_filing(http: Http, company: Company, kind: str, folder: Path) -> dict:
    category, pattern = KINDS[kind]
    found = http.json(f"{kind}-巨潮公司搜索", CNINFO + "information/topSearch/query", "POST", data={"keyWord": company.code, "maxNum": 10})
    org = next((x["orgId"] for x in found if x["code"] == company.code), None)
    if org is None:
        raise FetchError("巨潮没有找到这家公司")
    since = date.today() - timedelta(days=550)
    data = http.json(f"{kind}公告", CNINFO + "hisAnnouncement/query", "POST", data={
        "pageNum": 1, "pageSize": 30, "tabName": "fulltext", "column": "sse" if company.exchange == "SH" else "szse",
        "stock": f"{company.code},{org}", "category": category, "seDate": f"{since}~{date.today()}", "isHLtitle": "false"})
    chosen = pick(data.get("announcements") or [], pattern)
    if chosen is None:
        raise FetchError(f"没有找到最新{kind}全文")
    url = FILES + chosen["adjunctUrl"]
    folder.mkdir(parents=True, exist_ok=True)
    pdf = folder / f"{kind}.pdf"
    pdf.write_bytes(http.request("GET", url, timeout=120).content)
    text, pages = pdf_text(pdf)
    if len(text) < pages * 100:
        raise FetchError(f"{kind}可能是扫描件，读不出文字")
    pdf.with_suffix(".txt").write_text(text, "utf-8")
    published = datetime.fromtimestamp(chosen["announcementTime"] / 1000, timezone(timedelta(hours=8))).date().isoformat()
    return {"kind": kind, "title": chosen["announcementTitle"], "published": published, "url": url, "pages": pages,
            "characters": len(text), "pdf": pdf.name, "text": pdf.with_suffix(".txt").name}


def pdf_text(path: Path) -> tuple[str, int]:
    with fitz.open(path) as document:
        parts = [f"【第 {i} 页】\n{page.get_text().strip()}" for i, page in enumerate(document, 1)]
        return "\n\n".join(parts), len(parts)
