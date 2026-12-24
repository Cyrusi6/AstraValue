"""本机网页：python -m astrareport.web

只监听这台电脑（127.0.0.1），别的机器打不开。网页文件在 page/ 里，数据来自研报文件夹，股价每次打开时现查；
写研报交给 job.py 在后台做，由哪家模型写是用户在网页上选的。
"""
from __future__ import annotations

import argparse
import socket
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Literal

import uvicorn
from fastapi import Body, Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import models, shelf
from .company import Company, CompanyError, check_supported, find_company
from .http import FetchError, Http
from .job import JobError, Jobs
from .market import fetch_live

PAGE = Path(__file__).parent / "page"
Writer = Literal[tuple(models.WRITERS)]


def own_page(x_astrareport: str = Header()) -> None:
    """要求带上自定义的请求头：别的网站发不出来，就不能替用户发起或停掉任务。"""


def lookup(root: Path, text: str) -> Company:
    http = Http(root / "data" / "_搜索")
    company = find_company(http, text)
    check_supported(http, company)
    return company


def create_app(root: Path, live=fetch_live, jobs: Jobs | None = None, lookup=lookup, status=models.status) -> FastAPI:
    jobs = jobs or Jobs(root)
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

    @app.get("/api/prices")
    def prices():
        """现价，以及离买卖价位多远。取不到就如实说，网页改用写稿那天的股价。"""
        items = shelf.reports(root)
        try:
            now = live(Http(root / "data" / "_搜索"), [Company(x["code"], x["name"]) for x in items])
        except (FetchError, ValueError, IndexError) as exc:
            raise HTTPException(502, f"现价没取到：{exc}") from exc
        return {x["code"]: now[x["code"]] | shelf.position(now[x["code"]]["price"], x["buy"], x["sell"]) for x in items if x["code"] in now}

    @app.get("/api/models")
    def writers():
        """能选谁来写，各自现在能不能用。要问三家的程序，得等几秒。"""
        return [x for x in status() if x["id"] in models.WRITERS]

    @app.get("/api/job")
    def job():
        return jobs.state()

    @app.post("/api/job", dependencies=[Depends(own_page)])
    def write(company: str = Body(min_length=1), writer: Writer = Body(), rewrite: bool = Body(False)):
        """先确认是哪家公司，再在后台开始写。已经有研报的，要用户再确认一次。"""
        try:
            target = lookup(root, company)
            old = next((x for x in shelf.reports(root) if x["code"] == target.code), None)
            if old and not rewrite:
                return {"confirm": f"{target.name}已经有一份 {old['date']} 的研报，重写会盖掉它。旧稿的正文和假设在 Git 里还能找到。"}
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
        if action not in ("stop", "clear"):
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


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="astrareport.web", description="打开本机网页")
    parser.add_argument("--root", type=Path, default=Path("."), help="项目根目录，默认当前目录")
    parser.add_argument("--port", type=int, default=8760)
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args(argv)
    address = f"http://127.0.0.1:{args.port}"
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", args.port)) == 0:
            print(f"{address} 已经在用，网页多半已经开着，直接打开它就行。要另开一个，用 --port 换个端口。")
            return 1
    print(f"网页地址：{address}　关掉这个窗口或按 Ctrl+C 就停止。")
    if not args.no_open:
        threading.Timer(1, webbrowser.open, [address]).start()
    uvicorn.run(create_app(args.root.resolve()), host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
