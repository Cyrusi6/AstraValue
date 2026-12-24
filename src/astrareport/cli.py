"""命令入口：python -m astrareport 美的集团"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .company import CompanyError
from .http import FetchError
from .pack import MissingData, build_pack


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="astrareport", description="为一家 A 股公司准备研报资料包")
    parser.add_argument("company", help="公司名或六位代码")
    parser.add_argument("--peers", nargs="+", metavar="代码", help="指定同行代码，不填就取同行业市值最大的 3 家")
    parser.add_argument("--data", type=Path, default=Path("data"), help="资料包放在哪里，默认 data")
    args = parser.parse_args(argv)
    try:
        folder = build_pack(args.company, args.data, args.peers)
    except (CompanyError, MissingData, FetchError) as exc:
        print(f"停下了：{exc}")
        return 1
    for gap in json.loads((folder / "pack.json").read_text("utf-8"))["gaps"]:
        print(f"没取到：{gap['item']}（{gap['reason']}）")
    print(f"资料包已生成：{(folder / '资料包.html').resolve()}")
    return 0
