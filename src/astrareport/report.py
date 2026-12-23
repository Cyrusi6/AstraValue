"""出研报：python -m astrareport.report output/公司文件夹

文件夹里要先有 假设.toml 和 研报.md；算数、画图、排版、检查都通过后，写出同内容的网页和 PDF。
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from .calc import ReportError, load
from .check import check
from .layout import build
from .pdf import html_to_pdf


def make(folder: Path, data_root: Path = Path("data")) -> tuple[Path, list[str], list[str]]:
    """返回（网页路径，必须改的问题，提醒）。有问题时只出网页方便改稿，并删掉旧 PDF，免得误用。"""
    spec, numbers, pack = load(folder, data_root / folder.resolve().name)
    text = (folder / "研报.md").read_text("utf-8")
    html = build(spec, text, numbers, pack, folder / "图")
    problems, notes = check(spec, text, numbers, html)
    page = folder / f"{pack['company']['name'].replace('*', '')}研报.html"
    page.write_text(html, "utf-8")
    table = [asdict(x) | {"display": x.text()} for x in numbers.values()]
    (folder / "数字.json").write_text(json.dumps(table, ensure_ascii=False, indent=1), "utf-8")  # 给审稿的人核对
    page.with_suffix(".pdf").unlink(missing_ok=True)
    if not problems:
        html_to_pdf(page, page.with_suffix(".pdf"))
    return page, problems, notes


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="astrareport.report", description="由假设和正文生成研报网页和 PDF")
    parser.add_argument("folder", type=Path, help="研报文件夹，名字和 data 下的资料包一致")
    parser.add_argument("--data", type=Path, default=Path("data"))
    args = parser.parse_args(argv)
    try:
        page, problems, notes = make(args.folder, args.data)
    except ReportError as exc:
        print(f"停下了：{exc}")
        return 1
    for line in notes:
        print("提醒：" + line)
    for line in problems:
        print("要改：" + line)
    print(f"网页：{page.resolve()}" + ("\n检查没通过，未生成 PDF" if problems else f"\nPDF：{page.with_suffix('.pdf').resolve()}"))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
