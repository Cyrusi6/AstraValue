"""在后台写研报：启动 Claude Code 按 prompts/流程.md 走，一次只写一家。

它的输出原样存进 data/_任务/记录.jsonl，进度和结果都从这份记录里读，所以关掉网页再打开，进度还在。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import shelf
from .company import Company

STEPS = ["取数", "写稿", "审稿", "修改", "复核", "看成品", "定稿"]
MODEL = "opus"  # 写研报要用最强的一档，不跟随命令行里平时的设置
# 只给这几样工具；其中会改东西、会联网的，再按下面的名单放行，名单以外直接拒绝。读文件默认只能读项目文件夹里的。
TOOLS = "Read,Glob,Grep,Edit,Write,Bash,WebSearch,WebFetch,Agent,SendMessage"
ALLOWED = ["Edit(output/**)", "WebSearch", "WebFetch", "Agent", "SendMessage",
           "Bash(python -m astrareport *)", "Bash(python -m astrareport.report *)", "Bash(codex exec --sandbox read-only *)",
           "Bash(git add output/*)", 'Bash(git add "output/*)', "Bash(git commit -m *)"]
DENIED = ["Read(.env*)"]
PROMPT = """写{name}（{code}）的研报，按 prompts/流程.md 从头走到交付，文件夹名用 {folder}。

