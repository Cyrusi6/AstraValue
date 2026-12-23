"""后台任务：用一个假的 Claude Code 走一遍启动、进度、写完、失败、停止、接着写和网页重启。"""
import json
import subprocess
import sys
import time

import pytest
from fastapi.testclient import TestClient

from astrareport import job
from astrareport.company import Company, CompanyError
from astrareport.job import JobError, Jobs, read_log, reason
from astrareport.web import create_app

FAKE = r'''
import json, pathlib, subprocess, sys, time
sys.stdout.reconfigure(encoding="utf-8")
prompt = sys.stdin.buffer.read().decode("utf-8")
out = lambda **e: print(json.dumps(e, ensure_ascii=False), flush=True)
say = lambda text, parent=None: out(type="assistant", parent_tool_use_id=parent, message={"content": [{"type": "text", "text": text}]})
pathlib.Path("args.json").write_text(json.dumps({"args": sys.argv[1:], "prompt": prompt}), "utf-8")
out(type="system", subtype="init", session_id="s-1")
mode = pathlib.Path("mode.txt").read_text("utf-8")
if mode == "login":
    out(type="result", subtype="success", is_error=True, result="Failed to authenticate: run `claude auth login`"); sys.exit(1)
if mode == "crash":
    say("【进度】写稿"); print("boom"); sys.exit(3)
say("【进度】取数\n正在取数")
if mode == "slow":
    time.sleep(60)
say("【进度】审稿", parent="t1")
folder = pathlib.Path("output/600001-甲"); folder.mkdir(parents=True, exist_ok=True)
for name in ("研报.md", "假设.toml"):
    (folder / name).write_text(mode, "utf-8")
(folder / "摘要.json").write_text("{}", "utf-8")
if mode == "good":
    subprocess.run(["git", "add", "output"], check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x"], check=True)
say("【进度】定稿")
out(type="result", subtype="success", is_error=False, result="中性，拿着")
'''
JIA = Company("600001", "甲")


@pytest.fixture
def jobs(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "fake.py").write_text(FAKE, "utf-8")
    made = Jobs(tmp_path, [sys.executable, str(tmp_path / "fake.py")])
    yield made
    made.stop()


def run(jobs, mode, action=None, until=("done", "failed", "stopped")):
    (jobs.root / "mode.txt").write_text(mode, "utf-8")
    (action or (lambda: jobs.start(JIA)))()
    for _ in range(200):
        state = jobs.state()
        if state["status"] in until and (state["step"] or state["status"] != "running"):
            return state
        time.sleep(0.1)
    raise AssertionError(state)


def test_finished_report(jobs):
    state = run(jobs, "good")
    assert (state["status"], state["step"], state["message"]) == ("done", "定稿", "中性，拿着")
    sent = json.loads((jobs.root / "args.json").read_text("utf-8"))
    assert "写甲（600001）的研报" in sent["prompt"] and "600001-甲" in sent["prompt"] and "dontAsk" in sent["args"]
    assert "Edit(output/**)" in sent["args"] and "Bash" not in sent["args"] and "--resume" not in sent["args"]
    jobs.clear()
    assert jobs.state() is None


def test_saying_done_is_not_enough(jobs):
    state = run(jobs, "uncommitted")
    assert state["status"] == "failed" and "没有通过检查并定稿" in state["message"] and "中性，拿着" in state["message"]


def test_login_failure_then_starts_over(jobs):
    assert "claude auth login" in run(jobs, "login")["message"]
    assert run(jobs, "good", jobs.resume)["status"] == "done"
    assert "--resume" not in json.loads((jobs.root / "args.json").read_text("utf-8"))["args"]


def test_crash_then_continues_same_session(jobs):
    state = run(jobs, "crash")
    assert state["status"] == "failed" and state["step"] == "写稿" and "boom" in state["message"]
    assert run(jobs, "good", jobs.resume)["status"] == "done"
    sent = json.loads((jobs.root / "args.json").read_text("utf-8"))
    assert sent["args"][-2:] == ["--resume", "s-1"] and "600001-甲" in sent["prompt"]


def test_one_at_a_time_stop_and_web_restart(jobs):
    state = run(jobs, "slow", until=("running",))
    assert (state["step"], state["note"]) == ("取数", "正在取数")
    with pytest.raises(JobError, match="正在写甲"):
        jobs.start(Company("600002", "乙"))
    again = Jobs(jobs.root)  # 网页关掉又打开
    assert again.state()["status"] == "running"
    again.stop()
    assert again.state()["status"] == "stopped" and jobs.process.wait(10) is not None


def test_only_latest_result_counts():
    first = b'{"type":"result","is_error":true,"result":"x"}\n'
    assert read_log(first)["result"]["result"] == "x" and read_log(first, len(first))["result"] is None
    assert read_log(b'half {\n[1]\n')["tail"] == "[1]"


def test_reasons():
    assert "额度" not in reason({"is_error": True, "result": "usage limit reached"}, "") and "usage limit" in reason({"is_error": True, "result": "usage limit reached"}, "")
    assert "它的说明：缺 401 报表" in reason({"is_error": False, "result": "缺 401 报表"}, "")


def test_environment_drops_keys(monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "CLAUDECODE", "CODEX_API_KEY", "CLAUDE_CONFIG_DIR", "HTTPS_PROXY"):
        monkeypatch.setenv(name, "x")
    env = job.environment()
    assert not {"ANTHROPIC_API_KEY", "CLAUDECODE", "CODEX_API_KEY"} & set(env) and {"CLAUDE_CONFIG_DIR", "HTTPS_PROXY"} <= set(env)


def test_web_start_confirm_and_guard(jobs):
    def lookup(root, text):
        if text == "无":
            raise CompanyError("没有找到 A 股公司：无")
        return JIA
    web = TestClient(create_app(jobs.root, None, jobs, lookup), base_url="http://127.0.0.1", headers={"X-AstraReport": "1"})
    (jobs.root / "mode.txt").write_text("slow", "utf-8")
    assert web.get("/api/job").json() is None
    assert web.post("/api/job", json={"company": "无"}).json()["detail"].startswith("没有找到")
    assert web.post("/api/job", json={"company": "甲"}).json()["status"] == "running"
    assert "一次只写一家" in web.post("/api/job", json={"company": "甲"}).json()["detail"]
    assert web.post("/api/job/stop").json()["status"] == "stopped"
    assert web.post("/api/job/clear").json() is None and web.post("/api/job/nothing").status_code == 404
    folder = jobs.root / "output" / "600001-甲"
    folder.mkdir(parents=True)
    (folder / "摘要.json").write_text(json.dumps({"code": "600001", "date": "2026-01-02", "watch": []}), "utf-8")
    assert "已经有一份 2026-01-02" in web.post("/api/job", json={"company": "甲"}).json()["confirm"] and web.get("/api/job").json() is None
    outsider = TestClient(create_app(jobs.root, None, jobs, lookup), base_url="http://127.0.0.1")
    assert outsider.post("/api/job", json={"company": "甲", "rewrite": True}).status_code == 422
