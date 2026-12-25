"""写研报的全过程：用一个假模型走完七步，看谁写谁审、接着写、换一家、复核没过和各种失败。"""
import json
import subprocess
import sys

import fitz
import pytest

from astrareport import models, steps
from astrareport.calc import ReportError
from astrareport.models import Call, ModelError
from astrareport.steps import Work, conclusion, events, sessions, verdict

FAKE = r'''
import json, pathlib, sys
who, write, session, rules = sys.argv[1], sys.argv[2] == "True", sys.argv[3], json.loads(pathlib.Path("rules.json").read_text("utf-8"))
prompt = sys.stdin.buffer.read().decode("utf-8")
with open("asked.jsonl", "a", encoding="utf-8") as f:
    f.write(json.dumps({"who": who, "write": write, "session": session, "prompt": prompt}) + "\n")
out = lambda **e: print(json.dumps(e), flush=True)
out(type="thread.started", thread_id=f"{who}-{write}")
folder = pathlib.Path("output/600001-甲")
if who in rules.get("empty", []):
    out(type="error", message="You've hit your usage limit"); sys.exit(1)
text = "看完了"
if write:
    (folder / "研报.md").write_text("坏" if rules.get("bad", 0) else "好", "utf-8")
    rules["bad"] = max(0, rules.get("bad", 0) - 1)
    (folder / "假设.toml").write_text(prompt, "utf-8")
    text = "【回应】改好了\n【交付】中性，拿着"
elif "prompts/独立判断.md" in prompt or "程序算你那段" in prompt:
    text = "想好了\n```toml\n" + ("坏" if rules.get("bad_judge", 0) else "好") + "\n```"
    rules["bad_judge"] = max(0, rules.get("bad_judge", 0) - 1)
elif "核对.md" in prompt:
    text = rules["answer"]
elif "复核" in prompt:
    text = "看过了\n" + rules.get("verdict", "还要改：没有\n分歧：没有")
pathlib.Path("rules.json").write_text(json.dumps(rules), "utf-8")
out(type="item.completed", item={"type": "agent_message", "text": text})
out(type="turn.completed")
'''


@pytest.fixture
def work(tmp_path, monkeypatch):
    git = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)
    git("init"), git("config", "user.name", "t"), git("config", "user.email", "t@example.com")
    (tmp_path / "fake.py").write_text(FAKE, "utf-8")
    (tmp_path / "data" / "_任务").mkdir(parents=True)

    def make(folder, data, pdf=True):
        problems = ["缺图"] if (folder / "研报.md").read_text("utf-8") == "坏" else []
        if pdf and not problems:
            with fitz.open() as doc:
                doc.new_page()
                doc.save(folder / "甲研报.pdf")
            (folder / "摘要.json").write_text(json.dumps({"rating": "中性", "date": "2026-01-02"}), "utf-8")
        return folder / "甲研报.html", problems, []
    def read_second(path, data):
        if path.read_text("utf-8").strip() == "坏":
            raise ReportError("low 算不出来")
        return {"why": "太贵"}, {}
    monkeypatch.setattr(steps, "make", make)
    monkeypatch.setattr(steps.steady, "read_second", read_second)
    monkeypatch.setattr(steps.steady, "compare", lambda *a: [["评级", "中性", "偏空"]])
    monkeypatch.setattr(steps, "load", lambda *a: ({"conclusion": {}}, {}, {"quote": {"price": 80}}))
    monkeypatch.setattr(steps, "build_pack", lambda code, data: None)
    monkeypatch.setattr(models, "status", lambda: [{"id": x, "ready": True} for x in models.REVIEWERS])
    monkeypatch.setattr(models, "call", lambda who, prompt, place, session=None: go.places.append(place) or Call([sys.executable, "-X", "utf8", "fake.py", who, str(place.write), session or ""], place.root, prompt))

    def go(step="取数", writer="gemini", again=False, more=None, **rules):
        (tmp_path / "rules.json").write_text(json.dumps(rules), "utf-8")
        if not again:
            (tmp_path / "data/_任务/记录.jsonl").write_bytes(b"")
            (tmp_path / "asked.jsonl").write_text("", "utf-8")
        return Work(tmp_path, {"code": "600001", "name": "甲", "folder": "600001-甲", "writer": writer, "step": step, "again": again, "kind": "write"} | (more or {})).run()
    go.root, go.places = tmp_path, []
    go.asked = lambda: [json.loads(x) for x in (tmp_path / "asked.jsonl").read_text("utf-8").splitlines()]
    go.log = lambda: (tmp_path / "data/_任务/记录.jsonl").read_bytes()
    go.commits = lambda: subprocess.run(["git", "log", "--format=%s|%b"], cwd=tmp_path, capture_output=True, encoding="utf-8").stdout.strip()
    return go