你在后台运行，没有人能回答问题，也没有人能批准权限。能做的只有：读项目里的文件，上网查，改 output/ 里的文件，运行 python -m astrareport 和 python -m astrareport.report，用 codex exec --sandbox read-only 审稿，用 git add 和 git commit -m 提交这份研报。
- 一次只运行一条命令，不用 cd、管道和重定向。不能运行临时脚本；要算的数都写进 假设.toml 由程序算。
- 被拒绝的操作不要重试，换允许的办法。
- 每进入一步，先单独输出一行“【进度】步骤名”。步骤名只用：{steps}。
- 最后一条消息就是交付说明，会原样显示在网页上：用短段落，不用表格和 Markdown 符号。没能写完就说清卡在哪、为什么。"""
RESUME = "刚才中断了。先看 output/{folder} 里已经写到哪，从中断的地方接着走完，规矩和前面一样。先输出一行现在所在步骤的“【进度】步骤名”。"


class JobError(RuntimeError):
    """现在不能这么做，原因直接给用户看。"""


class Jobs:
    def __init__(self, root: Path, command: list[str] | None = None):
        self.root, self.command = root, command
        self.info_path, self.log_path = root / "data" / "_任务" / "状态.json", root / "data" / "_任务" / "记录.jsonl"
        self.process: subprocess.Popen | None = None

    def start(self, company: Company) -> None:
        self._must_be_idle()
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_path.write_bytes(b"")
        folder = f"{company.code}-{company.name.replace('*', '')}"
        self._launch({"code": company.code, "name": company.name, "folder": folder, "started": time.time()})

    def resume(self) -> None:
        """从中断的地方接着写；还没真正开始就断了的，从头来。"""
        self._must_be_idle()
        info, log = self._info(), self._log()
        if not info:
            raise JobError("没有可以接着写的研报")
        self._launch(info, log["session"] if log["step"] else None)

    def stop(self) -> None:
        info = self._info()
        if info and self._running(info):
            self._save(info | {"stopped": True})
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(info["pid"])], capture_output=True)  # 连同它启动的审稿一起停
            if self.process:
                self.process.wait(10)

    def clear(self) -> None:
        self._must_be_idle()
        self.info_path.unlink(missing_ok=True)

    def state(self) -> dict | None:
        """给网页看的现状。status：running 正在写，done 写完，stopped 用户停的，failed 没写成。"""
        info = self._info()
        if not info:
            return None
        running = self._running(info)  # 先看程序在不在，再读记录，才不会漏掉最后几行
        log = self._log()
        out = {k: info[k] for k in ("code", "name", "started")} | {"step": log["step"], "steps": STEPS, "note": log["note"], "message": ""}
        if running:
            return out | {"status": "running"}
        if info.get("stopped"):
            return out | {"status": "stopped", "message": "你停掉了。已经写好的部分还在，可以接着写。"}
        result = log["result"]
        if result and not result.get("is_error") and self._finished(info):
            return out | {"status": "done", "message": result.get("result", "")}
        return out | {"status": "failed", "message": reason(result, log["tail"])}

    def _must_be_idle(self) -> None:
        info = self._info()
        if info and self._running(info):
            raise JobError(f"正在写{info['name']}，一次只写一家。等它写完，或者先停掉。")

    def _launch(self, info: dict, session: str | None = None) -> None:
        command = self.command or [find_claude()]
        args = [*command, "-p", "--output-format", "stream-json", "--verbose", "--model", MODEL, "--permission-mode", "dontAsk",
                "--strict-mcp-config", "--tools", TOOLS, "--allowedTools", *ALLOWED, "--disallowedTools", *DENIED]
        if session:
            args += ["--resume", session]
        prompt = (RESUME if session else PROMPT).format(**info, steps="、".join(STEPS))
        info = {k: v for k, v in info.items() if k != "stopped"} | {"offset": self.log_path.stat().st_size, "image": Path(command[0]).name}
        with self.log_path.open("ab") as log:  # 直接写进文件，关掉网页也不影响它继续写
            self.process = subprocess.Popen(args, cwd=self.root, env=environment(), stdin=subprocess.PIPE, stdout=log, stderr=log,
                                            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
        self._save(info | {"pid": self.process.pid})
        try:
            self.process.stdin.write(prompt.encode("utf-8"))
            self.process.stdin.close()
        except OSError:
            pass  # 一启动就退出了，原因在记录里，由 state 说明

    def _running(self, info: dict) -> bool:
        if self.process and self.process.pid == info["pid"]:
            return self.process.poll() is None
        # 网页重启过：按进程号找，再核对程序名，免得认错
        listed = subprocess.run(["tasklist", "/FI", f"PID eq {info['pid']}", "/FO", "CSV", "/NH"], capture_output=True).stdout
        return info["image"].lower().encode() in listed.lower()

    def _finished(self, info: dict) -> bool:
        """模型说写完不算数：要通过检查、已经定稿，而且是这次写的。"""
        summary = self.root / "output" / info["folder"] / "摘要.json"
        return summary.exists() and summary.stat().st_mtime >= info["started"] and not shelf.is_draft(self.root, summary.parent)

    def _info(self) -> dict | None:
        return json.loads(self.info_path.read_text("utf-8")) if self.info_path.exists() else None

    def _save(self, info: dict) -> None:
        self.info_path.write_text(json.dumps(info, ensure_ascii=False), "utf-8")

    def _log(self) -> dict:
        raw = self.log_path.read_bytes() if self.log_path.exists() else b""
        return read_log(raw, self._info()["offset"] if self.info_path.exists() else 0)


def read_log(raw: bytes, offset: int = 0) -> dict:
    """从记录里读出：走到哪步、最近在说什么、会话编号；结果只认 offset 之后的，也就是最近这次启动的。"""
    found = {"step": None, "note": "", "session": None, "result": None, "tail": ""}
    position = 0
    for line in raw.splitlines(keepends=True):
        fresh, position = position >= offset, position + len(line)
        text = line.decode("utf-8", "replace").strip()
        try:
            event = json.loads(text)
        except ValueError:
            event = None
        if not isinstance(event, dict):
            found["tail"] = text if fresh and text else found["tail"]
            continue
        if event.get("type") == "system" and event.get("subtype") == "init":
            found["session"] = event.get("session_id")
        elif event.get("type") == "result" and fresh:
            found["result"] = event
        elif event.get("type") == "assistant" and not event.get("parent_tool_use_id"):  # 不看审稿子代理说的话
            for part in event["message"]["content"]:
                if part.get("type") == "text":
                    steps = [s for s in re.findall(r"【进度】\s*(\w+)", part["text"]) if s in STEPS]
                    found["step"] = steps[-1] if steps else found["step"]
                    said = re.sub(r"【进度】.*", "", part["text"]).strip()
                    found["note"] = said.splitlines()[-1][:160] if said else found["note"]
    return found


def reason(result: dict | None, tail: str) -> str:
    """把失败原因说成人话；认不出来的，原话照给。"""
    said = (result or {}).get("result") or tail
    if re.search(r"authenticat|auth login|/login|\b401\b", said, re.I) and (result is None or result.get("is_error")):
        return "Claude Code 的命令行没有登录，或者登录过期了。在终端运行 claude auth login，登录好再点“接着写”。"
    if result is None:
        return "程序中途退出了，没有说明原因。" + (f"最后一行输出：{tail[:300]}" if tail else "")
    if result.get("is_error"):
        return "Claude Code 报错停下了，原话：" + (said or result.get("subtype", ""))[:500]
    return "模型停下了，但研报没有通过检查并定稿。它的说明：" + said


def environment() -> dict[str, str]:
    """去掉会让它用错账号的变量，并给审稿留够时间。"""
    keep = ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_GIT_BASH_PATH")
    env = {k: v for k, v in os.environ.items()
           if k.upper() in keep or not (k.upper().startswith(("CLAUDE", "ANTHROPIC_")) or k.upper() == "CODEX_API_KEY")}  # 都用平时登录的账号，不用密钥
    return env | {"BASH_DEFAULT_TIMEOUT_MS": "3000000", "BASH_MAX_TIMEOUT_MS": "3000000", "CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS": "0"}


def find_claude() -> str:
    """npm 装的 claude 是一个 .cmd，参数里的引号会被它改坏，所以找到它背后的 exe。"""
    found = shutil.which("claude")
    if found and not found.lower().endswith(".exe"):
        exe = Path(found).parent / "node_modules/@anthropic-ai/claude-code/bin/claude.exe"
        found = str(exe) if exe.exists() else None
    if not found:
        raise JobError("这台电脑上没有找到 Claude Code，先装好再来。")
    return found
