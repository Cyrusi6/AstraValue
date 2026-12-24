"""三家模型：启动命令给的权限对不对，三种输出格式读得对不对，能不能用、由谁审挑得对不对。"""
import json

import pytest

from astrareport import models
from astrareport.models import Place, call, environment, quota, read, reason, reviewer


@pytest.fixture
def place(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "program", lambda name: name)
    for name in ("src", "data", "output/600001-甲", "output/600002-乙"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / ".env").write_text("KEY=1", "utf-8")
    return lambda write: Place(tmp_path, tmp_path / "output" / "600001-甲", write)


def test_claude_permissions(place):
    args = call("claude", "你好", place(True), "s1").args
    assert "Edit(output/600001-甲/**)" in args and "Read(.env*)" in args and args[-2:] == ["--resume", "s1"] and "dontAsk" in args
    assert not any("git" in x or "codex" in x for x in args)
    check = call("claude", "你好", place(False))
    assert check.args[check.args.index("--tools") + 1] == "Read,Glob,Grep,WebSearch,WebFetch" and check.prompt == "你好"


def test_gpt_writes_only_where_it_starts(place):
    write, check = call("gpt", "你好", place(True), "t1"), call("gpt", "你好", place(False))
    assert write.cwd.name == "600001-甲" and "sandbox_mode=workspace-write" in write.args and write.args[1:4] == ["exec", "resume", "t1"]
    assert "sandbox_mode=read-only" in check.args and "resume" not in check.args and not any("network" in x for x in write.args)


def test_gemini_rules(place):
    def rules(write):
        args = call("gemini", "你好", place(write)).args
        assert "--sandbox" in args and args[-2:] == ["-p", "你好"] and "--dangerously-skip-permissions" not in args
        return json.loads(args[args.index("--settings") + 1])["permissions"]["deny"]
    root = place(True).root.as_posix()
    assert {f"read_file({root}/.env)", f"write_file({root}/src)", f"write_file({root}/data)", f"write_file({root}/output/600002-乙)"} <= set(rules(True))
    assert not {f"write_file({root}/output/600001-甲)", f"write_file({root}/output)"} & set(rules(True)) and f"write_file({root})" in rules(False)


def lines(*items):
    return "\n".join(json.dumps(x, ensure_ascii=False) if isinstance(x, dict) else x for x in items).encode()


def test_read_claude():
    say = lambda text, parent=None: {"type": "assistant", "parent_tool_use_id": parent, "message": {"content": [{"type": "text", "text": text}]}}
    raw = lines({"type": "system", "subtype": "init", "session_id": "a"}, say("好了"), say("别人说的", "t"), {"type": "result", "is_error": False, "result": "好了"})
    assert read(raw) == {"session": "a", "said": "好了", "now": "好了", "done": True, "error": "", "tail": ""}
    bad = read(lines({"type": "result", "is_error": True, "result": "Failed to authenticate"}))
    assert not bad["done"] and "claude auth login" in reason("claude", bad)


def test_read_codex():
    raw = lines({"type": "thread.started", "thread_id": "b"}, {"type": "item.completed", "item": {"type": "agent_message", "text": "第一句"}},
                {"type": "item.completed", "item": {"type": "command_execution"}}, {"type": "item.completed", "item": {"type": "agent_message", "text": "第二句"}}, {"type": "turn.completed"})
    assert (read(raw)["session"], read(raw)["said"], read(raw)["done"]) == ("b", "第二句", True)
    out = read(lines({"type": "error", "message": "You’ve hit your usage limit."}, {"type": "turn.failed", "error": {"message": "You’ve hit your usage limit."}}))
    assert not out["done"] and "GPT 的额度用完了" in reason("gpt", out)


def test_read_antigravity():
    step = lambda i, text, kind="agent_response": {"event": "step_update", "step_update": {"step_index": i, "step_type": kind, "text_delta": text}}
    raw = lines({"event": "init", "conversation_id": "c"}, step(1, "先看"), step(1, "资料\n"), step(2, "", "tool"), step(3, "写"), step(3, "完了"), step(3, "\n"),
                {"event": "result", "result": {"status": "SUCCESS", "response": "先看资料\n写完了"}})
    assert (read(raw)["session"], read(raw)["said"], read(raw)["done"]) == ("c", "写完了", True)
    bad = read(lines({"event": "result", "result": {"status": "ERROR", "error": "RESOURCE_EXHAUSTED"}}))
    assert not bad["done"] and "Gemini 的额度用完了" in reason("gemini", bad)


