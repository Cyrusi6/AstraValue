"""后台任务的开关：用一个假的 steps.py 走一遍开始、写完、失败、停掉、接着写、换一家和网页重启。"""
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from astrareport import job
from astrareport.company import Company, CompanyError
from astrareport.job import JobError, Jobs
from astrareport.web import create_app

FAKE = r'''
import json, pathlib, sys, time
from astrareport.steps import lock, note
desk = pathlib.Path("data/_任务")
held, mode = lock(desk), pathlib.Path("mode.txt").read_text("utf-8")
info = json.loads((desk / "状态.json").read_text("utf-8"))
note(desk, kind="step", step="写稿")
if mode == "self":
    time.sleep(60)
note(desk, kind="ask", who=info["writer"], write=True)
with (desk / "记录.jsonl").open("ab") as log:
    log.write(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "先看\n正在算估值"}}).encode())
if mode == "slow":
    time.sleep(60)
if mode == "crash":
    print("boom"); sys.exit(3)
note(desk, kind="end", ok=mode == "good", message="中性，拿着" if mode == "good" else "额度用完了")
'''
JIA = Company("600001", "甲")


@pytest.fixture
def jobs(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "fake.py").write_text(FAKE, "utf-8")
    made = Jobs(tmp_path, [sys.executable, "-X", "utf8", "fake.py"])
    yield made
    made.stop()


def run(jobs, mode, action=None, until=("done", "failed", "stopped")):
    (jobs.root / "mode.txt").write_text(mode, "utf-8")
    (action or (lambda: jobs.start(JIA, "gemini")))()
    for _ in range(200):
        state = jobs.state()
        if state["status"] in until and (said(jobs) or state["status"] != "running"):
            return state
        time.sleep(0.1)
    raise AssertionError(state)


def said(jobs):
    return [x["text"] for x in jobs.feed()["items"] if x["kind"] == "say"]


def info(jobs):
    return json.loads(jobs.info_path.read_text("utf-8"))


def test_finished(jobs):
    state = run(jobs, "good")
    assert (state["status"], state["step"], state["who"], state["message"]) == ("done", "写稿", "Gemini", "中性，拿着")
    assert (info(jobs)["folder"], info(jobs)["step"], info(jobs)["again"]) == ("600001-甲", "取数", False)
    jobs.clear()
    assert jobs.state() is None


def test_failed_then_another_model_continues(jobs):
    assert run(jobs, "bad")["message"] == "额度用完了"
    assert run(jobs, "good", lambda: jobs.resume("gpt"))["who"] == "GPT"
    assert (info(jobs)["writer"], info(jobs)["step"], info(jobs)["again"]) == ("gpt", "写稿", True)


def test_crash_shows_last_line_and_keeps_progress(jobs):
    state = run(jobs, "crash")
    assert (state["status"], state["step"], said(jobs)) == ("failed", "写稿", ["先看\n正在算估值"]) and "boom" in state["message"]


def test_one_at_a_time_stop_and_web_restart(jobs):
    state = run(jobs, "slow", until=("running",))
    assert (state["step"], state["who"], said(jobs)) == ("写稿", "Gemini", ["先看\n正在算估值"])
    mark = jobs.feed()["mark"]
    assert jobs.feed(mark) == {"mark": mark, "items": None}  # 没有新内容就不重发
    with pytest.raises(JobError, match="正在写甲"):
        jobs.start(Company("600002", "乙"), "gpt")
    again = Jobs(jobs.root)  # 网页关掉又打开
    assert again.state()["status"] == "running"
    again.stop()
    assert again.state()["status"] == "stopped" and jobs.process.wait(10) is not None


def test_program_working_by_itself_shows_no_model(jobs):
    (jobs.root / "mode.txt").write_text("self", "utf-8")
    jobs.start(JIA, "gemini")
    while not jobs.state()["step"]:
        time.sleep(0.1)
    assert jobs.state()["who"] == "" and jobs.feed()["items"] == [{"kind": "step", "title": "写稿"}]


def test_web_check_a_due_item(jobs):
    folder = jobs.root / "output" / "600001-甲"
    folder.mkdir(parents=True)
    (folder / "摘要.json").write_text(json.dumps({"code": "600001", "name": "甲", "date": "2026-01-02", "price": 80, "buy": 70, "sell": 100,
                                                "watch": [{"date": "2026-04-30", "what": "看年报"}]}), "utf-8")
    live = lambda http, companies: {"600001": {"price": 66.0, "change": 0, "time": "2026-07-01 10:00"}}
    paid = lambda http, items: {"600001": [{"date": "2026-06-30", "cash": 3.5, "extra": 0}]}
    web = TestClient(create_app(jobs.root, live, jobs, payouts=paid), base_url="http://127.0.0.1", headers={"X-AstraReport": "1"})
    (jobs.root / "mode.txt").write_text("slow", "utf-8")
    ask = lambda key: web.post("/api/reports/600001/check", json={"key": key, "writer": "gemini"})
    assert ask("sell").status_code == 404 and ask("2020-01-01").status_code == 404
    started = ask("2026-04-30").json()
    assert (started["kind"], started["steps"], started["status"]) == ("check", ["取数", "核对"], "running")
    assert (info(jobs)["what"], info(jobs)["report"], info(jobs)["key"]) == ("看年报", "2026-01-02", "2026-04-30")
    assert "买入价 66.5 元，卖出价 96.5 元，写稿后的除息已经减掉" in info(jobs)["prices"]
    assert web.get("/api/job/feed").json()["mark"] and "正在核对甲" in ask("buy").json()["detail"]
    web.post("/api/job/stop")
    assert ask("buy").json()["status"] == "running" and "跌到了买入价 66.5 元" in info(jobs)["what"]


