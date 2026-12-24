"""结论主要靠哪几条假设：谁排前面、每档变多少、变到多少结论会变，算得对不对。"""
import json

from astrareport.calc import Number
from astrareport.check import length
from astrareport.levers import rank, scale, section
from test_report import TOML, run  # noqa: F401  虚构公司：每股收益 5 元，20 倍市盈率，值 100—120 元，现价 80 元

MORE = TOML.replace("[calc]", """[assume.idle]
label = "用不上的"
value = 0.3
show = "%"
why = "只给附录用"
[assume.share]
label = "算给股东的比例"
value = 1
show = "0%"
why = "全算"
[assume.years]
label = "建设几年"
value = 7
show = "年"
why = "工期"
[calc]""").replace('expr = "multiple(eps, pe)"', 'expr = "multiple(eps, pe) * share + 0.01 * len(range(years))"')


def top(run, toml):  # noqa: F811
    from astrareport.calc import load
    page = run(toml)[0]
    spec, numbers, pack = load(page.parent / "假设.toml", page.parents[2] / "data" / page.parent.name)
    return rank(spec, numbers, pack), spec, numbers, page


def test_biggest_first_and_where_the_answer_turns(run):  # noqa: F811
    levers, _, _, page = top(run, TOML)
    assert [x.name for x in levers] == ["pe"]  # need 已经单独排过一张表
    pe = levers[0]
    assert (pe.now, pe.down[:2], pe.up[:2]) == ("20.0倍", ("18.0倍", "90—108元"), ("22.0倍", "110—132元"))
    assert pe.down[2:] == ("一年 +12.5%", "长期 6.2%")
    assert pe.turn == "降到 16.0倍，现价就算合理"  # 5 × 16 = 80，正好等于现价；15.9 倍也算合理，16.1 倍还算便宜
    html = page.read_text("utf-8")
    assert "结论主要靠哪几条假设" in html and "<b>18.0倍</b><br>90—108元<br>一年 +12.5%<br><span class=\"muted\">长期 6.2%</span>" in html


def test_only_what_matters_is_listed(run):  # noqa: F811
    levers, spec, numbers, page = top(run, MORE)
    assert [x.name for x in levers] == ["pe", "share"]  # 工期影响不到 1%，用不上的毫无影响
    assert levers[1].up == () and levers[1].down[0] == "90%"  # 比例不会超过 100%
    block, html = section(levers, spec, numbers), page.read_text("utf-8")
    assert "其余 2 条影响更小" in block and block in html and length(html) == length(html.replace(block, ""))  # 不占正文字数
    saved = {x["name"]: x.get("影响") for x in json.loads((page.parent / "数字.json").read_text("utf-8"))}
    assert saved["pe"]["变到多少结论会变"] == levers[0].turn and saved["years"] is None and saved["eps"] is None


def test_one_that_moves_only_the_return(run):  # noqa: F811
    toml = TOML.replace("[calc]", '[assume.later]\nlabel = "一年后的市盈率"\nvalue = 18\nshow = "倍"\nwhy = "理由"\n[calc]')
    levers = top(run, toml.replace("expected_return(pack['quote']['price'], value)", "expected_return(pack['quote']['price'], eps * later)"))[0]
    assert {x.name: x.turn for x in levers}["later"] == "不影响现价贵不贵，只影响以后赚多少"


def test_far_from_turning_says_how_far_it_looked(run):  # noqa: F811
    levers = top(run, TOML.replace("value = 20", "value = 60"))[0]
    assert levers[0].turn == "从 30.0倍 到 90.0倍 都还是便宜"


def test_step_is_a_tenth_but_never_too_small():
    step = lambda value, show: scale(Number("x", "", value, show, "assume", ""))[1]
    assert step(0.7, "0%") == 7 and step(0.025, "1%") == 5  # 2.5% 变半个点
    assert step(0, "0%") == 1 and step(0.0, "0亿") == 1  # 原来是 0 的也要试
    assert step(7, "年") == 1 and scale(Number("x", "", 7, "年", "assume", ""))[0] == 1  # 整数年只按整数变


def test_nothing_matters_or_not_finished(run):  # noqa: F811
    levers, spec, numbers, _ = top(run, TOML.replace("multiple(eps, pe)", "100 + pe * 0"))
    assert levers == [] and "都不到 1%" in section(levers, spec, numbers)
    page, problems, _ = run(TOML.replace('long_return = "long"', 'long_return = "none"'))
    assert problems and "结论主要靠" not in page.read_text("utf-8")
