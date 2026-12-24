"""后台任务的开关：写研报或核对一件事，开始、停掉、接着做、现在到哪了。一次只做一件，真正干活的是 steps.py。

steps.py 是单独的程序，进度都写进 data/_任务/记录.jsonl，所以关掉网页再打开，进度还在。
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import zlib
from pathlib import Path

from . import models
from .company import Company
from .steps import CHECK_STEPS, STEPS, events, lock, note, timeline


class JobError(RuntimeError):
    """现在不能这么做，原因直接给用户看。"""


class Jobs:
    def __init__(self, root: Path, command: list[str] | None = None):
        self.root, self.desk = root, root / "data" / "_任务"
        self.command = command or [sys.executable, "-m", "astrareport.steps"]
        self.info_path, self.log_path = self.desk / "状态.json", self.desk / "记录.jsonl"
        self.process: subprocess.Popen | None = None

    def start(self, company: Company, writer: str) -> None:
        self._begin(kind="write", code=company.code, name=company.name, folder=f"{company.code}-{company.name.replace('*', '')}", writer=writer)

    def check(self, report: dict, key: str, what: str, prices: str, writer: str) -> None:
        """核对一件到期的事。key 是要看的日期，或者 buy、sell；what 和 prices 是给模型看的说明。"""
        self._begin(kind="check", code=report["code"], name=report["name"], folder=report["folder"], writer=writer,
                    report=report["date"], key=key, what=what, prices=prices)

    def resume(self, writer: str) -> None:
        """从中断的那一步接着做，可以换一家来写。"""
        self._must_be_idle()
        info = self._info()
        if not info:
            raise JobError("没有可以接着做的事")
        self._launch(info | {"writer": writer, "step": self._step(self._events()) or STEPS[0], "again": True})

    def stop(self) -> None:
        info = self._info()
        if info and self._running():
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(info["pid"])], capture_output=True)  # 连同它启动的模型一起停
            if self.process:
                self.process.wait(10)
            note(self.desk, kind="stop")

    def clear(self) -> None:
        self._must_be_idle()
        self.info_path.unlink(missing_ok=True)

    def state(self) -> dict | None:
        """给网页看的现状。kind：write 写研报，check 核对；status：running 正在做，done 做完，stopped 用户停的，failed 没做成。"""
        info = self._info()
        if not info:
            return None
        running = self._running()  # 先看程序在不在，再读记录，才不会漏掉最后几行
        marks = events(self.log_path.read_bytes())
        asked = next((e for e in reversed(marks) if e["kind"] in ("ask", "step")), {"kind": ""})  # 这一步还没请模型，就是程序自己在做
        out = {k: info[k] for k in ("kind", "code", "name", "started", "writer")} | {
            "step": self._step(marks), "steps": CHECK_STEPS if info["kind"] == "check" else STEPS, "message": ""}
        out["who"] = models.NAMES[asked["who"]] if asked["kind"] == "ask" else ""
        if running:
            return out | {"status": "running"}
        last = marks[-1] if marks else {"kind": ""}
        if last["kind"] == "stop":
            return out | {"status": "stopped", "message": "你停掉了，可以接着做。" + ("" if info["kind"] == "check" else "已经写好的部分还在。")}
        if last["kind"] == "end":
            return out | {"status": "done" if last["ok"] else "failed", "message": last["message"]}
        errors = (self.desk / "报错.txt").read_text("utf-8", "replace").split("\n") if (self.desk / "报错.txt").exists() else []
        tail = next((x.strip() for x in reversed(errors) if x.strip()), "")
        return out | {"status": "failed", "message": "程序中途退出了。" + (f"最后一行报错：{tail[:300]}" if tail else "")}

    def feed(self, seen: str = "") -> dict:
        """模型做事的全过程。seen 是网页手上那份的标记，没变化就不重发。"""
        items = timeline(self.log_path.read_bytes()) if self.info_path.exists() else []
        mark = str(zlib.crc32(json.dumps(items).encode()))
        return {"mark": mark, "items": None if mark == seen else items}

    def _must_be_idle(self) -> None:
        if self._running():
            info = self._info()
            raise JobError(f"正在{'核对' if info['kind'] == 'check' else '写'}{info['name']}，一次只做一件。等它做完，或者先停掉。")

    def _begin(self, **info) -> None:
        self._must_be_idle()
        self.desk.mkdir(parents=True, exist_ok=True)
        self.log_path.write_bytes(b"")
        self._launch(info | {"started": time.time(), "step": STEPS[0], "again": False})

    def _launch(self, info: dict) -> None:
        self._save(info)
        with (self.desk / "报错.txt").open("wb") as errors:  # 程序自己的报错单独放，和进度写在一起会互相覆盖
            self.process = subprocess.Popen(self.command, cwd=self.root, stdin=subprocess.DEVNULL, stdout=errors, stderr=errors,
                                            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
        self._save(info | {"pid": self.process.pid})

    def _running(self) -> bool:
        if self.process and self.process.poll() is None:
            return True
        if not self.info_path.exists():
            return False
        held = lock(self.desk)  # 网页重启过也认得出：正在写的程序一直占着这把锁
        if held:
            held.close()
        return not held

    @staticmethod
    def _step(marks: list[dict]) -> str | None:
        return next((e["step"] for e in reversed(marks) if e["kind"] == "step"), None)

    def _events(self) -> list[dict]:
        return events(self.log_path.read_bytes()) if self.log_path.exists() else []

    def _info(self) -> dict | None:
        return json.loads(self.info_path.read_text("utf-8")) if self.info_path.exists() else None

    def _save(self, info: dict) -> None:
        self.info_path.write_text(json.dumps(info, ensure_ascii=False), "utf-8")