def test_web_review_again_and_take_it_back(jobs, monkeypatch):
    folder, data = jobs.root / "output" / "600001-甲", jobs.root / "data" / "600001-甲"
    folder.mkdir(parents=True), data.mkdir(parents=True)
    summary = json.dumps({"code": "600001", "name": "甲", "date": "2026-01-02", "watch": []})
    (folder / "摘要.json").write_text(summary, "utf-8")
    made = []
    monkeypatch.setattr(job, "make", lambda folder, data: made.append(folder) or (folder / "摘要.json").write_text(summary, "utf-8") and (None, [], []))
    web = TestClient(create_app(jobs.root, None, jobs), base_url="http://127.0.0.1", headers={"X-AstraReport": "1"})
    ask = lambda sure=True: web.post("/api/reports/600001/review", json={"writer": "gemini", "sure": sure})
    (jobs.root / "mode.txt").write_text("slow", "utf-8")
    assert "仍用 2026-01-02 的资料和股价，由 Gemini 改稿" in ask(False).json()["confirm"] and web.get("/api/job").json() is None
    assert ask().status_code == 409 and "只能重写" in ask().json()["detail"]  # 没有写稿时的资料
    (data / "pack.json").write_text(json.dumps({"quote": {"date": "2026-02-02"}}), "utf-8")
    assert "只能重写" in ask().json()["detail"]  # 资料换过了
    (data / "pack.json").write_text(json.dumps({"quote": {"date": "2026-01-02"}}), "utf-8")
    assert "缺 研报.md、假设.toml、独立判断.toml" in ask().json()["detail"]
    for name in ("研报.md", "假设.toml", "独立判断.toml"):
        (folder / name).write_text("旧", "utf-8")
    started = ask().json()
    assert (started["kind"], started["steps"], started["status"]) == ("review", ["审稿", "修改", "复核", "定稿"], "running")
    assert (info(jobs)["step"], info(jobs)["date"]) == ("审稿", "2026-01-02") and "正在重审甲" in ask().json()["detail"]
    assert web.post("/api/job/restore").status_code == 409  # 正在审，不能退
    web.post("/api/job/stop")
    (folder / "研报.md").write_text("改到一半", "utf-8"), (folder / "摘要.json").unlink()
    assert web.post("/api/job/restore").json() is None and made == [folder] and (folder / "研报.md").read_text("utf-8") == "旧"
    assert web.post("/api/job/restore").status_code == 409  # 没有在审的，就没有旧稿可退
    ask(), web.post("/api/job/stop")
    assert web.post("/api/job/restore").json() is None and len(made) == 1  # 还没改过，不用重出


def test_nothing_to_resume(jobs):
    with pytest.raises(JobError, match="没有可以接着做"):
        jobs.resume("gpt")


def test_web_choose_writer_confirm_and_guard(jobs):
    def lookup(root: Path, text: str):
        if text == "无":
            raise CompanyError("没有找到 A 股公司：无")
        return JIA
    status = lambda: [{"id": x, "name": x, "ready": True, "text": ""} for x in ("claude", "gpt", "gemini", "agy-claude")]
    app = create_app(jobs.root, None, jobs, lookup, status)
    web = TestClient(app, base_url="http://127.0.0.1", headers={"X-AstraReport": "1"})
    ask = lambda name, writer="gpt", **more: web.post("/api/job", json={"company": name, "writer": writer} | more)
    (jobs.root / "mode.txt").write_text("slow", "utf-8")
    assert [x["id"] for x in web.get("/api/models").json()] == ["claude", "gpt", "gemini"] and web.get("/api/job").json() is None
    assert ask("无").json()["detail"].startswith("没有找到") and ask("甲", "agy-claude").status_code == 422
    assert ask("甲").json()["writer"] == "gpt" and "一次只做一件" in ask("甲").json()["detail"]
    assert web.post("/api/job/stop").json()["status"] == "stopped"
    assert web.post("/api/job/resume").status_code == 422 and web.post("/api/job/resume", json={"writer": "gemini"}).json()["writer"] == "gemini"
    web.post("/api/job/stop")
    assert web.post("/api/job/clear").json() is None and web.post("/api/job/nothing").status_code == 404
    folder = jobs.root / "output" / "600001-甲"
    folder.mkdir(parents=True)
    (folder / "摘要.json").write_text(json.dumps({"code": "600001", "date": "2026-01-02", "watch": []}), "utf-8")
    assert "已经有一份 2026-01-02" in ask("甲").json()["confirm"] and web.get("/api/job").json() is None
    outsider = TestClient(app, base_url="http://127.0.0.1")
    assert outsider.post("/api/job", json={"company": "甲", "writer": "gpt", "rewrite": True}).status_code == 422
