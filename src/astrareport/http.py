"""联网取数：断线自动重试，并把每次拿到的原始返回存一份，方便回头核对。"""
from __future__ import annotations

import json
import time
from pathlib import Path

import httpx


class FetchError(RuntimeError):
    """重试后仍然取不到。"""


class Http:
    def __init__(self, raw_dir: Path, client: httpx.Client | None = None, wait: float = 1.0):
        self.raw_dir, self.wait = raw_dir, wait
        # 都是国内站点，不走系统代理。
        self.client = client or httpx.Client(timeout=20, trust_env=False, follow_redirects=True,
                                             headers={"User-Agent": "Mozilla/5.0"})

    def request(self, method: str, url: str, tries: int = 4, **kwargs) -> httpx.Response:
        error = ""
        for attempt in range(tries):
            if attempt:
                time.sleep(self.wait * attempt)
            try:
                response = self.client.request(method, url, **kwargs)
                if response.status_code == 200:
                    return response
                error = f"HTTP {response.status_code}"
            except httpx.TransportError as exc:
                error = type(exc).__name__
        raise FetchError(f"{url.split('?')[0]} 试了 {tries} 次仍失败：{error}")

    def json(self, name: str, url: str, method: str = "GET", **kwargs) -> dict | list:
        response = self.request(method, url, **kwargs)
        try:
            data = response.json()
        except ValueError as exc:
            raise FetchError(f"{name} 返回的不是 JSON") from exc
        self.save(name + ".json", json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"))
        return data

    def save(self, name: str, content: bytes) -> Path:
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        path = self.raw_dir / name
        path.write_bytes(content)
        return path
