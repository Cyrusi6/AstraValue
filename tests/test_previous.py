"""和上一稿对账：漏交代的要拦下，改假设带来的变化要算对。沿用 test_report.py 的虚构研报：价值 = 每股盈利 5 元 × 市盈率。"""
import json

import pytest

from astrareport import previous, report
from test_report import BODY, TOML, write


@pytest.fixture
def rewrite(tmp_path, monkeypatch):
    """先出一份成品并记下，再按改过的假设出新的一份。"""
    monkeypatch.setattr(report, "html_to_pdf", lambda page, target: target.write_bytes(b"pdf"))

    def go(toml):
        out = write(tmp_path)
        assert report.make(out, tmp_path / "data")[1] == []
        previous.keep(out)
        page, problems, _ = report.make(write(tmp_path, toml), tmp_path / "data")
        html = page.read_text("utf-8")
        return problems, html[html.index("和上一稿比"):html.index("这个判断有多牢")], json.loads((out / "上一稿.json").read_text("utf-8"))
    return go


def test_no_block_without_a_previous_report(tmp_path, monkeypatch):
    monkeypatch.setattr(report, "html_to_pdf", lambda page, target: target.write_bytes(b"pdf"))
    out = write(tmp_path)
    previous.keep(out)  # 还没有成品，不记
    assert not (out / "上一稿.json").exists() and "和上一稿比" not in report.make(out, tmp_path / "data")[0].read_text("utf-8")


def test_same_assumptions(rewrite):
    problems, block, last = rewrite(TOML)
    assert problems == [] and last["rating"] == "中性" and last["price"] == 80 and "pe" in last["assume"]
    assert "一条没改" in block and "这次改了的假设" not in block


def test_changed_assumption_needs_a_reason_and_is_measured(rewrite):
    changed = TOML.replace("value = 20", "value = 30")
    problems, block, last = rewrite(changed)
    assert len(problems) == 1 and "加 changed" in problems[0] and "（pe）" in problems[0]
    before, middle = sum(last["worth"]) / 2, lambda text: f"{text:,.2f}".rstrip("0").rstrip(".")
    assert f"合理价值的中间数从 {middle(before)}元" in block and f"改过的假设全换回上次的数，会是 {middle(before)}元" in block and "其余的让它基本没变" in block
    problems, block, _ = rewrite(changed.replace("value = 30", 'value = 30\nchanged = "新品卖得好"'))
    assert problems == [] and "新品卖得好" in block and "这次改了的假设" in block


def test_every_old_assumption_must_be_accounted_for(rewrite):
    renamed = TOML.replace("[assume.pe]", "[assume.multiple_now]").replace("multiple(eps, pe)", "multiple(eps, multiple_now)").replace("{{pe}}", "{{multiple_now}}")
    assert "没有交代" in rewrite(renamed)[0][0]
    problems, block, _ = rewrite(renamed + '\n[actual.pe]\nis = "eps"\nsaid = "换了算法"\n')
    assert problems == [] and "上次估的，后来怎样" in block and "换了算法" in block
    bad = rewrite(renamed + '\n[actual.pe]\nis = "nothing"\n[actual.other]\nsaid = "x"\n')[0]
    assert len(bad) == 3 and any("缺 said" in x for x in bad) and any("nothing" in x for x in bad) and any("不是上一稿的假设" in x for x in bad)


def test_same_name_for_another_year_is_caught():
    last = {"assume": {"g": {"label": "2026年增速", "value": 1, "display": "1", "why": ""}}}
    assert "不是同一年" in previous.problems(last, {"assume": {"g": {"label": "2027年增速"}}}, {})[0]
