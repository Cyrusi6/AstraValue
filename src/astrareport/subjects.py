"""报表的其余科目：接口每家返回一百多个，资料包只放最常用的五十来个，剩下的写进 更多科目.json，一行一个，方便搜。

数值是报告里公布的原数：利润表和现金流量表是年初至今累计，资产负债表是期末。科目的中文名取自东方财富的报表页面。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .http import FetchError
from .statements import TABLES

FILE = "更多科目.json"
UNNAMED = {"ACCEPT_DEPOSIT_INTERBANK": "吸收存款及同业存放", "USERIGHT_ASSET_AMORTIZE": "使用权资产摊销"}  # 页面上漏了或写错的


def names(page: str) -> dict[str, str]:
    """从报表页面的模板里读出 {接口字段: 中文名}。"""
    found = dict(UNNAMED)
    for path, _, _ in TABLES.values():
        template = re.search(rf'id="{path}_qy"[^>]*>(.*?)</script>', page, re.S)
        for row in re.findall(r"<tr.*?</tr>", template[1], re.S) if template else []:
            title, field = re.search(r"<span[^>]*>([^<{]+)</span>", row), re.search(r"value\.([A-Z0-9_]+)\)", row)
            if title and field:
                found.setdefault(field[1], re.sub(r"^(其中|加|减)[:：]", "", title[1].strip()))
    return found


def collect(raw_dir: Path, page: str, sources: dict[str, str]) -> dict[str, dict[str, dict]]:
    """从已经存下的原始返回里整理，不另外联网。返回 {报表: {字段: {"名称": 中文名, 报告期: 数值}}}，全空的不要。"""
    known, result, seen = names(page), {}, set()
    if len(known) == len(UNNAMED):
        raise FetchError("报表页面里没有读出科目名称")
    for table, (path, _, fields) in TABLES.items():
        if sources[table] != "东方财富":  # 备用来源只有常用科目
            continue
        kept, rows = {spec[1] for spec in fields.values()}, {}
        for file in raw_dir.glob(f"{table}-20*.json"):
            rows |= {r["REPORT_DATE"][:10]: r for r in json.loads(file.read_text("utf-8")).get("data") or []}
        found: dict[str, dict] = {}
        for period in sorted(rows):
            for field, value in rows[period].items():
                if isinstance(value, (int, float)) and field not in kept and not field.endswith(("_YOY", "_QOQ")):
                    key = f"{path.upper()}_{field}" if field in seen else field  # 两张表里同名的，后一张加前缀
                    found.setdefault(key, {"名称": known.get(field, field)})[period] = value
        found = {k: v for k, v in found.items() if any(x for period, x in v.items() if period != "名称")}
        seen |= set(found) | kept
        result[table] = found
    if not result:
        raise FetchError("报表用了备用来源，只有常用科目")
    return result


def write(folder: Path, data: dict[str, dict[str, dict]]) -> dict:
    """一行一个科目，搜中文名就能看到历年历季的数。返回放进资料包的一句说明。"""
    tables = [f'"{table}": {{\n' + ",\n".join(f'"{k}": {json.dumps(v, ensure_ascii=False)}' for k, v in found.items()) + "\n}" for table, found in data.items()]
    (folder / FILE).write_text("{\n" + ",\n".join(tables) + "\n}", "utf-8")
    return {"file": FILE, "count": sum(map(len, data.values()))}


def published(data: dict[str, dict[str, dict]], day: str, field: str) -> tuple[float, bool]:
    """某个报告期公布的数，以及它是不是累计数。"""
    for table, found in data.items():
        if field in found:
            if day not in found[field]:
                raise KeyError(f"{day} 没有公布{found[field]['名称']}（{field}）")
            return found[field][day], table != "资产负债表"
    raise KeyError(f"没有 {field} 这个科目")
