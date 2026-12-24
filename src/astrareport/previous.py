"""重写研报时和上一稿对账：上次估的实际怎样，这次改了哪几条假设，合理价值的变化各来自哪里。

动笔前把上一稿的结论和假设记进 上一稿.json：从网页发起时由程序做，手动写时运行 python -m astrareport.previous output/<代码-公司>
这一稿的 假设.toml 要逐条交代上一稿的假设：
  还用的，沿用原名；数改了的，加一句 changed：为什么改
  不用了的，写进 [actual.原名]：said 一句话说清，结果已经出来的再写 is：这一稿里哪个数是实际结果
"""
from __future__ import annotations

import json
import math
import re
import sys
import tomllib
from html import escape
from pathlib import Path

from .calc import Number, ReportError, solve
from .levers import result
from .steady import worth
from .view import table

FILE = "上一稿.json"
SHOWN = ("value_low", "value_high", "return", "long_return", "hurdle", "buy", "sell")


def keep(folder: Path) -> None:
    """记下现在这份成品的结论和假设。没写完的稿子没有摘要，不记，原来记过的留着。"""
    source, computed, summary = (folder / name for name in ("假设.toml", "数字.json", "摘要.json"))
    if not all(path.exists() for path in (source, computed, summary)):
        return
    c, brief = tomllib.loads(source.read_text("utf-8"))["conclusion"], json.loads(summary.read_text("utf-8"))
    numbers = {x["name"]: x for x in json.loads(computed.read_text("utf-8"))}
    (folder / FILE).write_text(json.dumps({
        "date": brief["date"], "price": brief["price"], "rating": c["rating"], "headline": brief["headline"],
        "shown": {key: numbers[c[key]]["display"] for key in SHOWN}, "worth": [numbers[c[key]]["value"] for key in ("value_low", "value_high")],
        "assume": {x["name"]: {"label": x["label"], "value": x["value"], "display": x["display"], "why": x["source"]} for x in numbers.values() if x["kind"] == "assume"},
    }, ensure_ascii=False, indent=1), "utf-8")


def read(folder: Path) -> dict | None:
    path = folder / FILE
    return json.loads(path.read_text("utf-8")) if path.exists() else None


def altered(last: dict, numbers: dict[str, Number]) -> list[str]:
    """两稿都有、数不一样的假设。"""
    return [name for name, old in last["assume"].items()
            if name in numbers and numbers[name].kind == "assume" and not math.isclose(old["value"], numbers[name].value, rel_tol=1e-9)]


def problems(last: dict, spec: dict, numbers: dict[str, Number]) -> list[str]:
    """上一稿的每条假设都要有着落。只查有没有交代，不管交代得对不对。"""
    now, told, found = spec.get("assume", {}), spec.get("actual", {}), []
    name_of = lambda name: f"{last['assume'][name]['label']}（{name}）"
    if lost := [name_of(name) for name in last["assume"] if name not in now and name not in told]:
        found.append("上一稿的这些假设没有交代，还用的沿用原名，不用了的写进 [actual.原名]：" + "、".join(lost))
    years = lambda label: re.findall(r"(?:19|20)\d\d", label)
    if mixed := [name_of(name) for name, old in last["assume"].items() if name in now and years(old["label"]) != years(now[name]["label"])]:
        found.append("这些假设和上一稿同名，说的却不是同一年，要另起名字：" + "、".join(mixed))
    if silent := [name_of(name) for name in altered(last, numbers) if not now[name].get("changed")]:
        found.append("这些假设的数和上一稿不一样，要加 changed 写清为什么改：" + "、".join(silent))
    for name, item in told.items():
        if name not in last["assume"]:
            found.append(f"[actual.{name}] 不是上一稿的假设")
        elif not item.get("said"):
            found.append(f"[actual.{name}] 缺 said")
        if "is" in item and item["is"] not in numbers:
            found.append(f"[actual.{name}] 的 is 要填这一稿里定义过的数字名，现在是 {item['is']}")
    return found


