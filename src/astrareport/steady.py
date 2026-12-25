"""这个判断有多牢：换一个“至少该赚多少”结论会不会变，和另一份独立判断差在哪。

这几张表都由程序算，排在结论后面。中间一张拿大盘当参照，见 benchmark.py。另一份独立判断是审稿的模型在动笔前做的，只交假设和算式，格式和 假设.toml 一样。
"""
from __future__ import annotations

import re
from html import escape
from pathlib import Path

from . import benchmark
from .calc import Number, ReportError, load, solve
from .check import INTERNAL, RATINGS
from .layout import fill, price_gap
from .view import table

SECOND = "独立判断.toml"
KEYS = ("hurdle", "value_low", "value_high", "return", "long_return")
SHIFTS = (-0.01, -0.005, 0, 0.005, 0.01)


def take(reply: str) -> str:
    """从回答里取出最后一段 toml。"""
    blocks = re.findall(r"^```(?:toml)?[ \t]*\n(.*?)^```", reply, re.S | re.M)
    if not blocks:
        raise ReportError("最后一条消息里没有 ```toml 代码块")
    return blocks[-1]


def read_second(path: Path, data_dir: Path) -> tuple[dict, dict[str, Number]]:
    """算出独立判断里的每个数，缺东西就停下。返回（结论，{名: Number}）。"""
    spec, numbers, _ = load(path, data_dir)
    c = spec.get("conclusion", {})
    bad = [key for key in KEYS if c.get(key) not in numbers]
    if bad:
        raise ReportError("[conclusion] 里这几项要填定义过的数字名：" + "、".join(bad))
    if c.get("rating") not in RATINGS:
        raise ReportError(f"rating 要在{'、'.join(RATINGS)}里选一个")
    if numbers[c["value_low"]].value >= numbers[c["value_high"]].value:
        raise ReportError("合理价值区间的下限不小于上限")
    why = fill(c.get("why", ""), numbers)
    if not why or len(why) > 200:
        raise ReportError(f"why 要写，不超过 200 字，现在 {len(why)} 字")
    if inside := INTERNAL.findall(why):
        raise ReportError("why 会给用户看，不能出现：" + "、".join(sorted(set(inside))))
    return c | {"why": why}, numbers


def compare(c: dict, numbers: dict[str, Number], second: tuple[dict, dict[str, Number]], price: float) -> list[list[str]]:
    """两边逐项并排：[项目, 这份研报, 独立判断]。"""
    sides = [(c, numbers), second]
    text = lambda key: [n[x[key]].text() for x, n in sides]
    return [["评级", *(x["rating"] for x, _ in sides)],
            ["至少该赚多少才值得买", *text("hurdle")],
            ["今天大概值多少", *(worth(x, n) for x, n in sides)],
            ["现价贵或便宜多少", *(gap(x, n, price) for x, n in sides)],
            ["未来一年大概赚多少", *text("return")],
            ["长期拿着每年大概赚多少", *text("long_return")]]


def shifted(spec: dict, numbers: dict[str, Number], pack: dict) -> list[tuple[float, dict[str, Number] | None]]:
    """“至少该赚多少”上下各挪半个点和一个点，全部重算。返回 [(这一档的要求, 算好的数)]，算不出的是 None。"""
    c = spec["conclusion"]
    moves = c.get("hurdle_moves")
    if not moves or not all(isinstance(x, str) and x in numbers and numbers[x].kind == "assume" for x in moves):
        raise ReportError("结论缺少 hurdle_moves：列出“至少该赚多少”变动时要一起变的假设，填 [assume] 里的名字")
    base, found = numbers[c["hurdle"]].value, []
    for by in SHIFTS:
        try:
            now = solve(spec, numbers, pack, dict.fromkeys(moves, by))
        except ReportError:  # 例如要求的回报低过了长期增速，价值没有上限
            now = None
        if now and abs(now[c["hurdle"]].value - base - by) > 1e-9:
            raise ReportError("hurdle_moves 没写对：里面的假设都加同一个数，hurdle 也应该正好加这么多")
        found.append((base + by, now))
    return found


