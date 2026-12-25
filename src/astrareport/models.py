"""三家模型各自怎么启动、能碰哪些文件、现在能不能用。

Claude 走 Claude Code，GPT 走 Codex，Gemini 走 Antigravity，用的都是命令行里平时登录的账号和额度。
写稿的只能改这一家的研报文件夹，审稿的什么都不能改。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import site
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

WRITERS = {"claude": "Claude", "gpt": "GPT", "gemini": "Gemini"}
NAMES = WRITERS | {"agy-claude": "Antigravity 里的 Claude"}
REVIEWERS = ["claude", "gpt", "agy-claude", "gemini"]  # 审稿从前往后挑第一个能用的，跳过写稿的那家
MODEL = {"claude": "opus", "gpt": "gpt-6.3-astra", "gemini": "gemini-4-neon-high", "agy-claude": "claude-opus-5-5-high"}
LOGIN = {"claude": "claude auth login", "gpt": "codex login", "gemini": "agy login", "agy-claude": "agy login"}


class ModelError(RuntimeError):
    """模型用不了或没做完，原因直接给用户看。"""


@dataclass(frozen=True)
class Place:
    root: Path
    folder: Path  # 模型在哪个文件夹里启动：写稿的是这一家的研报文件夹，只读的是一个无关紧要的文件夹
    write: bool  # 写稿 True，只读 False
    hidden: Path | None = None  # 这次不许读的文件夹。GPT 的沙箱管不了读，只能靠提示词


@dataclass(frozen=True)
class Call:
    args: list[str]
    cwd: Path
    prompt: str | None  # 从标准输入给的提示词；None 表示已经在 args 里


def call(who: str, prompt: str, place: Place, session: str | None = None) -> Call:
    """拼出启动命令。session 是上次的会话编号，给了就接着那次说。"""
    root, folder = place.root.as_posix(), place.folder.as_posix()
    if who == "claude":
        tools, allowed = "Read,Glob,Grep,WebSearch,WebFetch", ["WebSearch", "WebFetch"]
        if place.write:
            tools += ",Edit,Write,Bash"
            allowed += [f"Edit({place.folder.relative_to(place.root).as_posix()}/**)", "Bash(python -m astrareport.report *)"]
        args = [program("claude"), "-p", "--output-format", "stream-json", "--verbose", "--model", MODEL[who], "--permission-mode", "dontAsk",
                "--strict-mcp-config", "--tools", tools, "--allowedTools", *allowed, "--disallowedTools", "Read(.env*)",
                *([f"Read({place.hidden.relative_to(place.root).as_posix()}/**)"] if place.hidden else [])]
        return Call(args + (["--resume", session] if session else []), place.root, prompt)
    if who == "gpt":  # 沙箱只让写启动时所在的文件夹；命令不能联网，查资料用它自带的网页搜索
        args = [program("codex"), "exec", *(["resume", session] if session else []), "--json", "-m", MODEL[who], "-c", "model_reasoning_effort=high", "-c", "model_reasoning_summary=detailed",
                "-c", f"sandbox_mode={'workspace-write' if place.write else 'read-only'}", "-c", "web_search=live", "-"]
        return Call(args, place.folder, prompt)
    others = [x for x in [*place.root.iterdir(), *place.folder.parent.iterdir()] if x not in (place.folder, place.folder.parent)]
    closed = others if place.write else [place.root]  # 它自带的写文件工具不受沙箱限制，要逐个列出不许写的
    rules = {"allow": [f"read_file({root})", f"read_file({Path(site.getusersitepackages()).as_posix()})", "read_url(*)"],
             "deny": [f"read_file({x.as_posix()})" for x in [*place.root.glob(".env*"), *([place.hidden] if place.hidden else [])]] + [f"write_file({x.as_posix()})" for x in closed]}
    settings = {"enableTerminalSandbox": True, "toolPermission": "proceed-in-sandbox", "permissions": rules}
    args = [program("agy"), "--sandbox", "--settings", json.dumps(settings), "--model", MODEL[who], "--output-format", "stream-json",
            *(["--conversation", session] if session else []), "-p", prompt]
    return Call(args, place.folder, None)


def program(name: str) -> str:
    """npm 装的 claude 是一个 .cmd，参数里的引号会被它改坏，所以找到它背后的 exe。"""
    found = shutil.which(name)
    if name == "claude" and found and not found.lower().endswith(".exe"):
        exe = Path(found).parent / "node_modules/@anthropic-ai/claude-code/bin/claude.exe"
        found = str(exe) if exe.exists() else None
    if not found:
        raise ModelError(f"这台电脑上没有找到 {name} 命令，先装好再来。")
    return found


def environment() -> dict[str, str]:
    """密钥一律不传：既让三家都用平时登录的账号，也免得被模型看到。"""
    keep = ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_GIT_BASH_PATH")
    drop = re.compile(r"^(CLAUDE|ANTHROPIC_)|API_?KEY|_KEY$|TOKEN|SECRET|PASSWORD", re.I)
    env = {k: v for k, v in os.environ.items() if k.upper() in keep or not drop.search(k)}
    for name in [k for k in env if k.upper() == "PATH"]:  # 应用商店版的 pwsh 在 Codex 的沙箱里起不来，去掉后它会改用系统自带的
        env[name] = os.pathsep.join(p for p in env[name].split(os.pathsep) if "windowsapps" not in p.lower())
    return env | {"PYTHONUTF8": "1"}


def reason(who: str, seen: dict, advice: str = "换一家，或者等恢复后再点“接着做”。") -> str:
    """把没做完的原因说成人话；认不出来的，原话照给。advice 是额度用完时怎么办。"""
    said = seen["error"] or seen["tail"]
    if re.search(r"authenticat|auth login|/login|not logged in|sign in|\b401\b", said, re.I):
        return f"{NAMES[who]} 没有登录，或者登录过期了。在终端运行 {LOGIN[who]}，或者换一家，再点“接着做”。"
    if re.search(r"usage limit|quota|rate limit|resource.?exhausted|\b429\b", said, re.I):
        return f"{NAMES[who]} 的额度用完了。{advice}原话：{said[:300]}"
    return f"{NAMES[who]} 中途停下了" + (f"，原话：{said[:500]}" if said else "，没有说明原因。")


def status() -> list[dict]:
    """逐个查现在能不能用。ready：True 能用，False 用不了，None 没查出来，照样可以选。"""
    def one(who, check):
        for _ in range(2):  # 偶尔会查失败，再查一次
            try:
                found = check()
                break
            except ModelError as exc:
                found = [(False, str(exc))] * len(who)
                break
            except (OSError, ValueError, LookupError, TypeError, subprocess.SubprocessError):
                found = [(None, "没查到能不能用")] * len(who)
        return [{"id": x, "name": NAMES[x], "ready": ready, "text": text} for x, (ready, text) in zip(who, found)]
    with ThreadPoolExecutor(3) as pool:
        return sum(pool.map(one, [["claude"], ["gpt"], ["gemini", "agy-claude"]], [check_claude, check_gpt, check_agy]), [])


def reviewer(writer: str, found: list[dict], last: str | None = None, author: str = "") -> str:
    """挑审稿的：换一家能用的，复核时先找原来那家 last。别家都用不了，就让写稿那家另开一份，不带写稿时的记忆。

    重审时 author 是原稿的作者（Claude、GPT 或 Gemini），尽量也不找它。
    """
    ready = {x["id"]: x["ready"] for x in found}
    others = [x for x in REVIEWERS if x != writer and not (writer == "claude" and x == "agy-claude")]  # 都是 Claude，不算换一家
    if last in others and ready.get(last) is not False:
        return last
    fresh = [x for x in others if not author or author not in NAMES[x]]
    return next((x for want in (True, None) for pool in (fresh, others) for x in pool if ready.get(x) is want), writer)


def check_claude() -> list[tuple[bool, str]]:
    reply = json.loads(run([program("claude"), "auth", "status"]))
    return [(True, "已登录，剩余额度查不到") if reply["loggedIn"] else (False, f"没登录，先在终端运行 {LOGIN['claude']}")]


def check_gpt() -> list[tuple[bool, str]]:
    """额度只能向 codex app-server 问：先打招呼，再要数。"""
    process = subprocess.Popen([program("codex"), "app-server"], env=environment(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    timer = threading.Timer(20, lambda: subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True))
    timer.start()
    try:
        def send(**message):
            process.stdin.write(json.dumps(message).encode() + b"\n")
            process.stdin.flush()
        send(id=1, method="initialize", params={"clientInfo": {"name": "local", "version": "0"}})
        for line in process.stdout:
            reply = json.loads(line)
            if reply.get("id") == 1:
                send(method="initialized")
                send(id=2, method="account/rateLimits/read")
            elif reply.get("id") == 2:
                if "error" in reply:
                    return [(False, f"没登录，先在终端运行 {LOGIN['gpt']}")]
                limits = reply["result"]["rateLimits"]
                return [quota([(1 - x["usedPercent"] / 100, x.get("resetsAt"), x["windowDurationMins"] > 1440) for x in (limits["primary"], limits["secondary"]) if x])]
        raise ValueError("没有回答")
    finally:
        process.stdin.close()  # 输入一断它就自己退出；不退的由定时器收尾
        process.stdout.close()
        try:
            process.wait(5)
            timer.cancel()
        except subprocess.TimeoutExpired:
            pass


def check_agy() -> list[tuple[bool, str]]:
    """Antigravity 的额度分两池：Gemini 一池，Claude 一池。"""
    reply = json.loads(run([program("agy"), "usage", "--json"]))
    if reply["status"] != "SUCCESS":
        return [(False, f"没登录，先在终端运行 {LOGIN['gemini']}")] * 2
    pools = {g["name"].split()[0]: g["buckets"] for g in reply["command"]["data"]["groups"]}
    when = lambda text: datetime.fromisoformat(text).timestamp() if text else None
    return [quota([(b["remaining_fraction"], when(b.get("reset_time")), b["window"] == "weekly") for b in pools[name] if "remaining_fraction" in b])
            for name in ("Gemini", "Claude")]


def quota(limits: list[tuple[float, float | None, bool]]) -> tuple[bool, str]:
    """每项是（还剩几成，什么时候恢复，是不是按周算的）。只说最紧的那一项。"""
    left, reset, weekly = min(limits, key=lambda x: x[0])
    if left > 0.005:
        return True, f"{'本周' if weekly else '这几小时'}还剩 {left:.0%}"
    if not reset:
        return False, "额度用完了"
    at = datetime.fromtimestamp(max(x[1] or 0 for x in limits if x[0] <= 0.005) or time.time())
    return False, f"额度用完，{at.month} 月 {at.day} 日 {at:%H:%M} 恢复"


def run(args: list[str]) -> str:
    return subprocess.run(args, env=environment(), stdin=subprocess.DEVNULL, capture_output=True, timeout=30,
                          creationflags=subprocess.CREATE_NO_WINDOW).stdout.decode("utf-8", "replace")
