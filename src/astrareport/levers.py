"""结论主要靠哪几条假设：每条单独往下、往上变一档，全部重算，排出影响最大的几条。

一档是原数的一成，百分数至少变半个点。只看得出哪条要紧，看不出它定得对不对，也查不出算式写错。
“至少该赚多少”另有一张表（steady.py），这里不重复。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from html import escape

from .calc import UNITS, Number, ReportError, solve
from .steady import KEYS, worth
from .view import table

LEAST = {"%": 0.005, "个百分点": 0.5}  # 一档至少变多少
FARTHEST = 5  # 找“变到多少，结论会变”时，每个方向最多试几档
MOST, FLOOR = 5, 0.01  # 最多列几条；影响不到 1% 的不列


@dataclass(frozen=True)
class Lever:
    name: str
    label: str
    why: str
    now: str
    down: tuple[str, ...]  # 变到多少、每股价值、一年回报、长期回报；没法往这边变的是空的
    up: tuple[str, ...]
    turn: str              # 变到多少，现价贵不贵的结论会变


def rank(spec: dict, numbers: dict[str, Number], pack: dict) -> list[Lever]:
    """影响最大的几条，大的在前。影响取三个数里变得最多的：合理价值的中点变几成、一年回报变几个点、长期回报变了要求的几成。"""
    c, price = spec["conclusion"], pack["quote"]["price"]
    if any(c.get(key) not in numbers for key in KEYS):
        return []
    need, found = numbers[c["hurdle"]].value, []
    three = lambda n: ((n[c["value_low"]].value + n[c["value_high"]].value) / 2, n[c["return"]].value, n[c["long_return"]].value)
    worth_now, year_now, long_now = three(numbers)

    def impact(n: dict[str, Number]) -> float:
        middle, year, long = three(n)
        return max(abs(middle / worth_now - 1), abs(year - year_now), abs(long - long_now) / need)

    for name in spec.get("assume", {}):
        if name in c["hurdle_moves"]:
            continue
        smallest, step = scale(numbers[name])
        cases = {way: moved(spec, numbers, pack, name, way * step * smallest) for way in (-1, 1)}
        if (weight := max((impact(n) for n in cases.values() if n), default=0)) >= FLOOR:
            found.append((weight, name, cases))
    found.sort(key=lambda x: -x[0])
    show = lambda name, n: (n[name].text(), *result(c, n)) if n else ()
    return [Lever(name, numbers[name].label, numbers[name].source, numbers[name].text(), show(name, cases[-1]), show(name, cases[1]),
                  turn(spec, numbers, pack, name, price)) for _, name, cases in found[:MOST]]


def result(c: dict, n: dict[str, Number]) -> tuple[str, str, str]:
    return worth(c, n), f"一年 {n[c['return']].text()}", f"长期 {n[c['long_return']].text()}"


def scale(x: Number) -> tuple[float, int]:
    """这个数显示出来的最小一位是多少，一档等于几个最小位。只试显示得出来的数，照表里的数改假设就能算出同样的结果。"""
    digits, unit = re.fullmatch(r"\+?(\d?)(.*)", x.show).groups()
    divisor, default, _ = UNITS.get(unit, (1, 0, unit))
    smallest = divisor * 10 ** -int(digits or default)
    return smallest, max(1, round(max(abs(x.value) * 0.1, LEAST.get(unit, 0)) / smallest))


def moved(spec: dict, numbers: dict[str, Number], pack: dict, name: str, by: float) -> dict[str, Number] | None:
    """这条假设加上 by 后全部重算。算不出，或者百分数超过了 100%，返回 None。"""
    x = numbers[name]
    if x.show.endswith("%") and x.value <= 1 < x.value + by - 1e-9:
        return None
    try:
        return solve(spec, numbers, pack, {name: by})
    except ReportError:
        return None


def turn(spec: dict, numbers: dict[str, Number], pack: dict, name: str, price: float) -> str:
    """往两边各试几档，找出现价贵不贵的结论最早从哪个数开始变。"""
    c = spec["conclusion"]
    side = lambda n: "贵" if price > n[c["value_high"]].value else "便宜" if price < n[c["value_low"]].value else "合理"
    ends = lambda n: [n[c[key]].value for key in ("value_low", "value_high")]
    smallest, step = scale(numbers[name])
    now, found, reached, still = side(numbers), [], {-1: numbers, 1: numbers}, True
    for way, word in ((-1, "降到"), (1, "升到")):
        at = lambda count: moved(spec, numbers, pack, name, way * count * smallest)
        for last in range(step, step * FARTHEST + 1, step):
            if not (n := at(last)):
                break
            reached[way], still = n, still and ends(n) == ends(numbers)
            if side(n) != now:
                before = last - step
                while last - before > 1:  # 两头夹，夹到显示的最小一位
                    middle = (before + last) // 2
                    before, last = (before, middle) if (n := at(middle)) and side(n) != now else (middle, last)
                n = at(last)
                found.append(f"{word} {n[name].text()}，现价就算{side(n)}")
                break
    if found:
        return "；".join(found)
    return "不影响现价贵不贵，只影响以后赚多少" if still else f"从 {reached[-1][name].text()} 到 {reached[1][name].text()} 都还是{now}"


def section(levers: list[Lever], spec: dict, numbers: dict[str, Number]) -> str:
    """排在“这个判断有多牢”后面的一块。结论还没写全时不排。"""
    c = spec["conclusion"]
    if any(c.get(key) not in numbers for key in KEYS):
        return ""
    rest = len(set(spec.get("assume", {})) - set(c["hurdle_moves"])) - len(levers)
    title = '<section class="steady"><h2>结论主要靠哪几条假设</h2>'
    if not levers:
        return title + "<p>除了“至少该赚多少”，其余假设单独变一成，对结论的影响都不到 1%。</p></section>"
    same = result(c, numbers)  # 没变的标成灰色，变了什么一眼能看出来
    cell = lambda lines: "<br>".join((f"<b>{lines[0]}</b>", *(f'<span class="muted">{x}</span>' if x in same else x for x in lines[1:]))) if lines else "—"
    rows = [[f'<b>{escape(x.label)}</b><br><span class="muted">{escape(x.why)}</span>', f"<b>{x.now}</b>", cell(x.down), cell(x.up), escape(x.turn)] for x in levers]
    return (title + f"<p>除了“至少该赚多少”，程序把每条假设单独往下、往上变一档（原数的一成，百分数至少半个点），全部重算。影响最大的是下面 {len(levers)} 条，最该怀疑的也是它们。"
            f"本报告现在是：每股 {worth(c, numbers)}，未来一年 {numbers[c['return']].text()}，长期每年 {numbers[c['long_return']].text()}。</p>"
            + '<div class="levers">' + table(["假设和理由", "本报告用", "往下变一档", "往上变一档", "变到多少，结论会变"], rows, 5) + "</div>"
            + (f"<p>其余 {rest} 条影响更小，取值和理由在附录。" if rest else "<p>")
            + "表里一次只变一条，几条一起变，影响会叠加。</p></section>")
