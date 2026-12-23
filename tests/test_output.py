"""图表和 PDF 真的能生成；没有浏览器的电脑跳过 PDF。"""
from pathlib import Path

import fitz
import pytest

from astrareport import charts, pdf, valuation


def test_charts(tmp_path):
    made = [charts.trend(tmp_path / "a.png", "收入", ["2024", "2025"], {"收入": [1.0, None], "利润": [0.5, 0.6]}, style="bar"),
            charts.multiple_history(tmp_path / "b.png", "市盈率", [("2025-01-31", 20.0), ("2025-02-28", 22.0)], 21.0),
            charts.compare(tmp_path / "c.png", "毛利率", [("甲", 30.0), ("乙", 20.0)], "%"),
            charts.heatmap(tmp_path / "d.png", "敏感性", valuation.sensitivity(10, [0, 0.1], [15, 20]))]
    assert all(p.stat().st_size > 5000 for p in made)


@pytest.mark.skipif(not any(Path(b).exists() for b in pdf.BROWSERS), reason="没有 Edge 或 Chrome")
def test_html_to_pdf(tmp_path):
    page = tmp_path / "a.html"
    page.write_text('<meta charset="utf-8"><h1>贵州茅台</h1>', "utf-8")
    with fitz.open(pdf.html_to_pdf(page, tmp_path / "a.pdf")) as document:
        assert "贵州茅台" in document[0].get_text()