def test_whole_way(work):
    message = work()
    assert message == "中性，拿着\n\nGemini 写稿，Claude 审稿。双方对评级没有分歧。"
    assert [(x["who"], x["write"], x["session"]) for x in work.asked()] == [
        ("claude", False, ""), ("gemini", True, ""), ("claude", False, "claude-False"), ("gemini", True, "gemini-True"), ("claude", False, "claude-False")]
    assert [e["step"] for e in events(work.log()) if e["kind"] == "step"] == steps.STEPS
    assert work.commits() == "甲研报：中性（2026-01-02 股价）|Gemini 写稿，Claude 审稿"
    assert (work.root / "data/_任务/审稿意见.md").read_text("utf-8") == "看完了" and (work.root / "data/_任务/成品/第01页.png").exists()
    first = work.asked()[1]["prompt"]
    assert "写甲（600001）的研报" in first and "--no-pdf" in first and "{" not in first and "旧稿" not in first
    assert "--no-pdf" not in work.asked()[2]["prompt"] and "只读" in work.asked()[2]["prompt"]


def test_independent_view_comes_first_and_stays_hidden(work):
    work()
    judge, write, review, fix, _ = work.asked()
    assert "prompts/独立判断.md" in judge["prompt"] and "独立判断" not in write["prompt"]
    assert all("- 评级：中性；偏空\n- 独立判断的理由：太贵" in x["prompt"] for x in (review, fix))
    out, kept = work.root / "output", work.root / "data" / "_审稿"
    assert [(p.folder, p.hidden) for p in work.places[:3]] == [(kept, out), (out / "600001-甲", kept), (kept, None)]
    assert (out / "600001-甲" / "独立判断.toml").read_text("utf-8").strip() == "好"


def test_independent_view_that_cannot_be_computed_goes_back(work):
    work(bad_judge=2)
    assert "low 算不出来" in work.asked()[1]["prompt"] and [x["who"] for x in work.asked()[:4]] == ["claude"] * 3 + ["gemini"]
    with pytest.raises(ModelError, match="独立判断没做成.*low 算不出来"):
        work(bad_judge=3)


REVIEW = {"kind": "review", "date": "2026-01-02"}


def test_review_again_starts_from_the_review(work, monkeypatch):
    work()
    (work.root / "data/_审稿/600001-甲.toml").write_text("别的", "utf-8")  # 以研报文件夹里存过的那份独立判断为准
    fetched = []
    monkeypatch.setattr(steps, "build_pack", lambda code, data: fetched.append(code))
    message = work("审稿", "gpt", more=REVIEW)
    assert [(x["who"], x["write"], x["session"]) for x in work.asked()] == [("claude", False, ""), ("gpt", True, ""), ("claude", False, "claude-False")]
    assert [e["step"] for e in events(work.log()) if e["kind"] == "step"] == ["审稿", "修改", "复核", "定稿"] and not fetched
    review, fix, _ = (x["prompt"] for x in work.asked())
    assert "这次是重审" in review and "资料和股价以 2026-01-02 为准" in review and "你接手的是" in fix and "{" not in review + fix
    assert message == "中性，拿着\n\nGPT 改稿，Claude 审稿。双方对评级没有分歧。"
    assert work.commits().splitlines()[0] == "甲研报重审：中性（2026-01-02 股价）|GPT 改稿，Claude 审稿"
    assert (work.root / "output/600001-甲/独立判断.toml").read_text("utf-8").strip() == "好"


