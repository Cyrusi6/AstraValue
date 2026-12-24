"""这个判断有多牢：要求变一点怎么重算，独立判断怎么读、怎么和研报并排，写错会不会被拦下。"""
import pytest

from astrareport import report
from astrareport.calc import ReportError, evaluate
from astrareport.steady import SECOND, read_second, take
from test_report import TOML, run, write  # noqa: F401  run 是现成的一套虚构公司

OTHER = """
[assume.need]
label = "要求"
value = 0.10
show = "%"
why = "波动大"
[calc]
eps = { label = "每股收益", expr = "annual(2025, 'parent_net_profit') / pack['quote']['total_shares']", show = "2元" }
low = { label = "下限", expr = "eps / (need + 0.01)", show = "元" }
high = { label = "上限", expr = "eps / (need - 0.01)", show = "元" }
back = { label = "回报", expr = "-0.2", show = "+%" }
long = { label = "长期", expr = "eps / pack['quote']['price']", show = "%" }
[conclusion]
rating = "偏空"
hurdle = "need"
value_low = "low"
value_high = "high"
return = "back"
long_return = "long"
why = "现价要求每年只赚 {{long}}，<太贵>"
"""
LINKED = TOML.replace('expr = "multiple(eps, pe)"', 'expr = "eps / need"')  # 价值跟着要求走


def second(tmp_path, text=OTHER):
    path = write(tmp_path) / SECOND
    path.write_text(text, "utf-8")
    return path


def test_table_shows_what_a_small_change_does(run):  # noqa: F811
    page, problems, _ = run(LINKED)
    html = page.read_text("utf-8")
    assert problems == [] and "这个判断有多牢" in html and "独立判断" not in html
    assert "<th>4%</th><th>4.5%</th><th>5%（本报告）</th><th>5.5%</th><th>6%</th>" in html
    assert "125—150元" in html and "83—100元" in html  # 5 ÷ 4%，5 ÷ 6%
    assert html.count("<td class=\"\">够</td>") == 5 and "够不够" in html  # 长期 6.2%，都够


def test_value_and_long_return_must_share_one_method(run):  # noqa: F811
    other = LINKED.replace("lambda r: eps / r, 0)", "lambda r: eps * 0.8 / r, 0)")  # 长期回报少算两成利润，合理价值没少算
    page, problems, _ = run(other)
    assert len(problems) == 1 and "换成长期回报 5.0%" in problems[0] and "现价 80 元" in problems[0] and not page.with_suffix(".pdf").exists()
    assert "换成长期回报 3.5%" in run(LINKED.replace("lambda r: eps / r, 0)", "lambda r: eps * 0.56 / r, 0)"))[1][0]
    by_multiple = TOML.replace("lambda r: eps / r, 0)", "lambda r: eps * 0.8 / r, 0)")  # 只用市盈率估值，不能这样比
    assert run(by_multiple)[1] == []


def test_moves_must_be_right(run):  # noqa: F811
    with pytest.raises(ReportError, match="hurdle_moves：列出"):
        run(TOML.replace('hurdle_moves = ["need"]\n', ""))
    with pytest.raises(ReportError, match="hurdle_moves：列出"):
        run(TOML.replace('hurdle_moves = ["need"]', 'hurdle_moves = ["eps"]'))
    with pytest.raises(ReportError, match="没写对"):
        run(TOML.replace('hurdle_moves = ["need"]', 'hurdle_moves = ["pe"]'))


def test_two_views_side_by_side(run, tmp_path):  # noqa: F811
    second(tmp_path)
    page, problems, notes = run()
    html = page.read_text("utf-8")
    assert problems == [] and "两边评级不同，合理价值区间没有重叠" in html and "只赚 6.2%，&lt;太贵&gt;" in html
    assert '<td class="">中性</td><td class="">偏空</td>' in html and "45—56元" in html
    assert report.json.loads((page.parent / "摘要.json").read_text("utf-8"))["second"] == {"rating": "偏空", "worth": "45—56元", "hurdle": "10.0%"}
    (page.parent / SECOND).unlink()
    assert run()[2][-1] == notes[-1]  # 程序排的这一块不占正文字数


def test_bad_second_view_is_explained(tmp_path):
    data = tmp_path / "data" / "1-甲"
    for old, new, why in (('rating = "偏空"', 'rating = "看跌"', "rating"), ('hurdle = "need"', 'hurdle = "0.1"', "hurdle"), ("<太贵>", "Claude 说太贵", "Claude"),
                          ('value_low = "low"', 'value_low = "high"', "下限"), ("eps / (need + 0.01)", "epss", "low 算不出来")):
        with pytest.raises(ReportError, match=why):
            read_second(second(tmp_path, OTHER.replace(old, new)), data)


def test_take_the_last_block():
    assert take("先看\n```toml\na = 1\n```\n改了\n```toml\na = 2\n```") == "a = 2\n"
    with pytest.raises(ReportError, match="没有"):
        take("a = 1")


def test_expression_cannot_reach_outside():
    with pytest.raises(ReportError, match="双下划线"):
        evaluate("().__class__", {}, "x")
