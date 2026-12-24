"""近一年的公司公告：从巨潮资讯下载，转成带页码的文字，放在 公告/ 里。配了 MinerU 密钥的，另存一份同名的 .md，表格更好读。

目录.json 一行一条，列出全部公告；例行文件和太大的只列标题和网址，不下载。
"""
from __future__ import annotations

import json
import re
import shutil
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from . import mineru
from .company import Company
from .filings import FILES, announcements, day, pdf_text
from .http import FetchError, Http

FOLDER, INDEX = "公告", "公告/目录.json"
ROUTINE = ("法律意见|核查意见|会计师|审计|鉴证|证券股份有限公司|证券有限责任公司|国际金融股份有限公司|持续督导|受托管理|信用评级|募集说明书|面向专业投资者|"
           "英文|H股公告|会议资料|股东会的?通知|名单|章程|制度|细则|资金占用|回购.{0,12}进展")
SKIP = re.compile(ROUTINE + "|年度报告|季度报告")  # 财报另有 filings.py 取全文
QUIET = re.compile(ROUTINE + "|摘要")  # 提醒用户时不列的
LARGEST = 3000  # KB。再大的多半是整本报告或扫描件


def fetch_new(http: Http, company: Company, since: str) -> list[dict]:
    """since 那天之后新出的公告，新的在前，例行的不列。key 以“公告”开头，后面是巨潮的编号。"""
    days = (date.today() - date.fromisoformat(since)).days
    found = announcements(http, company, "新公告-" + company.code, days) if days > 0 else []
    return [{"key": "公告" + Path(a["adjunctUrl"]).stem, "date": day(a), "title": re.sub(r"<[^>]+>", "", a["announcementTitle"]).strip(), "url": FILES + a["adjunctUrl"]}
            for a in sorted(found, key=lambda a: a["announcementTime"], reverse=True) if day(a) > since and not QUIET.search(a["announcementTitle"])]


def fetch_notices(http: Http, company: Company, folder: Path) -> dict:
    """返回放进资料包的说明。个别下载不成的不算失败，目录里会写明。"""
    found = announcements(http, company, "近一年公告", days=365) + announcements(http, company, "近一年调研记录", days=365, tab="relation")
    if not found:
        raise FetchError("巨潮没有返回公告")
    (folder / FOLDER).mkdir(parents=True, exist_ok=True)
    entries, used = [], set()
    for a in sorted(found, key=lambda a: a["announcementTime"], reverse=True):
        title = re.sub(r"<[^>]+>", "", a["announcementTitle"]).strip()
        name = base = f"{day(a)} {re.sub(r'[^\w（）()、，—-]+', ' ', title)[:60].strip()}"
        while name in used:  # 同一天有同名的
            name = f"{base} {sum(x.startswith(base) for x in used) + 1}"
        used.add(name)
        worth = not SKIP.search(title) and a["adjunctSize"] <= LARGEST and a["adjunctUrl"].upper().endswith(".PDF")
        entries.append({"date": day(a), "title": title, "file": f"{FOLDER}/{name}" if worth else "", "url": FILES + a["adjunctUrl"]})

    def save(entry: dict) -> None:
        try:
            text, pages = pdf_text(http.request("GET", entry["url"], tries=2, timeout=60).content)
            if len(text) < pages * 60:
                raise ValueError("扫描件")
            (folder / f"{entry['file']}.txt").write_text(text, "utf-8")
        except (FetchError, ValueError, RuntimeError):
            entry["scan"] = True

    wanted = [e for e in entries if e["file"]]
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(save, wanted))
    problem = ""
    try:
        mineru.convert(http, [e["url"] for e in wanted])
    except (FetchError, KeyError, ValueError, OSError, zipfile.BadZipFile) as exc:  # 转不成不影响用文字
        problem = str(exc)
    for e in wanted:
        if mineru.saved(e["url"]).exists():
            e["markdown"] = e["file"] + ".md"
            shutil.copyfile(mineru.saved(e["url"]), folder / e["markdown"])
        if e.pop("scan", False):
            e["file"], e["note"] = "", "没有取出文字：没下载成，或者是扫描件"
    (folder / INDEX).write_text("[\n" + ",\n".join(json.dumps(e, ensure_ascii=False) for e in entries) + "\n]", "utf-8")
    return {"index": INDEX, "count": len(entries), "saved": sum(bool(e["file"]) for e in entries), "failed": sum("note" in e for e in entries),
            "markdown": sum("markdown" in e for e in entries), "markdown_problem": problem}
