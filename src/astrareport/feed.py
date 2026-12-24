"""把三家命令行各不相同的输出，整理成同一种过程：想了什么、说了什么、用了什么工具、拿回什么结果。

Claude Code、Codex 的内容都在输出里；Antigravity 的思考不在输出里，要去它自己的对话记录里取。
各家给的都是整理过的思考摘要，不是模型内部的全部推理。
"""
from __future__ import annotations

import json
import re
import shlex
from collections.abc import Callable
from pathlib import Path

LIMIT = 4000  # 工具返回的内容只留开头这么多字
AGY_HOME = Path.home() / ".gemini" / "antigravity-cli" / "brain"


def read(raw: bytes, thoughts: Callable[[str], dict[int, str]] = lambda session: {}) -> dict:
    """读一家模型的一次输出。

    items 是过程，每条的 kind 是 think（想）、say（说）或 tool（用工具）；session 是会话编号，done 表示正常结束，
    error 是报错，tail 是最后一行看不懂的原文，said 是最后说的话。
    """
    found = {"session": None, "done": False, "error": "", "tail": "", "items": []}
    items, known, thinking = found["items"], {}, {}

    def text(kind: str, words: str | None) -> None:
        if words and words.strip():
            items.append({"kind": kind, "text": words.strip()})

    def tool(key, name: str, given: dict) -> dict:
        if key not in known:
            known[key] = {"kind": "tool", **describe(name, given), "output": "", "state": "running"}
            items.append(known[key])
        return known[key]

    for line in raw.decode("utf-8", "replace").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            e = None
        if not isinstance(e, dict):
            found["tail"] = line.strip() or found["tail"]
            continue
        kind = e.get("type") or e.get("event")
        # Claude Code
        if kind == "system" and e.get("subtype") == "init":
            found["session"] = e.get("session_id")
        elif kind in ("assistant", "user") and not e.get("parent_tool_use_id"):
            blocks = e["message"]["content"]
            for b in blocks if isinstance(blocks, list) else []:
                if b.get("type") == "thinking":
                    text("think", b.get("thinking"))
                elif b.get("type") == "text" and kind == "assistant":
                    text("say", b.get("text"))
                elif b.get("type") == "tool_use":
                    tool(b.get("id"), b["name"], b["input"])
                elif b.get("type") == "tool_result" and b.get("tool_use_id") in known:
                    back = b.get("content") or ""
                    back = back if isinstance(back, str) else "\n".join(x.get("text", "") for x in back)
                    finish(known[b["tool_use_id"]], back, bool(b.get("is_error")))
        elif kind == "result" and "is_error" in e:
            found["done"], found["error"] = not e["is_error"], (e.get("result") or e.get("subtype", "")) if e["is_error"] else ""
        # Codex
        elif kind == "thread.started":
            found["session"] = e.get("thread_id")
        elif kind in ("item.started", "item.updated", "item.completed"):
            item = e["item"]
            if item.get("type") in ("reasoning", "agent_message"):
                if kind == "item.completed":
                    text("think" if item["type"] == "reasoning" else "say", item.get("text"))
            elif item.get("type") != "tool_call":  # 只是外壳，里面做的事另有一条
                one = tool(item.get("id"), item.get("type", ""), item)
                if kind == "item.completed":
                    one |= describe(item.get("type", ""), item)
                    results = "\n".join(f"{r.get('title') or r.get('domain', '')}　{r.get('url', '')}".strip() for r in item.get("results") or [])
                    finish(one, item.get("aggregated_output") or results, item.get("status") == "failed" or bool(item.get("exit_code")))
        elif kind == "turn.completed":
            found["done"] = True
        elif kind in ("error", "turn.failed"):
            found["error"] = e.get("message") or (e.get("error") or {}).get("message", "")
        # Antigravity：一段话分成很多小块发来，按步骤编号拼起来
        elif kind == "init":
            found["session"] = e.get("conversation_id")
            thinking = thoughts(found["session"])
        elif kind == "step_update":
            step, at = e["step_update"], e["step_update"].get("step_index")
            if step.get("step_type") == "agent_response":
                if ("想", at) not in known:
                    known["想", at] = True
                    text("think", thinking.get(at))
                if step.get("text_delta", "").strip() and at not in known:
                    known[at] = {"kind": "say", "text": ""}
                    items.append(known[at])
                if at in known:
                    known[at]["text"] += step.get("text_delta", "")
            elif step.get("step_type") == "tool":
                info = step.get("tool_info") or {}
                one = tool(at, info.get("name") or step.get("tool_name", ""), info.get("parameters") or {})
                if step.get("state") != "ACTIVE":
                    finish(one, (info.get("error") or {}).get("message") or re.sub(r"^Command exited with code 0\.\s*(Command output:\n)?", "", info.get("output") or ""), step.get("state") != "DONE")
        elif kind == "result":
            result = e.get("result") or {}
            found["done"] = result.get("status") == "SUCCESS"
            found["error"] = "" if found["done"] else str(result.get("error") or result.get("status"))
    if found["error"]:
        found["done"] = False
    said = [x["text"].strip() for x in items if x["kind"] == "say"]
    found["said"] = said[-1] if said else ""
    return found


