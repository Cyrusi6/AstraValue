"""出研报：python -m astrareport.report output/公司文件夹

文件夹里要先有 假设.toml 和 研报.md；算数、画图、排版、检查都通过后，写出同内容的网页和 PDF，
以及给本机网页首页用的 摘要.json。
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from . import levers, previous, steady
from .calc import Number, ReportError, load
from .check import check
from .layout import build, fill
from .pdf import html_to_pdf


def make(folder: Path, data_root: Path = Path("data"), pdf: bool = True) -> tuple[Path, list[str], list[str]]:
    """返回（网页路径，必须改的问题，提醒）。有问题或不要 PDF 时只出网页方便改稿，并删掉旧 PDF，免得误用。"""
    source, data_dir = folder / "假设.toml", data_root / folder.resolve().name
    spec, numbers, pack = load(source, data_dir)
    second = steady.read_second(folder / steady.SECOND, data_dir) if (folder / steady.SECOND).exists() else None
    text = (folder / "研报.md").read_text("utf-8")
    last = previous.read(folder)
    solid = steady.section(spec, numbers, pack, second)
    top = levers.rank(spec, numbers, pack)
    changes = previous.section(last, spec, numbers, pack) if last else ""
    html = build(spec, text, numbers, pack, folder / "图", changes + solid + levers.section(top, spec, numbers))
    problems, notes = check(spec, text, numbers, html)
    problems += previous.problems(last, spec, numbers) if last else []
    if said := steady.clash(spec, numbers, pack):
        problems.append(said)
    page = folder / f"{pack['company']['name'].replace('*', '')}研报.html"
    page.write_text(html, "utf-8")
    notes += ["最影响结论的假设，理由要写得最扎实：" + "、".join(f"{x.label}（{x.name}）" for x in top)] if top else []
    weigh = {x.name: {"影响": {"往下": x.down, "往上": x.up, "变到多少结论会变": x.turn}} for x in top}
    table = [asdict(x) | {"display": x.text()} | weigh.get(x.name, {}) for x in numbers.values()]
    (folder / "数字.json").write_text(json.dumps(table, ensure_ascii=False, indent=1), "utf-8")  # 给审稿的人核对
    summary = folder / "摘要.json"
    for old in (page.with_suffix(".pdf"), summary):
        old.unlink(missing_ok=True)
    if pdf and not problems:
        html_to_pdf(page, page.with_suffix(".pdf"))
        summary.write_text(json.dumps(brief(spec, numbers, pack, second) | {"page": page.name}, ensure_ascii=False, indent=1), "utf-8")
    return page, problems, notes


def brief(spec: dict, numbers: dict[str, Number], pack: dict, second: tuple | None = None) -> dict:
    """首页一张卡片要用的内容。买卖价位取研报里显示的数，免得网页和研报差几角钱。"""
    c, quote = spec["conclusion"], pack["quote"]
    shown = lambda key: float(numbers[c[key]].text().removesuffix("元").replace(",", ""))
    watch = sorted(({"date": w["date"].isoformat(), "what": fill(w["what"], numbers)} | ({"period": w["period"].isoformat()} if "period" in w else {})
                    for w in c["watch"]), key=lambda w: w["date"])
    return {"code": pack["company"]["code"], "name": pack["company"]["name"], "date": quote["date"], "fetched": pack["fetched_on"], "price": quote["price"],
            "rating": c["rating"], "headline": fill(c["headline"], numbers), "buy": shown("buy"), "sell": shown("sell"),
            **{key: numbers[c[key]].text() for key in ("value_low", "value_high", "return", "long_return", "hurdle")}, "watch": watch,
            "second": second and {"rating": second[0]["rating"], "worth": steady.worth(*second), "hurdle": second[1][second[0]["hurdle"]].text()}}


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="astrareport.report", description="由假设和正文生成研报网页和 PDF")
    parser.add_argument("folder", type=Path, help="研报文件夹，名字和 data 下的资料包一致")
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--no-pdf", action="store_true", help="只出网页并检查；受限环境里打不开浏览器时用")
    args = parser.parse_args(argv)
    try:
        page, problems, notes = make(args.folder, args.data, not args.no_pdf)
    except ReportError as exc:
        print(f"停下了：{exc}")
        return 1
    for line in notes:
        print("提醒：" + line)
    for line in problems:
        print("要改：" + line)
    print(f"网页：{page.resolve()}" + ("\n检查没通过，未生成 PDF" if problems else "\n检查通过，按要求没有生成 PDF" if args.no_pdf else f"\nPDF：{page.with_suffix('.pdf').resolve()}"))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
