"""写一份研报、重审一份、或者核对一件到期的事的完整过程：python -m astrareport.steps，由 job.py 在后台启动。

顺序和 prompts/流程.md 一样。独立判断、写稿、审稿、修改、复核交给模型，取数、检查、出成品、提交由程序做。
走到哪、谁在做、结果如何，都一行行写进 data/_任务/记录.jsonl，模型的原始输出也在里面。
"""
from __future__ import annotations

import json
import msvcrt
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import fitz

from . import feed, models, previous, shelf, steady
from .calc import load
from .models import ModelError, Place
from .pack import build_pack
from .report import make

STEPS = ["取数", "独立判断", "写稿", "审稿", "修改", "复核", "定稿"]
KINDS = {"write": STEPS, "review": STEPS[STEPS.index("审稿"):], "check": ["取数", "核对"]}  # 三种任务各走哪几步
RULES = """你在后台运行，没有人能回答问题，也没有人能批准权限。你只做这一步，别的步骤由程序和别的模型做：不要自己去取数、请人审稿、出 PDF 或提交 Git。
你做事的过程会实时显示给用户看。每做一小段，先用一两句简体中文说清刚才发现了什么、接着要看什么，再继续；思考也用简体中文。
项目根目录是 {root}，下面的路径都从那里算起，读文件用完整路径。被拒绝的操作不要重试。"""
WRITE_RULES = """能改的只有 output/{folder}/ 里的文件。不写临时脚本；要算的数都写进 假设.toml 由程序算。
生成并检查只用这一条命令，不加管道和重定向：
python -m astrareport.report "{root}/output/{folder}" --data "{root}/data" --no-pdf"""
WRITE = """按 prompts/流程.md 的“写稿”这一步，写{name}（{code}）的研报，直到上面那条命令没有“要改”。资料已经取好，在 data/{folder}/；pack.json 里 checks 没通过的要查清原因，gaps 里影响判断的上网补。"""
OLD_DRAFT = "文件夹里的旧稿是以前写的，按新资料重写，不要照抄。"
SETTLE = """这家公司以前写过，上一稿的正文和假设还在 output/{folder}/，当时的结论和每条假设记在里面的 上一稿.json。
先按 prompts/写研报.md 的“重写时先对账”这一节做，再按新资料重写，不要照抄。"""
AGAIN = "这一步刚才中断过。先看 output/{folder} 里已经做到哪，从那里接着做。"
JUDGE = """按 prompts/独立判断.md 对{name}（{code}）单独做一次判断，资料在 data/{folder}/。只读，不改任何文件，不看 output/。"""
REDO = """程序算你那段 toml 时出错了：{problem}
改好以后，最后一条消息重新给出完整的 toml 代码块。"""
REVIEW = """你没有参与写稿。按 prompts/审稿.md 完整审一遍 output/{folder}/ 这份研报。只读，不改任何文件。
动笔前单独做的判断在 output/{folder}/独立判断.toml，和这份研报的差别是（左边研报，右边独立判断）：
{compare}
最后一条消息就是完整的审稿意见。"""
REVIEW_AGAIN = """这份研报早就定稿了，这次是重审。资料和股价以 {date} 为准，不因为它旧就算错。之后出的新消息单独列在最后；大到会改变结论的，写明“建议重写”。"""
TAKE_OVER = """你接手的是一份以前写好的研报，要按这次的审稿意见改。先读 prompts/写研报.md 和 output/{folder}/ 里的 研报.md、假设.toml，再动手。
资料和股价仍以 {date} 为准，不换成新的。意见没提到的地方，不影响结论就不要动。
【交付】先用一句话说评级和买卖价变了没有、为什么；审稿意见里有“建议重写”的，也要告诉用户。"""
FIX = """按 prompts/流程.md 的“修改”这一步，处理 data/_任务/审稿意见.md 里的意见，改到上面那条命令没有“要改”。
动笔前另有一家单独做过判断，在 output/{folder}/独立判断.toml，不要改它。和你的差别是（左边研报，右边独立判断）：
{compare}
程序会把这些排在研报结论后面，正文不用再写。差得多的，想清楚谁的假设更站得住，不必为了一致去改。"""
RECHECK = """按 prompts/流程.md 的“复核”这一步，看 output/{folder}/ 改得对不对。只读，不改任何文件。
审稿意见在 data/_任务/审稿意见.md，写稿方的回应在 data/_任务/修改说明.md。
再看一遍 data/_任务/成品/ 里的图片，那是 PDF 的每一页：图能不能显示，表有没有错位，结论页不看正文能不能照着做。
最后两行固定这样写，每行一句话：
还要改：没有（或者写清要改什么）
分歧：没有（或者写你仍不同意评级的关键原因）"""
LAST = "复核的人说还有没改对的：\n{left}\n\n改掉，直到上面那条命令没有“要改”。"
CHECK = """按 prompts/核对.md 核对{name}（{code}）的一件事。只读，不改任何文件。
研报在 output/{folder}/，写稿时的资料在 data/{folder}/，刚取的新资料在 data/_核对/{folder}/。今天是 {today}。
要核对的事：{what}
{prices}"""
PROBLEMS = "程序检查还没通过：\n{problems}\n\n改掉，直到上面那条命令没有“要改”。"
DELIVER = """最后一条消息分两部分，每部分前面单独一行写标记：
【回应】每条“必须改”是怎么改的；不成立的写明证据。
【交付】给用户看的说明，按 prompts/流程.md 的“交付”这一步写。会原样显示在网页上：不超过 300 字，用短段落，不用表格和 Markdown 符号，不写是谁审的。"""


