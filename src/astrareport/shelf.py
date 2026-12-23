"""翻研报文件夹：有哪些研报、现价离买卖价位多远、历次评级怎么变。只读不写。"""
from __future__ import annotations

import json
import subprocess
import tomllib
from datetime import date
from pathlib import Path

SOURCES = ("研报.md", "假设.toml")


def reports(root: Path, today: date | None = None) -> list[dict]:
    """每份通过检查的研报一条。due 是已经到日子、该看的事，next 是下一件。"""
    day, found = (today or date.today()).isoformat(), []
    for path in sorted((root / "output").glob("*/摘要.json")):
        item = json.loads(path.read_text("utf-8"))
        coming = [w for w in item["watch"] if w["date"] > day]
        found.append(item | {"folder": path.parent.name, "draft": is_draft(root, path.parent),
                             "due": [w for w in item["watch"] if w["date"] <= day], "next": coming[0] if coming else None})
    return found


def position(price: float, buy: float, sell: float) -> dict:
    """现价和买卖价位比：到没到，还差多少。"""
    state = "buy" if price <= buy else "sell" if price >= sell else "between"
    return {"state": state, "to_buy": buy / price - 1, "to_sell": sell / price - 1}


def is_draft(root: Path, folder: Path) -> bool:
    """审完定稿的研报都提交过；有没提交的改动，就是还在写或还在审。"""
    return bool(_git(root, "status", "--porcelain", "--", *(str(folder / name) for name in SOURCES)).strip())


def history(root: Path, folder: Path) -> list[dict]:
    """从提交记录里读出历次评级，新的在前。评级没变、又在同一天或结论没变的，算同一次。"""
    path = (folder / "假设.toml").relative_to(root).as_posix()
    kept: list[dict] = []
    for line in _git(root, "log", "--format=%H %cs", "--", path).splitlines():
        commit, day = line.split()
        text = _git(root, "show", f"{commit}:{path}")
        if not text:  # 这次提交删掉了文件
            continue
        c = tomllib.loads(text)["conclusion"]
        headline = "" if "{{" in c["headline"] else c["headline"]  # 旧稿的数字已经算不出来
        now = {"date": day, "rating": c["rating"], "headline": headline}
        last = kept[-1] if kept else None
        if last and last["rating"] == now["rating"]:
            if last["headline"] == headline:
                last["date"] = day  # 结论没变，日期算最早那次
                continue
            if last["date"] == day:
                continue
        kept.append(now)
    return kept


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=root, capture_output=True, encoding="utf-8")
    return done.stdout if done.returncode == 0 else ""
