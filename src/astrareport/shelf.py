"""翻研报文件夹：有哪些研报、现价离买卖价位多远、有什么该处理了、写稿后出了什么新公告、历次评级怎么变。

只写一个文件：每份研报的 核对.json，记到日子或到价的事核对过没有、结果是什么。
"""
from __future__ import annotations

import json
import re
import subprocess
import tomllib
from datetime import date
from pathlib import Path

SOURCES = ("研报.md", "假设.toml", "独立判断.toml")  # 存进 Git 的；最早的研报没有独立判断
RESULTS = ("不用改", "要改主意", "还不能判断")  # 模型核对的三种结果
SEEN = "知道了"  # 用户自己看过，不用模型核对


def reports(root: Path, today: date | None = None) -> list[dict]:
    """每份通过检查的研报一条，checks 是每件事最近一次的核对。"""
    found = []
    for path in sorted((root / "output").glob("*/摘要.json")):
        item = json.loads(path.read_text("utf-8"))
        item |= {"folder": path.parent.name, "draft": is_draft(root, path.parent), "checks": last_checks(path.parent, item["date"])}
        found.append(item | due(item, today or date.today()))
    return found


def due(item: dict, today: date, dates: dict[str, str] | None = None) -> dict:
    """要看的每件事哪天到。dates 是 {报告期: 披露日}：等财报的，公司约了哪天就算哪天；没约的按研报写的。

    todo 是到了日子、还没处理的事，next 是下一件。每件事始终用研报里写的日期 date 当名字，on 才是真正要看的那天。
    """
    day, dates = today.isoformat(), dates or {}
    watch = sorted((w | {"on": dates.get(w.get("period"), w["date"]), "appointed": w.get("period") in dates} for w in item["watch"]), key=lambda w: w["on"])
    return {"watch": watch, "next": next((w for w in watch if w["on"] > day), None),
            "todo": [{"key": w["date"], "text": w["what"]} for w in watch if w["on"] <= day and not settled(item["checks"].get(w["date"]))]}


def news(item: dict, notices: list[dict]) -> list[dict]:
    """写稿后的新公告，带上核对结果。done 表示处理过了。"""
    return [n | {"check": item["checks"].get(n["key"]), "done": settled(item["checks"].get(n["key"]))} for n in notices]


def position(item: dict, live: dict, payouts: list[dict] | None) -> dict:
    """现价和买卖价位比：到没到，还差多少，要不要处理。payouts 是写稿后的除权除息，None 表示没查到。

    以股价那天为准：除息日还没开盘时拿到的是前一天的股价，买卖价也先不动。
    """
    price, done = live["price"], [p for p in payouts or [] if p["date"] <= live["time"][:10]]
    buy, sell = item["buy"], item["sell"]
    for p in done:
        buy, sell = ((x - p["cash"]) / (1 + p["extra"]) for x in (buy, sell))
    buy, sell = round(buy, 2), round(sell, 2)
    where = lambda p, low, high: "buy" if p <= low else "sell" if p >= high else "between"
    state, hit = where(price, buy, sell), None
    if state != "between":  # done：这个股价出来之后已经处理过。第二天价格还在，就再提醒一次；写稿时就到价的，研报已经说了怎么做，处理过一次就不再提醒
        old, seen = state == where(item["price"], item["buy"], item["sell"]), item["checks"].get(state)
        words = (f"跌到了买入价 {buy:g} 元", f"涨到了卖出价 {sell:g} 元") if not old else (f"在买入价 {buy:g} 元以下，写研报时就是", f"在卖出价 {sell:g} 元以上，写研报时就是")
        hit = {"key": state, "old": old, "text": f"现价 {price:g} 元，" + words[state == "sell"], "done": bool(seen) and (old or seen["day"] >= live["time"][:10])}
    return live | {"state": state, "buy": buy, "sell": sell, "to_buy": buy / price - 1, "to_sell": sell / price - 1,
                   "payouts": done, "payouts_known": payouts is not None, "hit": hit}


def settled(check: dict | None) -> bool:
    """到日子的事、新出的公告算不算处理完：核对过、不用改，或者用户说知道了。要改主意的，等重写了研报才算完。"""
    return bool(check) and check["result"] in (RESULTS[0], SEEN)


def last_checks(folder: Path, report_date: str) -> dict[str, dict]:
    """每件事最近一次的核对，只认针对现在这份研报的。"""
    path = folder / "核对.json"
    entries = json.loads(path.read_text("utf-8")) if path.exists() else []
    return {e["key"]: e for e in entries if e["report"] == report_date}


def record(folder: Path, report_date: str, key: str, **entry) -> None:
    """记一次核对。key 是要看的日期、buy、sell，或者一条公告的编号；entry 里有 day、by、result，模型核对的还有 action、rewrite、text。"""
    path = folder / "核对.json"
    entries = json.loads(path.read_text("utf-8")) if path.exists() else []
    path.write_text(json.dumps([*entries, {"report": report_date, "key": key} | entry], ensure_ascii=False, indent=1), "utf-8")


def is_draft(root: Path, folder: Path) -> bool:
    """审完定稿的研报都提交过；有没提交的改动，就是还在写或还在审。"""
    return bool(_git(root, "status", "--porcelain", "--", *(str(folder / name) for name in SOURCES)).strip())


def author(root: Path, folder: Path) -> str:
    """现在这份正文是哪家写的，从最近一次改正文的提交说明里认，认不出来返回空的。"""
    said = _git(root, "log", "-1", "--format=%b", "--", str(folder / "研报.md"))
    found = re.search(r"(Claude|GPT|Gemini) [写改]稿", said) or re.search(r"Co-Authored-By: (Claude|GPT|Gemini)", said)
    return found[1] if found else ""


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