def test_review_again_avoids_the_author(work, monkeypatch):
    work("取数", "claude")  # 原稿 Claude 写
    monkeypatch.setattr(models, "status", lambda: [{"id": x, "ready": x == "agy-claude"} for x in models.REVIEWERS])
    assert "Antigravity 里的 Claude 审稿（原稿也是 Claude 写的，因为当时别家都用不了）。" in work("审稿", "gemini", more=REVIEW)
    monkeypatch.setattr(models, "status", lambda: [{"id": x, "ready": True} for x in models.REVIEWERS])
    work("审稿", "claude", more=REVIEW)  # 上一次是 Gemini 改的，这次就不找它审
    assert work.asked()[0]["who"] == "gpt"


def test_rewrite_ignores_old_draft(work):
    work()
    work()
    assert "旧稿" in work.asked()[1]["prompt"]


def test_rewrite_settles_with_the_last_final_report(work, monkeypatch):
    kept = []

    def keep(folder):  # 真的 keep 在 test_previous.py 里测
        kept.append((folder / "研报.md").read_text("utf-8"))
        (folder / "上一稿.json").write_text("{}", "utf-8")
    monkeypatch.setattr(steps.previous, "keep", keep)
    monkeypatch.setattr(steps.previous, "FILE", "上一稿.json")
    folder = work.root / "output" / "600001-甲"
    folder.mkdir(parents=True)
    for name in ("研报.md", "假设.toml", "独立判断.toml"):
        (folder / name).write_text("旧", "utf-8")
    subprocess.run(["git", "add", "output"], cwd=work.root), subprocess.run(["git", "commit", "-qm", "旧稿"], cwd=work.root)
    with pytest.raises(ModelError):
        work(empty=["gemini"])
    assert kept == ["旧"] and "重写时先对账" in work.asked()[1]["prompt"]
    work("写稿", "gpt", again=True)
    assert "重写时先对账" in work.asked()[2]["prompt"] and "刚才中断过" in work.asked()[2]["prompt"]
    assert "上一稿.json" in subprocess.run(["git", "-c", "core.quotepath=false", "show", "--name-only", "--format="], cwd=work.root, capture_output=True, encoding="utf-8").stdout
    (folder / "研报.md").write_text("写了一半", "utf-8")
    work()
    assert kept == ["旧"]  # 没定稿的不算上一稿


def test_failed_check_goes_back_once(work):
    work(bad=1)
    assert "缺图" in work.asked()[2]["prompt"] and work.asked()[2]["session"] == "gemini-True"
    with pytest.raises(ModelError, match="没有通过检查：缺图"):
        work(bad=2)


def test_recheck_sends_it_back_and_reports_dissent(work):
    message = work(verdict="还要改：第 5 节的税率还是错的\n分歧：长期增速偏高")
    assert "第 5 节的税率还是错的" in work.asked()[-1]["prompt"] and work.asked()[-1]["write"] and len(work.asked()) == 6
    assert message.endswith("审稿方仍有不同看法：长期增速偏高")


def test_out_of_quota_then_another_model_goes_on(work):
    with pytest.raises(ModelError, match="Gemini 的额度用完了"):
        work(empty=["gemini"])
    assert work("写稿", "gpt", again=True).endswith("GPT 写稿，Claude 审稿。双方对评级没有分歧。")
    asked = work.asked()[2]
    assert asked["who"] == "gpt" and asked["session"] == "" and "刚才中断过" in asked["prompt"]


def test_reviewer_out_of_quota_is_replaced(work, monkeypatch):
    work()
    monkeypatch.setattr(models, "status", lambda: [{"id": x, "ready": x != "claude"} for x in models.REVIEWERS])
    work("复核", again=True)
    assert work.asked()[-1]["who"] == "gpt"