def test_now_shows_what_it_is_doing():
    tool = lambda name, **given: {"type": "assistant", "message": {"content": [{"type": "text", "text": "看资料\n再算"}, {"type": "tool_use", "name": name, "input": given}]}}
    assert read(lines(tool("Read", file_path="D:/x/年报.txt")))["now"] == "再算"  # 有话就用它的话
    assert read(lines(tool("Read", file_path="D:/x/a"), tool("Edit", file_path="D:/x/研报.md")))["now"] == "在写 研报.md"
    codex = lambda **item: read(lines({"type": "item.started", "item": item}))["now"]
    assert codex(type="web_search", query="电价") == "在上网查：电价" and codex(type="file_change", changes=[{"path": "D:\\x\\假设.toml"}]) == "在写 假设.toml"
    assert codex(type="command_execution", command="python -m astrareport.report x") == "在生成并检查研报" and codex(type="reasoning") == ""
    agy = {"event": "step_update", "step_update": {"step_type": "tool", "tool_info": {"name": "read_file", "parameters": {"Path": "D:/x/中报.txt"}}}}
    assert read(lines(agy))["now"] == "在读 中报.txt"


def test_read_stops_without_result():
    seen = read(b'half {\n[1]\nboom')
    assert not seen["done"] and seen["tail"] == "boom" and "boom" in reason("gpt", seen) and "没有说明原因" in reason("gpt", read(b""))


def test_quota_tells_the_tightest_limit():
    assert quota([(0.2, 1, True), (0.95, 2, False)]) == (True, "本周还剩 20%") and quota([(0.9, 1, True), (0.03, 2, False)]) == (True, "这几小时还剩 3%")
    ready, text = quota([(1, 5, False), (0, 1798333547, True)])
    assert not ready and text.startswith("额度用完，12 月 ") and text.endswith("恢复")


def test_reviewer_is_another_model():
    state = lambda **ready: [{"id": x, "ready": ready.get(x.replace("-", "_"), False)} for x in models.REVIEWERS]
    assert reviewer("gemini", state(claude=True, gpt=True)) == "claude" and reviewer("claude", state(claude=True, gpt=True)) == "gpt"
    assert reviewer("gemini", state(gemini=True, agy_claude=True)) == "agy-claude"
    assert reviewer("claude", state(claude=True, agy_claude=True, gemini=True)) == "gemini"
    assert reviewer("gpt", state(claude=None, gemini=True)) == "gemini" and reviewer("gpt", state(gpt=True)) == "gpt"
    assert reviewer("gemini", state(claude=True, gpt=True), "gpt") == "gpt" and reviewer("gemini", state(claude=True), "gpt") == "claude"


def test_status_survives_a_missing_program(monkeypatch):
    def missing():
        raise models.ModelError("没有找到")
    def broken():
        raise ValueError("看不懂")
    monkeypatch.setattr(models, "check_claude", missing)
    monkeypatch.setattr(models, "check_gpt", broken)
    monkeypatch.setattr(models, "check_agy", lambda: [(True, "本周还剩 20%"), (False, "额度用完了")])
    assert [(x["id"], x["ready"]) for x in models.status()] == [("claude", False), ("gpt", None), ("gemini", True), ("agy-claude", False)]


def test_status_checks_again_after_one_failure(monkeypatch):
    replies = [ValueError("看不懂"), [(True, "本周还剩 20%"), (True, "本周还剩 9%")]]
    def flaky():
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply
    monkeypatch.setattr(models, "check_claude", lambda: [(True, "已登录")])
    monkeypatch.setattr(models, "check_gpt", lambda: [(True, "本周还剩 5%")])
    monkeypatch.setattr(models, "check_agy", flaky)
    assert [x["ready"] for x in models.status()] == [True] * 4


def test_environment_drops_keys(monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "CLAUDECODE", "CODEX_API_KEY", "GEMINI_API_KEY", "MY_SECRET", "CLAUDE_CONFIG_DIR", "HTTPS_PROXY"):
        monkeypatch.setenv(name, "x")
    env = environment()
    assert not {"ANTHROPIC_API_KEY", "CLAUDECODE", "CODEX_API_KEY", "GEMINI_API_KEY", "MY_SECRET"} & set(env) and {"CLAUDE_CONFIG_DIR", "HTTPS_PROXY"} <= set(env)
