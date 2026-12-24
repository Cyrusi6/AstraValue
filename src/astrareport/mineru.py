"""公告 PDF 转 Markdown：把网址交给 MinerU 解析，表格比纯文字好读。密钥写在 .env 的 MINERU_API，没写就不转。

转出来的只给模型阅读；引用数字仍以程序从 PDF 里直接取出的文字为准，因为识别有可能认错数。
转过的存在 data/_MinerU/，同一份公告不会转第二次。接口说明：https://mineru.net/apiManage/docs
"""
from __future__ import annotations

import io
import re
import time
import zipfile
from pathlib import Path

from .http import FetchError, Http

API = "https://mineru.net/api/v4/"
ENV, CACHE = Path(".env"), Path("data/_MinerU")  # 命令都在项目根目录运行
BATCH, MINUTE = 40, 62  # 官方限每分钟交 50 份，这里一分钟交一批
PAUSE, WAIT = 5, 300  # 每隔几秒问一次；最多等几秒，没转完的下次取数再转


def key() -> str:
    lines = ENV.read_text("utf-8-sig").splitlines() if ENV.exists() else []
    found = next((m[1] for m in (re.match(r"\s*MINERU_API\s*=\s*(.*?)\s*$", line) for line in lines) if m), "")
    return found.strip("\"'").removeprefix("Bearer ")


def saved(url: str) -> Path:
    return CACHE / (Path(url).stem + ".md")


def convert(http: Http, urls: list[str]) -> None:
    """把还没转过的转好，存进 saved(url)。交不上去就抛 FetchError；个别没转成的不管。"""
    secret, urls = key(), [u for u in urls if not saved(u).exists()]
    if not secret or not urls:
        return
    CACHE.mkdir(parents=True, exist_ok=True)

    def ask(method: str, path: str, **body) -> dict:
        try:
            reply = http.request(method, API + path, headers={"Authorization": f"Bearer {secret}"}, timeout=60, **body).json()
        except FetchError as exc:
            raise FetchError("MinerU 密钥无效或者过期了，到 mineru.net 的 API 管理页换一个，写进 .env" if "401" in str(exc) else f"MinerU 连不上：{exc}") from exc
        if reply.get("code") != 0:
            raise FetchError(f"MinerU 没有接：{reply.get('msg')}")
        return reply["data"]

    waiting, problem = {}, None  # 批次编号 -> 这一批还没好的
    start = turn = time.monotonic()
    while (urls or any(waiting.values())) and time.monotonic() < start + WAIT:
        if urls and time.monotonic() >= turn:
            part = {str(i): u for i, u in enumerate(urls[:BATCH])}
            files = [{"url": u, "data_id": i} for i, u in part.items()]
            turn = time.monotonic() + MINUTE
            try:
                waiting[ask("POST", "extract/task/batch", json={"files": files, "model_version": "vlm", "enable_formula": False})["batch_id"]] = part
                urls = urls[BATCH:]
            except FetchError as exc:
                if "429" not in str(exc):  # 限流的下一分钟再交；别的问题不再交，已经接了的照样取回来
                    urls, problem = [], exc
        time.sleep(PAUSE)
        for batch, part in waiting.items():
            for one in ask("GET", f"extract-results/batch/{batch}")["extract_result"] if part else []:
                if one["state"] in ("done", "failed") and (url := part.pop(one["data_id"], None)) and one["state"] == "done":
                    with zipfile.ZipFile(io.BytesIO(http.request("GET", one["full_zip_url"], timeout=60).content)) as pack:
                        saved(url).write_bytes(pack.read("full.md"))
    if problem:
        raise problem