def clash(spec: dict, numbers: dict[str, Number], pack: dict) -> str:
    """合理价值和长期回报是不是同一套算法。要求正好等于长期回报时，现价应当落在合理价值区间里；不在就返回要改的话。

    只核对估值跟着要求走的研报。例如只用市盈率估值的，两个数本来就是两种算法，不能这样比。
    """
    c, price = spec["conclusion"], pack["quote"]["price"]
    if any(c.get(key) not in numbers for key in KEYS):
        return ""
    long, ends = numbers[c["long_return"]], (c["value_low"], c["value_high"])
    move = lambda by: solve(spec, numbers, pack, dict.fromkeys(c["hurdle_moves"], by))
    try:
        probe, now = move(0.005), move(long.value - numbers[c["hurdle"]].value)
    except ReportError:  # 长期回报低过了假设的长期增速，价值没有上限，比不了
        return ""
    if any(probe[end].value == numbers[end].value for end in ends):  # 要求变了，估值不动
        return ""
    if now[ends[0]].value * 0.99 <= price <= now[ends[1]].value * 1.01:  # 留一点余地给取整
        return ""
    return (f"合理价值和长期回报对不上：“至少该赚多少”换成长期回报 {long.text()}，现价 {price:g} 元就该落在合理价值区间里，算出来却是 {worth(c, now)}。"
            "多半是两边用了不同的假设或口径，改成同一套")


def section(spec: dict, numbers: dict[str, Number], pack: dict, second: tuple | None) -> str:
    """排在结论后面的一块。结论还没写全时先不排，由检查去提醒。"""
    c, price = spec["conclusion"], pack["quote"]["price"]
    if any(c.get(key) not in numbers for key in KEYS):
        return ""
    cases = shifted(spec, numbers, pack)
    short = lambda x: f"{x * 100:.2f}".rstrip("0").rstrip(".") + "%"
    row = lambda name, show: [name] + ["算不出" if n is None else show(n) for _, n in cases]
    enough = lambda n: "够" if n[c["long_return"]].value >= n[c["hurdle"]].value else "不够"
    parts = ['<section class="steady"><h2>这个判断有多牢</h2>',
             "<p>“至少该赚多少才值得买”是判断出来的，没有标准答案。它变一点，结论会变成这样：</p>",
             table(["至少该赚多少", *(short(need) + ("（本报告）" if not by else "") for by, (need, _) in zip(SHIFTS, cases))],
                   [row("今天大概值多少", lambda n: worth(c, n)), row("现价贵或便宜多少", lambda n: gap(c, n, price)),
                    row(f"长期每年大概赚 {numbers[c['long_return']].text()}，够不够", enough)], 6),
             benchmark.section(pack)]
    if second:
        ends = [[n[x[key]].value for key in ("value_low", "value_high")] for x, n in ((c, numbers), second)]
        apart = ends[0][1] < ends[1][0] or ends[1][1] < ends[0][0]
        parts += [f"<p>另有一份独立判断：没看过这份研报，按同样的资料单独做的。两边评级{'一致' if c['rating'] == second[0]['rating'] else '不同'}，"
                  f"合理价值区间{'没有重叠' if apart else '有重叠'}。</p>",
                  table(["", "这份研报", "独立判断"], [[a, escape(b), escape(d)] for a, b, d in compare(c, numbers, second, price)], 3),
                  f"<p>独立判断的理由：{escape(second[0]['why'])}</p>"]
    return "".join(parts) + "</section>"


def worth(c: dict, numbers: dict[str, Number]) -> str:
    return f"{numbers[c['value_low']].text().removesuffix('元')}—{numbers[c['value_high']].text()}"


def gap(c: dict, numbers: dict[str, Number], price: float) -> str:
    return price_gap(price, numbers[c["value_low"]].value, numbers[c["value_high"]].value)[0]