def finish(item: dict, output: str, failed: bool) -> None:
    output = output.strip()
    if size := re.fullmatch(r"(\d+) lines, \d+ bytes", output):  # Antigravity 读文件只告诉我们读了多少行
        item |= {"lines": int(size[1]), "output": "", "state": "failed" if failed else "ok"}
        return
    item["lines"] = output.count("\n") + 1 if output else 0
    item["output"] = output[:LIMIT] + ("\n……后面还有，没有全部显示" if len(output) > LIMIT else "")
    item["state"] = "failed" if failed else "ok"


def describe(tool: str, given: dict) -> dict:
    """把一次工具调用说成人话。三家的工具名和参数名不同，认不出的就写原名和参数。"""
    path = given.get("file_path") or given.get("Path") or next((x.get("path") for x in given.get("changes") or []), None)
    command = given.get("command") or given.get("CommandLine")
    if given.get("query") or tool == "web_search":
        return {"act": "search", "title": "上网查", "detail": given.get("query") or ""}
    if given.get("url") or given.get("Url"):
        return {"act": "web", "title": "打开网页", "detail": given.get("url") or given.get("Url")}
    if path:
        first, last = given.get("StartLine") or given.get("offset"), given.get("EndLine")
        where = "" if not first else f" 第 {first}—{last} 行" if last else f" 第 {first} 行起"
        return {"act": "write", "title": "写", "detail": Path(path).name} if re.search("write|edit|change", tool, re.I) else {"act": "read", "title": "读", "detail": Path(path).name + where}
    if command:
        command = unwrap(command)
        script = re.match(r"@['\"]\s|python3? (-c|-) ", command)
        title = "生成并检查研报" if re.search(r"-m astrareport\.report\b", command) else given.get("description") or ("运行脚本" if script else "运行命令")
        return {"act": "run", "title": title, "detail": command}
    if given.get("pattern"):
        return {"act": "search", "title": "查找", "detail": given["pattern"]}
    if given.get("steps") or tool in ("todo_list", "TodoWrite"):
        plan = given.get("steps") or given.get("items") or given.get("todos") or []
        done = lambda x: x.get("completed") or x.get("status") in ("done", "completed")
        return {"act": "plan", "title": "列计划", "detail": "　".join(("✓ " if done(x) else "· ") + str(x.get("title") or x.get("text") or x.get("content") or "") for x in plan)}
    return {"act": "other", "title": tool or "工具", "detail": json.dumps(given, ensure_ascii=False)[:200] if given else ""}


def unwrap(command: str) -> str:
    """去掉 Codex 在命令外面套的 powershell -Command '…'，以及开头设编码的那几句，只留真正做事的部分。"""
    if re.match(r"\W*\S*(powershell|pwsh|bash)", command, re.I):
        try:
            words = shlex.split(command)
        except ValueError:  # 引号不成对，原样显示
            return command
        if len(words) >= 3 and words[-2] in ("-Command", "-c", "-lc"):
            command = words[-1]
    return re.sub(r"^(\s*(\$env:\w+|\[Console\]::\w+|\$OutputEncoding)\s*=[^;\n]*[;\n])+\s*", "", command) or command


def agy_thoughts(session: str | None) -> dict[int, str]:
    """Antigravity 每一步的思考，按步骤编号。没有这份记录就当没有。"""
    if not re.fullmatch(r"[0-9a-f-]{36}", session or ""):
        return {}
    path, found = AGY_HOME / session / ".system_generated" / "logs" / "transcript_full.jsonl", {}
    for line in path.read_text("utf-8", "replace").splitlines() if path.exists() else []:
        try:
            row = json.loads(line)
        except ValueError:  # 正写到一半的那一行
            continue
        if row.get("thinking"):
            found[row.get("step_index")] = row["thinking"]
    return found
