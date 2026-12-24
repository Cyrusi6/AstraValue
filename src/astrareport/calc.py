"""读一份研报的假设文件，算出正文要用的每个数，并记下每个数的出处。

假设文件（假设.toml）里有四种数：
  [filing.名]  从年报、中报、季报或公司公告摘的：写明页码和原文，代码到那一页核对，对不上就停下。
               file 写 "年报"，或者 公告/目录.json 里的 file，例如 "公告/2026-10-13 某某公告"
  [web.名]     公开报道里的：写明来源、日期、网址
  [assume.名]  模型自己的假设：写明理由
  [calc] 名    用算式算出来的：可以用上面的数、资料包、formulas.py 和 valuation.py 的全部公式
估值方法就是算式怎么写，这里不做任何限定。
"""
from __future__ import annotations

import inspect
import json
import re
import statistics
import tomllib
from dataclasses import dataclass
from pathlib import Path

from . import formulas, notices, subjects, valuation
from .formulas import total

UNITS = {"亿": (1e8, 1, "亿元"), "%": (0.01, 1, "%"), "倍": (1, 1, "倍"), "元": (1, 0, "元")}  # 除数, 小数位, 后缀


class ReportError(ValueError):
    """假设文件或正文写错了，要改稿子才能继续。"""


@dataclass(frozen=True)
class Number:
    name: str
    label: str
    value: float
    show: str
    kind: str     # filing / web / assume / calc
    source: str   # 出处、理由或算式
    url: str = ""

    def text(self, show: str = "") -> str:
        return display(self.value, show or self.show)


def display(value: float, show: str) -> str:
    """show 写法：可选的 +（带正号）、可选的小数位、单位。例如 +1%、0亿、元、吨。"""
    plus, digits, unit = re.fullmatch(r"(\+?)(\d?)(.*)", show).groups()
    divisor, default, suffix = UNITS.get(unit, (1, 0, unit))
    text = f"{value / divisor:{plus},.{digits or default}f}"
    return re.sub(r"^[+-](?=[0.,]+$)", "", text) + suffix  # 不出现 -0.0


def load(path: Path, data_dir: Path) -> tuple[dict, dict[str, Number], dict]:
    """返回（假设文件原文，{名: Number}，资料包）。"""
    spec = tomllib.loads(path.read_text("utf-8"))
    pack = json.loads((data_dir / "pack.json").read_text("utf-8"))
    more, index = data_dir / subjects.FILE, data_dir / notices.INDEX  # 以前取的资料包没有这两样
    pack["more"] = json.loads(more.read_text("utf-8")) if more.exists() else {}
    links = {f["kind"]: f["url"] for f in pack["filings"]} | {n["file"]: n["url"] for n in (json.loads(index.read_text("utf-8")) if index.exists() else [])}
    facts: dict[str, Number] = {}
    for name, item in spec.get("filing", {}).items():
        source = f"{item['file'].removeprefix(notices.FOLDER + '/')}第 {item['page']} 页"
        _add(facts, name, item | {"url": links.get(item["file"], "")}, _excerpt(name, item, data_dir), "filing", source)
    for name, item in spec.get("web", {}).items():
        _add(facts, name, item, item["value"], "web", f"{item['source']}，{item['date']}")
    return spec, solve(spec, facts, pack), pack


def solve(spec: dict, known: dict[str, Number], pack: dict, shift: dict[str, float] | None = None) -> dict[str, Number]:
    """在摘录和报道的数上，把假设和算式算一遍。shift 是 {假设名: 加多少}，用来看改了假设结论怎么变，不用重读年报。"""
    numbers, helpers = {n: x for n, x in known.items() if x.kind in ("filing", "web")}, tools(pack)
    for name, item in spec.get("assume", {}).items():
        _add(numbers, name, item, item["value"] + (shift or {}).get(name, 0), "assume", item["why"])
    for name, item in spec.get("calc", {}).items():
        value = evaluate(item["expr"], helpers | {n: x.value for n, x in numbers.items()}, name)
        _add(numbers, name, item, value, "calc", item["expr"])
    return numbers


def _add(numbers: dict[str, Number], name: str, item: dict, value: float, kind: str, source: str) -> None:
    if name in numbers:
        raise ReportError(f"{name} 重名")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ReportError(f"{name} 没有算出数字，得到的是 {value!r}")
    numbers[name] = Number(name, item["label"], value, item["show"], kind, source, item.get("url", ""))


def _excerpt(name: str, item: dict, data_dir: Path) -> float:
    """find 是从行名抄到所需数字为止的原文，取最后一个数；times 用来换成元（万元填 10000）。"""
    path = data_dir / f"{item['file']}.txt"
    if not path.exists():
        raise ReportError(f"{name}：资料里没有 {item['file']}")
    text = path.read_text("utf-8")
    page = re.search(rf"【第 {item['page']} 页】\n(.*?)(?=【第 \d+ 页】|\Z)", text, re.S)
    clean = lambda s: " ".join(s.split())
    if page is None or clean(item["find"]) not in clean(page[1]):
        raise ReportError(f"{name}：{item['file']}第 {item['page']} 页没有这段原文：{item['find']}")
    return float(re.findall(r"-?[\d,]*\.?\d+", item["find"])[-1].replace(",", "")) * item.get("times", 1)


def evaluate(expr: str, names: dict, where: str):
    """算式由模型写，只让它用给定的数和公式：去掉内置函数，也不许用双下划线绕出去。"""
    if "__" in expr:
        raise ReportError(f"{where} 的算式里不能有双下划线")
    try:
        return eval(expr, {"__builtins__": {}} | names)  # noqa: S307
    except Exception as exc:
        raise ReportError(f"{where} 算不出来：{type(exc).__name__} {exc}") from exc


def tools(pack: dict) -> dict:
    """算式里能用的函数。"""
    public = {n: f for m in (formulas, valuation) for n, f in inspect.getmembers(m, inspect.isfunction) if n[0] != "_"}
    basic = {f.__name__: f for f in (sum, min, max, abs, len, range, sorted, zip, round, list)} | {"median": statistics.median}

    # 三个函数都先找资料包里的常用科目（小写名），没有再找 更多科目.json（大写名）
    more, end = pack.get("more", {}), lambda year, q: f"{year}-{('03-31', '06-30', '09-30', '12-31')[q - 1]}"

    def annual(year: int, field: str) -> float:
        row = pack["annual"].get(end(year, 4), {})
        return row[field] if field in row else subjects.published(more, end(year, 4), field)[0]

    def quarter(year: int, q: int, field: str) -> float:
        row = pack["quarterly"].get(end(year, q), {})
        if field in row:
            return row[field]
        value, flow = subjects.published(more, end(year, q), field)
        return value - subjects.published(more, end(year, q - 1), field)[0] if flow and q > 1 else value

    def ytd(year: int, q: int, field: str) -> float:
        if field in pack["quarterly"].get(end(year, q), {}):
            return total(*(quarter(year, i, field) for i in range(1, q + 1)))
        return subjects.published(more, end(year, q), field)[0]

    def segment(day: str, item: str) -> float:
        return next(r["收入（元）"] for r in pack["datasets"]["segments"]["rows"] if (r["报告期"], r["项目"]) == (day, item))

    return public | basic | {"pack": pack, "annual": annual, "quarter": quarter, "ytd": ytd, "segment": segment}
