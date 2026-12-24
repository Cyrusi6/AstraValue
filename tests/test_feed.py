"""模型做事的过程：三家的输出整理得对不对，工具说得清不清楚，网页拿到的全过程齐不齐。"""
import json

from astrareport import feed
from astrareport.feed import LIMIT, agy_thoughts, describe, read, unwrap
from astrareport.steps import timeline


def lines(*events):
    return "\n".join(json.dumps(e, ensure_ascii=False) for e in events).encode()


def test_claude_thinks_then_uses_a_tool():
    block = lambda kind, **b: {"type": kind, "message": {"content": [b]}}
    use = block("assistant", type="tool_use", id="t1", name="Bash", input={"command": "python a.py", "description": "算增速"})
    raw = lines(block("assistant", type="thinking", thinking="先算增速"), use)
    think, tool = read(raw)["items"]
    assert think == {"kind": "think", "text": "先算增速"} and (tool["title"], tool["detail"], tool["state"]) == ("算增速", "python a.py", "running")
    back = block("user", type="tool_result", tool_use_id="t1", content=[{"type": "text", "text": "25%\n完"}], is_error=False)
    tool = read(raw + b"\n" + lines(back))["items"][1]
    assert (tool["output"], tool["lines"], tool["state"]) == ("25%\n完", 2, "ok")


def test_codex_reasoning_command_and_search():
    item = lambda kind, **x: {"type": f"item.{kind}", "item": x}
    raw = lines(item("completed", id="1", type="reasoning", text="**看资料**"), item("completed", id="2", type="tool_call", tool="exec"),
                item("started", id="3", type="command_execution", command="dir", status="in_progress"),
                item("completed", id="3", type="command_execution", command="dir", aggregated_output="没有这个文件夹", exit_code=1, status="failed"),
                item("completed", id="4", type="web_search", query="电价", results=[{"title": "公告", "url": "https://a.cn"}]))
    think, run, search = read(raw)["items"]
    assert think["kind"] == "think" and (run["state"], run["output"]) == ("failed", "没有这个文件夹")
    assert (search["title"], search["detail"], search["output"]) == ("上网查", "电价", "公告　https://a.cn")


def test_antigravity_thoughts_come_from_its_own_record(tmp_path, monkeypatch):
    session = "974e0450-4c54-4303-864d-8e1bf0f3214e"
    logs = tmp_path / session / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    (logs / "transcript_full.jsonl").write_bytes(lines({"step_index": 1, "thinking": "先读文件"}) + '\n{"step_index": 3, "thinking": "写到一'.encode())
    monkeypatch.setattr(feed, "AGY_HOME", tmp_path)
    step = lambda i, **x: {"event": "step_update", "step_update": {"step_index": i, **x}}
    tool = lambda state, **info: step(2, step_type="tool", state=state, tool_info={"name": "read_file", "parameters": {"Path": "D:/x/研报.md"}, **info})
    raw = lines({"event": "init", "conversation_id": session}, step(1, step_type="agent_response", state="DONE"), tool("ACTIVE"), tool("DONE", output="116 lines, 15016 bytes"))
    think, one = read(raw, agy_thoughts)["items"]
    assert think["text"] == "先读文件" and (one["title"], one["detail"], one["lines"], one["state"]) == ("读", "研报.md", 116, "ok")
    assert agy_thoughts("../../secret") == {} and agy_thoughts(None) == {}


def test_describe():
    said = lambda tool, **given: (lambda d: (d["act"], d["title"], d["detail"]))(describe(tool, given))
    assert said("file_change", changes=[{"path": "D:\\x\\假设.toml"}]) == ("write", "写", "假设.toml") and said("Edit", file_path="D:/x/研报.md")[0] == "write"
    assert said("read_file", Path="D:/x/a.txt", StartLine=3, EndLine=9)[2] == "a.txt 第 3—9 行"
    assert said("Bash", command="python -m astrareport.report x")[1] == "生成并检查研报" and said("Bash", command="cat src/astrareport/report.py")[1] == "运行命令"
    assert said("run_command", CommandLine='python -c "print(1)"')[1] == "运行脚本"
    assert said("TodoWrite", todos=[{"content": "读", "status": "completed"}, {"content": "写", "status": "pending"}])[2] == "✓ 读　· 写"
    assert said("没见过的", a=1) == ("other", "没见过的", '{"a": 1}')


def test_unwrap_codex_command():
    inner = "$env:PYTHONUTF8='1'; [Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false); Get-Content '研报.md'"
    quoted = "'" + inner.replace("'", "'\"'\"'") + "'"
    assert unwrap('"C:\\\\WINDOWS\\\\powershell.exe" -Command ' + quoted) == "Get-Content '研报.md'"
    assert unwrap("python a.py") == "python a.py" and unwrap("bash -c 'echo") == "bash -c 'echo"


def test_long_output_is_cut():
    raw = lines({"type": "item.completed", "item": {"id": "1", "type": "command_execution", "command": "x", "aggregated_output": "长" * (LIMIT + 50)}})
    assert len(read(raw)["items"][0]["output"]) < LIMIT + 30


def test_timeline_has_steps_and_who():
    say = lambda text: {"type": "item.completed", "item": {"type": "agent_message", "text": text}}
    mark = lambda **x: {"astrareport": 1, **x}
    raw = b"\n".join(json.dumps(e, ensure_ascii=False).encode() for e in (
        mark(kind="step", step="取数"), mark(kind="step", step="写稿"), mark(kind="ask", who="gpt"), say("写好了"), mark(kind="step", step="审稿"), mark(kind="ask", who="gemini")))
    assert [x.get("title") or x["text"] for x in timeline(raw)] == ["取数", "写稿", "GPT", "写好了", "审稿", "Gemini"]
