"""本机网页：python -m astrareport.web

只监听这台电脑（127.0.0.1），别的机器打不开。网页文件在 page/ 里，数据来自研报文件夹，股价每次打开时现查；
写研报交给 job.py 在后台做，由哪家模型写是用户在网页上选的。
"""
from __future__ import annotations

import argparse
import socket
import sys
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

import httpx
import uvicorn
from fastapi import Body, Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import models, shelf
from .company import Company, CompanyError, check_supported, find_company
from .http import FetchError, Http
from .job import JobError, Jobs
from .market import fetch_live, fetch_payouts, fetch_schedule
from .notices import fetch_new

PAGE = Path(__file__).parent / "page"
Writer = Literal[tuple(models.WRITERS)]
FRESH = 1800  # 除息、披露日和新公告查过一次，半小时内不重复查


def own_page(x_astrareport: str = Header()) -> None:
    """要求带上自定义的请求头：别的网站发不出来，就不能替用户发起或停掉任务。"""


def lookup(root: Path, text: str) -> Company:
    http = Http(root / "data" / "_搜索")
    company = find_company(http, text)
    check_supported(http, company)
    return company


def create_app(root: Path, live=fetch_live, jobs: Jobs | None = None, lookup=lookup, status=models.status, payouts=fetch_payouts,
               notices=fetch_new, schedule=fetch_schedule) -> FastAPI:
    jobs, kept = jobs or Jobs(root), {}
    app = FastAPI(title="AstraReport", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])  # 不让别的网站借浏览器来读
    app.mount("/page", StaticFiles(directory=PAGE), name="page")

    def find(code: str) -> dict:
        for item in shelf.reports(root):
            if item["code"] == code:
                return item
        raise HTTPException(404, "没有这家公司的研报")

    @app.get("/")
    def home():
        return FileResponse(PAGE / "home.html")

    @app.get("/read/{code}")
    def read(code: str):
        find(code)
        return FileResponse(PAGE / "read.html")

    @app.get("/api/reports")
    def list_reports():
        return shelf.reports(root)

    @app.get("/api/reports/{code}")
    def one_report(code: str):
        item = find(code)
        return item | {"history": shelf.history(root, root / "output" / item["folder"])}

    def once(key: tuple, ask):
        """半小时内查过就用上次的；没查到返回 None，下次再查。"""
        if key not in kept or time.monotonic() - kept[key][0] > FRESH:
            try:
                kept[key] = time.monotonic(), ask()
            except (FetchError, ValueError, KeyError):
                return None
        return kept[key][1]

    def look(items: list[dict]) -> dict[str, dict]:
        """现价、除息后的买卖价位，以及离它们多远。"""
        http = Http(root / "data" / "_搜索")
        now = live(http, [Company(x["code"], x["name"]) for x in items])
        dated = [(x["code"], x["date"]) for x in items]
        paid = once(("除息", *dated), lambda: payouts(http, dated)) or {}  # 没查到除息，买卖价先不调，网页会说明
        return {x["code"]: shelf.position(x, now[x["code"]], paid.get(x["code"])) for x in items if x["code"] in now}

    @app.get("/api/prices")
    def prices():
        """取不到就如实说，网页改用写稿那天的股价。"""
        try:
            return look(shelf.reports(root))
        except (FetchError, ValueError, IndexError) as exc:
            raise HTTPException(502, f"现价没取到：{exc}") from exc

    def new_notices(item: dict) -> list[dict] | None:
        since = item.get("fetched", item["date"])  # 取数那天之前的，写稿时都看得到
        found = once((item["code"], since), lambda: notices(Http(root / "data" / "_搜索"), Company(item["code"], item["name"]), since))
        return None if found is None else shelf.news(item, found)

    @app.get("/api/news")
    def news():
        """每家写稿后的新公告（没查到是 null），以及按预约披露日重排过的要看的事。"""
        items, today = shelf.reports(root), date.today()
        codes = [x["code"] for x in items]
        dates = once(("披露日", *codes), lambda: schedule(Http(root / "data" / "_搜索"), codes, (today - timedelta(days=370)).isoformat())) or {}
        with ThreadPoolExecutor(4) as pool:
            found = list(pool.map(new_notices, items))
        return {x["code"]: {"news": n} | shelf.due(x, today, dates.get(x["code"])) for x, n in zip(items, found)}

    @app.get("/api/models")
    def writers():
        """能选谁来写，各自现在能不能用。要问三家的程序，得等几秒。"""
        return [x for x in status() if x["id"] in models.WRITERS]

    @app.post("/api/reports/{code}/check", dependencies=[Depends(own_page)])
    def check(code: str, key: str = Body(), writer: Writer = Body()):
        """让选定的模型核对一件到了日子（key 是日期）、到了价位（key 是 buy、sell）的事，或者一条新公告（key 是它的编号）。"""
        item = find(code)
        try:
            now = look([item]).get(code)
        except (FetchError, ValueError, IndexError):
            now = None
        what = next((w["what"] for w in item["watch"] if w["date"] == key), None)
        if now and now["hit"] and now["hit"]["key"] == key:
            what = now["hit"]["text"] + "。研报写的" + ("买入" if key == "buy" else "卖出") + "条件现在是否都满足。"
        if notice := next((n for n in new_notices(item) or [] if n["key"] == key), None) if key.startswith("公告") else None:
            what = f"公司在 {notice['date']} 发了公告《{notice['title']}》（{notice['url']}）。它让研报写的哪个条件成立了，或者是不是研报没想到的大事。"
        if not what:
            raise HTTPException(404, "没有这件要核对的事，刷新页面看看")
        said = f"现价 {now['price']:g} 元（{now['time']}）。买入价 {now['buy']:g} 元，卖出价 {now['sell']:g} 元" if now else "现价没取到，自己上网查"
        if now:
            said += "，写稿后没有除息。" if now["payouts_known"] and not now["payouts"] else "，写稿后的除息已经减掉。" if now["payouts_known"] else "，写稿后有没有除息没查到，自己核实。"
        try:
            jobs.check(item, key, what, said, writer)
        except JobError as exc:
            raise HTTPException(409, str(exc)) from exc
        return jobs.state()

    @app.post("/api/reports/{code}/review", dependencies=[Depends(own_page)])
    def review(code: str, writer: Writer = Body(), sure: bool = Body(False)):
        """重审一份写好的研报，不取新资料。先告诉用户会怎么做，确认了才开始。"""
        item = find(code)
        if not sure:
            return {"confirm": f"重审{item['name']}：仍用 {item['date']} 的资料和股价，由 {models.NAMES[writer]} 改稿，另找一家来审，评级可能会变。想换成最新资料，就在上面输入公司名重写。"}
        try:
            jobs.review(item, writer)
        except JobError as exc:
            raise HTTPException(409, str(exc)) from exc
        return jobs.state()

    @app.post("/api/reports/{code}/seen", dependencies=[Depends(own_page)])
    def seen(code: str, keys: list[str] = Body(embed=True)):
        """用户说知道了，不用模型核对。几条公告可以一起说。"""
        item = find(code)
        known = {"buy", "sell", *(w["date"] for w in item["watch"])}
        if any(key.startswith("公告") for key in keys):
            known |= {n["key"] for n in new_notices(item) or []}
        if not set(keys) <= known:
            raise HTTPException(404, "没有这件要看的事")
        for key in keys:
            shelf.record(root / "output" / item["folder"], item["date"], key, day=date.today().isoformat(), by="你", result=shelf.SEEN)
        return find(code)

    @app.get("/api/job")
    def job():
        return jobs.state()

    @app.get("/api/job/feed")
    def feed(seen: str = ""):
        return jobs.feed(seen)

    @app.post("/api/job", dependencies=[Depends(own_page)])
    def write(company: str = Body(min_length=1), writer: Writer = Body(), rewrite: bool = Body(False)):
        """先确认是哪家公司，再在后台开始写。已经有研报的，要用户再确认一次。"""
        try:
            target = lookup(root, company)
            old = next((x for x in shelf.reports(root) if x["code"] == target.code), None)
            if old and not rewrite:
                return {"confirm": f"{target.name}已经有一份 {old['date']} 的研报，重写会盖掉它，新的一份会写清和它比变了什么。旧稿的正文和假设在 Git 里还能找到。"}
            jobs.start(target, writer)
        except (CompanyError, FetchError, JobError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return jobs.state()

    @app.post("/api/job/resume", dependencies=[Depends(own_page)])
    def resume(writer: Writer = Body(embed=True)):
        try:
            jobs.resume(writer)
        except JobError as exc:
            raise HTTPException(409, str(exc)) from exc
        return jobs.state()

    @app.post("/api/job/{action}", dependencies=[Depends(own_page)])
    def act(action: str):
        if action not in ("stop", "clear", "restore"):
            raise HTTPException(404, "没有这个操作")
        try:
            getattr(jobs, action)()
        except JobError as exc:
            raise HTTPException(409, str(exc)) from exc
        return jobs.state()

    @app.get("/files/{code}.{kind}")
    def files(code: str, kind: str):
        item = find(code)
        if kind not in ("html", "pdf"):
            raise HTTPException(404, "没有这个文件")
        path = (root / "output" / item["folder"] / item["page"]).with_suffix("." + kind)
        return FileResponse(path, filename=path.name, content_disposition_type="inline")

    return app


def already_open(address: str) -> bool:
    """占着这个端口的是不是本项目的网页。"""
    try:
        return "<title>我的研报</title>" in httpx.get(address, timeout=5, trust_env=False).text
    except httpx.HTTPError:
        return False


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="astrareport.web", description="打开本机网页")
    parser.add_argument("--root", type=Path, default=Path("."), help="项目根目录，默认当前目录")
    parser.add_argument("--port", type=int, default=8760)
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args(argv)
    address = f"http://127.0.0.1:{args.port}"
    with socket.socket() as probe:
        used = probe.connect_ex(("127.0.0.1", args.port)) == 0
    if used and already_open(address):
        print(f"网页已经开着：{address}")
        if not args.no_open:
            webbrowser.open(address)
        return 0
    if used:
        print(f"{address} 被别的程序占着，用 --port 换个端口。")
        return 1
    print(f"网页地址：{address}　关掉这个窗口或按 Ctrl+C 就停止。")
    if not args.no_open:
        threading.Timer(1, webbrowser.open, [address]).start()
    uvicorn.run(create_app(args.root.resolve()), host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