class Work:
    def __init__(self, root: Path, info: dict):
        self.root, self.info = root, info
        self.folder, self.desk = root / "output" / info["folder"], root / "data" / "_任务"
        self.second = root / "data" / "_审稿" / f"{info['folder']}.toml"  # 独立判断先放这里，写稿的看不到；只读的模型也在这个文件夹里启动
        self.words = info | {"root": root.as_posix()}

    def run(self) -> str:
        """从 info["step"] 那一步开始往下走，返回给用户看的交付说明。"""
        writer, steps, review = self.info["writer"], KINDS[self.info["kind"]], self.info["kind"] == "review"
        begin, author = steps.index(self.info["step"]), shelf.author(self.root, self.folder) if review else ""
        old = self.folder.exists() and any(self.folder.iterdir())
        self.folder.mkdir(parents=True, exist_ok=True)
        for step in steps[begin:]:
            note(self.desk, kind="step", step=step)
            again = AGAIN if step == steps[begin] and self.info["again"] else ""
            if step == "取数":
                build_pack(self.info["code"], self.root / "data")
                if not shelf.is_draft(self.root, self.folder):  # 没定稿的不算上一稿，用以前记下的
                    previous.keep(self.folder)
            elif step == "独立判断":
                self.judge(models.reviewer(writer, models.status()))
            elif step == "写稿":
                settle = SETTLE if (self.folder / previous.FILE).exists() else OLD_DRAFT if old and not again else ""
                self.ask(writer, True, WRITE, settle, again, hide=self.second.parent)  # 定稿前不让它看到独立判断
                self.pass_check(writer, hide=self.second.parent)
            elif step == "审稿":
                if review:
                    self.second.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(self.folder / steady.SECOND, self.second)  # 独立判断沿用原来那份
                reviewer = models.reviewer(writer, models.status(), self.last_reviewer(), author)  # 先找做独立判断的那家
                self.save("审稿意见.md", self.ask(reviewer, False, REVIEW, REVIEW_AGAIN if review else "", compare=self.compare()))
            elif step == "修改":
                self.save("修改说明.md", self.ask(writer, True, TAKE_OVER if review else "", FIX, again, DELIVER, compare=self.compare()))
                self.pass_check(writer)
            elif step == "复核":
                self.publish()
                reply = self.ask(models.reviewer(writer, models.status(), self.last_reviewer(), author), False, RECHECK)
                left, dissent = verdict(reply)
                if left:
                    self.save("修改说明.md", self.ask(writer, True, LAST, DELIVER, left=left))
                    self.pass_check(writer)
                self.save("分歧.md", dissent)
            else:
                rating = self.publish()
                self.commit(rating)
        said = (self.desk / "修改说明.md").read_text("utf-8").split("【交付】")[-1].strip()
        dissent = (self.desk / "分歧.md").read_text("utf-8")
        who = self.last_reviewer()
        why = ("（另开一份，因为当时别家都用不了）" if who == writer else f"（原稿也是 {author} 写的，因为当时别家都用不了）" if author and author in models.NAMES[who] else "")
        return f"{said}\n\n{models.NAMES[writer]} {'改稿' if review else '写稿'}，{models.NAMES[who]} 审稿{why}。" + (f"审稿方仍有不同看法：{dissent}" if dissent else "双方对评级没有分歧。")

    def judge(self, who: str) -> None:
        """动笔前请审稿的那家单独判断一次。程序算得出来才算数，算不出就让它改，最多改两次。"""
        (self.folder / steady.SECOND).unlink(missing_ok=True)  # 旧稿带的
        reply = self.ask(who, False, JUDGE, fresh=True, hide=self.root / "output")
        for chance in (2, 1, 0):
            try:
                self.second.write_text(steady.take(reply), "utf-8")
                steady.read_second(self.second, self.root / "data" / self.info["folder"])
                return
            except (ValueError, LookupError, TypeError) as exc:
                problem = f"{type(exc).__name__}：{exc}"
            if not chance:
                raise ModelError("独立判断没做成，程序算不出来：" + problem[:600])
            reply = self.ask(who, False, REDO, hide=self.root / "output", problem=problem)

    def compare(self) -> str:
        """把独立判断放进研报文件夹，返回两边的差别。每次都重新放，免得被写稿的模型改动。"""
        data = self.root / "data" / self.info["folder"]
        shutil.copyfile(self.second, self.folder / steady.SECOND)
        spec, numbers, pack = load(self.folder / "假设.toml", data)
        second = steady.read_second(self.second, data)
        rows = steady.compare(spec["conclusion"], numbers, second, pack["quote"]["price"])
        return "\n".join(f"- {name}：{ours}；{theirs}" for name, ours, theirs in rows) + f"\n- 独立判断的理由：{second[0]['why']}"

    def check(self) -> str:
        """核对一件到了日子、到了价位的事或者一条新公告：取新资料，请选定的模型对照研报写好的条件，把结果记进这份研报的 核对.json。"""
        note(self.desk, kind="step", step="取数")
        build_pack(self.info["code"], self.root / "data" / "_核对")  # 单独放：写稿时的资料一动，旧研报的数字就对不上了
        note(self.desk, kind="step", step="核对")
        today = date.today().isoformat()
        found = conclusion(self.ask(self.info["writer"], False, CHECK, fresh=True, today=today))
        shelf.record(self.folder, self.info["report"], self.info["key"], day=today, by=models.NAMES[self.info["writer"]], **found)
        return f"{found['text']}\n\n结果：{found['result']}\n怎么做：{found['action']}" + ("\n建议重写这份研报。" if found["rewrite"] else "")

    def ask(self, who: str, write: bool, *parts: str, fresh: bool = False, hide: Path | None = None, **more: str) -> str:
        """请一家模型做一件事，返回它最后说的话。同一家在这份研报里说过话，就接着那次说；fresh 表示要一个没有记忆的，hide 是这次不许看的文件夹。"""
        prompt = "\n\n".join(p for p in (RULES, WRITE_RULES if write else "", *parts) if p)
        for key, value in (self.words | more).items():
            prompt = prompt.replace("{" + key + "}", str(value))
        session = None if fresh else sessions(self.log()).get((who, write))
        place = Place(self.root, self.folder if write else self.second.parent, write, hide)
        place.folder.mkdir(parents=True, exist_ok=True)
        call = models.call(who, prompt, place, session)
        note(self.desk, kind="ask", who=who, write=write)
        with (self.desk / "记录.jsonl").open("ab") as log:
            start = log.tell()
            subprocess.run(call.args, cwd=call.cwd, env=models.environment(), stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW,
                           **({"input": call.prompt.encode("utf-8")} if call.prompt is not None else {"stdin": subprocess.DEVNULL}))
        seen = feed.read(self.log()[start:])
        if not seen["done"]:
            raise ModelError(models.reason(who, seen) if who == self.info["writer"] else models.reason(who, seen, self.next_reviewer(who)))
        return seen["said"]

    def next_reviewer(self, who: str) -> str:
        """审稿的那家额度用完了，用户换写稿的没有用。说清等到什么时候，以及现在就接着做会换成谁来审。"""
        found, writer = models.status(), self.info["writer"]
        when = next((x.get("text") for x in found if x["id"] == who), "")
        now = models.reviewer(writer, found, who, shelf.author(self.root, self.folder) if self.info["kind"] == "review" else "")
        swap = "" if now == who else f"现在就点，别家都用不了，会由写稿的 {models.NAMES[now]} 另开一份自己审，挑错会差一些。" if now == writer else f"现在就点，会换成 {models.NAMES[now]} 来审。"
        return "独立判断和审稿归它做" + (f"：{when}" if when else "") + "。等恢复后再点“接着做”，还由它审。" + swap

    def pass_check(self, writer: str, hide: Path | None = None) -> None:
        """模型说写完不算数，程序再查一遍；没过就让它再改一次。"""
        for last in (False, True):
            try:
                problems = make(self.folder, self.root / "data", pdf=False)[1]
            except (ValueError, LookupError, TypeError, OSError) as exc:  # 假设文件写坏了也会到这里
                problems = [f"{type(exc).__name__}：{exc}"]
            if not problems:
                return
            if last:
                raise ModelError("研报没有通过检查：" + "；".join(problems)[:600])
            self.ask(writer, True, PROBLEMS, hide=hide, problems="\n".join(problems))

    def publish(self) -> str:
        """出网页和 PDF，再把每一页存成图片给复核的人看。返回评级。"""
        self.compare()
        page, problems, _ = make(self.folder, self.root / "data")
        if problems:
            raise ModelError("研报没有通过检查：" + "；".join(problems)[:600])
        shots = self.desk / "成品"
        shots.mkdir(exist_ok=True)
        for old in shots.glob("*.png"):
            old.unlink()
        with fitz.open(page.with_suffix(".pdf")) as pdf:
            for i, sheet in enumerate(pdf, 1):
                sheet.get_pixmap(dpi=80).save(shots / f"第{i:02}页.png")
        summary = json.loads((self.folder / "摘要.json").read_text("utf-8"))
        return f"{summary['rating']}（{summary['date']} 股价）"

    def commit(self, rating: str) -> None:
        """只提交正文、假设、独立判断和上一稿的要点，不推送。"""
        files = [str(self.folder / name) for name in (*shelf.SOURCES, previous.FILE) if (self.folder / name).exists()]
        self.git("add", "--", *files)
        if self.git("status", "--porcelain", "--", *files).strip():
            what, did = ("研报重审", "改稿") if self.info["kind"] == "review" else ("研报", "写稿")
            by = f"{models.NAMES[self.info['writer']]} {did}，{models.NAMES[self.last_reviewer()]} 审稿"
            self.git("commit", "-m", f"{self.info['name']}{what}：{rating}", "-m", by, "--", *files)

    def git(self, *args: str) -> str:
        done = subprocess.run(["git", *args], cwd=self.root, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if done.returncode:
            raise ModelError("研报写好了，但没能存进 Git：" + done.stderr.decode("utf-8", "replace").strip()[-300:])
        return done.stdout.decode("utf-8", "replace")

    def last_reviewer(self) -> str | None:
        return next((e["who"] for e in reversed(events(self.log())) if e["kind"] == "ask" and not e["write"]), None)

    def save(self, name: str, text: str) -> None:
        (self.desk / name).write_text(text, "utf-8")

    def log(self) -> bytes:
        return (self.desk / "记录.jsonl").read_bytes()


def note(desk: Path, **event) -> None:
    """程序自己记的一行，带 kind，和模型的输出区分开。"""
    with (desk / "记录.jsonl").open("ab") as log:
        log.write(b"\n" + json.dumps({"astrareport": 1} | event, ensure_ascii=False).encode() + b"\n")


def events(raw: bytes) -> list[dict]:
    """读出程序自己记的那些行；at 是这一行结束的位置，后面跟着的就是模型的输出。"""
    found, at = [], 0
    for line in raw.splitlines(keepends=True):
        at += len(line)
        if line.startswith(b'{"astrareport"'):
            found.append(json.loads(line) | {"at": at})
    return found


def timeline(raw: bytes) -> list[dict]:
    """整个过程，给网页看：到了哪一步、换谁来做，以及他想了什么、说了什么、用了什么工具。"""
    found, marks = [], events(raw)
    for mark, after in zip(marks, [*marks[1:], {"at": len(raw)}]):
        if mark["kind"] == "step":
            found.append({"kind": "step", "title": mark["step"]})
        elif mark["kind"] == "ask":
            found.append({"kind": "who", "title": models.NAMES[mark["who"]]})
            found += feed.read(raw[mark["at"]:after["at"]], feed.agy_thoughts)["items"]
    return found


def sessions(raw: bytes) -> dict[tuple[str, bool], str]:
    """每家最近一次的会话编号，写稿和审稿分开算。"""
    found, marks = {}, events(raw)
    for mark, after in zip(marks, [*marks[1:], {"at": len(raw)}]):
        if mark["kind"] == "ask" and (session := feed.read(raw[mark["at"]:after["at"]])["session"]):
            found[mark["who"], mark["write"]] = session
    return found


def verdict(reply: str) -> tuple[str, str]:
    """从复核意见里取出还要改什么、对评级有没有分歧。没按格式写，就把整段当成要改的。"""
    left, dissent = (re.findall(rf"^\W*{key}\W*[：:]\W*(.+)", reply, re.M) for key in ("还要改", "分歧"))
    none = lambda text: re.match(r"(没有|无)\W*$", text.strip())
    return ("" if none(left[-1]) else left[-1].strip()) if left else reply, "" if not dissent or none(dissent[-1]) else dissent[-1].strip()


def conclusion(reply: str) -> dict:
    """从核对的回答里取出结果、怎么做、要不要重写。没按格式写，就算还不能判断，原话照留。"""
    line = lambda key: next(iter(re.findall(rf"^\W*{key}\W*[：:]\W*(.+?)\W*$", reply, re.M)[::-1]), "")
    result = next((x for x in shelf.RESULTS if line("结果").startswith(x)), shelf.RESULTS[2])
    text = re.sub(r"^\W*(结果|怎么做|要重写)\W*[：:].*$", "", reply, flags=re.M).strip()
    return {"result": result, "action": line("怎么做"), "rewrite": line("要重写").startswith("是"), "text": text}


def lock(desk: Path):
    """占住这把锁就表示正在写，程序不管怎么退出，系统都会松开。占不到返回 None。"""
    handle = (desk / "锁").open("a+b")
    try:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        return handle
    except OSError:
        handle.close()
        return None


def main() -> int:
    root = Path.cwd()
    desk = root / "data" / "_任务"
    held = lock(desk)
    if not held:
        return 1
    try:
        info = json.loads((desk / "状态.json").read_text("utf-8"))
        work = Work(root, info)
        message, ok = work.check() if info["kind"] == "check" else work.run(), True
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:  # 其他错误是程序自己的毛病，原样留在记录里
        message, ok = str(exc), False
    note(desk, kind="end", ok=ok, message=message)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