def test_reviewer_out_of_quota_midway_says_who_comes_next(work, monkeypatch):
    left = lambda *ready: lambda: [{"id": x, "ready": x in ready, "text": "额度用完，14:59 恢复"} for x in models.REVIEWERS]
    for ready, told in (("gemini",), "会由写稿的 Gemini 另开一份自己审"), (("gemini", "gpt"), "会换成 GPT 来审"):
        ways = iter([left("claude", "gemini"), left(*ready)])  # 挑的时候 Claude 还能用，做到一半用完了
        monkeypatch.setattr(models, "status", lambda: next(ways)())
        with pytest.raises(ModelError, match="Claude 的额度用完了。独立判断和审稿归它做：额度用完，14:59 恢复") as stopped:
            work("独立判断", empty=["claude"])
        assert told in str(stopped.value) and "换一家" not in str(stopped.value)


def test_check_records_the_answer_without_touching_old_data(work, monkeypatch):
    fetched = []
    monkeypatch.setattr(steps, "build_pack", lambda code, data: fetched.append(data))
    folder = work.root / "output" / "600001-甲"
    folder.mkdir(parents=True)
    (work.root / "rules.json").write_text(json.dumps({"answer": "发电 2,900 亿，高于门槛。\n\n**结果：不用改**\n怎么做：持有的不动，没买的等\n要重写：否"}), "utf-8")
    (work.root / "data/_任务/记录.jsonl").write_bytes(b"")
    message = Work(work.root, {"kind": "check", "code": "600001", "name": "甲", "folder": "600001-甲", "writer": "gpt", "step": "取数", "again": False,
                               "report": "2026-01-02", "key": "2026-04-30", "what": "看年报", "prices": "现价 80 元"}).check()
    assert fetched == [work.root / "data" / "_核对"] and message.startswith("发电 2,900 亿") and "结果：不用改" in message and "重写" not in message
    asked = work.asked()[0]
    assert (asked["who"], asked["write"]) == ("gpt", False) and "看年报" in asked["prompt"] and "现价 80 元" in asked["prompt"] and "{" not in asked["prompt"]
    saved = json.loads((folder / "核对.json").read_text("utf-8"))[0]
    assert (saved["report"], saved["key"], saved["by"], saved["result"], saved["action"]) == ("2026-01-02", "2026-04-30", "GPT", "不用改", "持有的不动，没买的等")


def test_conclusion():
    found = conclusion("利润没达标。\n结果：要改主意。\n怎么做：卖三分之一。\n要重写：是，条件失效了")
    assert found == {"result": "要改主意", "action": "卖三分之一", "rewrite": True, "text": "利润没达标。"}
    loose = conclusion("说不清")
    assert (loose["result"], loose["rewrite"], loose["text"]) == ("还不能判断", False, "说不清")


def test_only_three_files_are_committed(work):
    (work.root / "别的.txt").write_text("x", "utf-8")
    subprocess.run(["git", "add", "别的.txt"], cwd=work.root, check=True)
    work()
    names = subprocess.run(["git", "-c", "core.quotepath=off", "show", "--name-only", "--format="], cwd=work.root, capture_output=True, encoding="utf-8").stdout.split()
    assert sorted(names) == ["output/600001-甲/假设.toml", "output/600001-甲/独立判断.toml", "output/600001-甲/研报.md"]


def test_verdict():
    assert verdict("还要改：没有\n分歧：没有。") == ("", "") and verdict("**还要改：** 无\n**分歧：** 增速偏高") == ("", "增速偏高")
    assert verdict("还要改：没有写清税率") == ("没有写清税率", "") and verdict("税率不对") == ("税率不对", "")


def test_sessions_keep_the_latest_of_each(tmp_path):
    raw = b""
    for who, write, thread in (("gpt", True, "a"), ("gpt", False, "b"), ("gpt", True, "c")):
        raw += json.dumps({"astrareport": 1, "kind": "ask", "who": who, "write": write}).encode() + b"\n" + json.dumps({"type": "thread.started", "thread_id": thread}).encode() + b"\n"
    assert sessions(raw) == {("gpt", True): "c", ("gpt", False): "b"}