def section(last: dict, spec: dict, numbers: dict[str, Number], pack: dict) -> str:
    """排在结论后面的第一块。结论还没写全时不排。"""
    c, quote = spec["conclusion"], pack["quote"]
    if any(c.get(key) not in numbers for key in SHOWN):
        return ""
    old, now = last["shown"], {key: numbers[c[key]].text() for key in SHOWN}
    span = lambda x: f"{x['value_low'].removesuffix('元')}—{x['value_high']}"
    rows = [("评级", last["rating"], c["rating"]), ("股价", f"{last['price']:,.2f}元", f"{quote['price']:,.2f}元"),
            ("大概值多少", span(old), span(now)), ("未来一年大概赚多少", old["return"], now["return"]),
            ("长期拿着每年大概赚多少", old["long_return"], now["long_return"]), ("至少该赚多少才值得买", old["hurdle"], now["hurdle"]),
            ("买入价和卖出价", f"{old['buy']}，{old['sell']}", f"{now['buy']}，{now['sell']}")]
    mark = lambda a, b: escape(b) if a == b else f"<b>{escape(b)}</b>"
    parts = ['<section class="steady"><h2>和上一稿比，变了什么</h2>',
             table(["", f"上一稿（{last['date']}）", f"这一稿（{quote['date']}）"], [[a, escape(b), mark(b, d)] for a, b, d in rows], 3),
             f"<p>{split(last, spec, numbers, pack)}</p>"]
    if checked := [[escape(last["assume"][name]["label"]), last["assume"][name]["display"], numbers[item["is"]].text() if item.get("is") in numbers else "—", escape(item.get("said", ""))]
                   for name, item in spec.get("actual", {}).items() if name in last["assume"]]:
        parts += ["<h3>上次估的，后来怎样</h3>", '<div class="before">' + table(["上次的假设", "上次估", "实际", "说明"], checked, 4) + "</div>"]
    if changed := altered(last, numbers):
        rows = [[f"<b>{escape(numbers[name].label)}</b><br><span class=\"muted\">{escape(spec['assume'][name].get('changed', ''))}</span>",
                 last["assume"][name]["display"], numbers[name].text(), back(last, spec, numbers, pack, [name])] for name in changed]
        parts += ["<h3>这次改了的假设</h3>", '<div class="before">' + table(["假设和改的原因", "上次", "这次", "只把这条换回上次的数，结果会是"], rows, 4) + "</div>"]
    return "".join(parts) + "</section>"


def undo(last: dict, spec: dict, numbers: dict[str, Number], pack: dict, names: list[str]) -> dict[str, Number] | None:
    """这几条假设换回上一稿的数，其余不动，全部重算。算不出返回 None。"""
    try:
        return solve(spec, numbers, pack, {name: last["assume"][name]["value"] - numbers[name].value for name in names})
    except ReportError:
        return None


def back(last: dict, spec: dict, numbers: dict[str, Number], pack: dict, names: list[str]) -> str:
    c, then = spec["conclusion"], undo(last, spec, numbers, pack, names)
    if then is None:
        return "算不出"
    same = result(c, numbers)
    return "<br>".join(f'<span class="muted">{x}</span>' if x in same else x for x in result(c, then))


def split(last: dict, spec: dict, numbers: dict[str, Number], pack: dict) -> str:
    """合理价值的变化拆成两份：改假设带来的，和其余的。都按区间的中间数算。"""
    c = spec["conclusion"]
    middle = lambda n: (n[c["value_low"]].value + n[c["value_high"]].value) / 2
    before, now = sum(last["worth"]) / 2, middle(numbers)
    yuan = lambda x: f"{abs(x):,.2f}".rstrip("0").rstrip(".") + "元"
    move = lambda x: "基本没变" if abs(x) < before * 0.001 else ("多了" if x > 0 else "少了") + yuan(x)
    text, names = f"合理价值的中间数从 {yuan(before)}到 {yuan(now)}，{move(now - before)}。", altered(last, numbers)
    if not names:
        return text + "沿用的假设一条没改，变化来自新资料、除息、日子往后推，以及新加或去掉的假设和算法。"
    then = undo(last, spec, numbers, pack, names)
    if then is None:
        return text + "改过的假设一起换回上次的数，这一稿的算法就算不出来，没法拆开看。"
    return text + (f"改过的假设全换回上次的数，会是 {yuan(middle(then))}（{worth(c, then)}）。也就是说，改假设让它{move(now - middle(then))}；"
                   f"其余的让它{move(middle(then) - before)}，来自新资料、除息、日子往后推，以及新加或去掉的假设和算法。")


if __name__ == "__main__":
    keep(Path(sys.argv[1]))
