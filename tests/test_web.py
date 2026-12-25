"""网页后端：用临时文件夹里的虚构研报，看列表、现价、定稿状态、历次评级和文件读取对不对。"""
import json
import socket
import subprocess
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from astrareport import shelf, web
from astrareport.company import Company
from astrareport.http import FetchError, Http
from astrareport.market import fetch_live, fetch_payouts
from astrareport.web import create_app

SUMMARY = {"code": "600001", "name": "甲", "date": "2026-01-02", "price": 80, "rating": "中性", "headline": "等", "buy": 70, "sell": 100,
           "value_low": "75元", "value_high": "90元", "return": "+5.0%", "long_return": "6.0%", "hurdle": "8.0%", "page": "甲研报.html",
           "watch": [{"date": "2026-04-30", "what": "年报"}, {"date": "2026-08-31", "what": "中报"}]}


def git(root, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=root, check=True, capture_output=True)


def save(root, rating, headline, commit=True):
    folder = root / "output" / "600001-甲"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "假设.toml").write_text(f'[conclusion]\nrating = "{rating}"\nheadline = "{headline}"\n', "utf-8")
    if commit:
        git(root, "add", "-A"), git(root, "commit", "-m", "x")
    return folder


@pytest.fixture
def root(tmp_path):
    git(tmp_path, "init")
    folder = save(tmp_path, "偏空", "贵 {{x}}")
    (folder / "研报.md").write_text("正文", "utf-8")
    save(tmp_path, "中性", "等")
    (folder / "摘要.json").write_text(json.dumps(SUMMARY), "utf-8")
    (folder / "甲研报.html").write_text("<p>研报</p>", "utf-8")
    (folder / "甲研报.pdf").write_bytes(b"%PDF")
    return tmp_path


def client(root, live, payouts=lambda http, items: {code: [] for code, _ in items}, **more):
    return TestClient(create_app(root, live, payouts=payouts, **more), base_url="http://127.0.0.1", headers={"X-AstraReport": "1"})


def look(price, payouts=(), day="2026-06-30", wrote=80, **checks):
    return shelf.position({"price": wrote, "buy": 70, "sell": 100, "checks": checks}, {"price": price, "time": day + " 10:00"}, None if payouts is None else list(payouts))


def test_position():
    assert look(70)["state"] == "buy" and look(100)["state"] == "sell"
    middle = look(80)
    assert middle["state"] == "between" and middle["hit"] is None and middle["to_buy"] == pytest.approx(-0.125) and middle["to_sell"] == pytest.approx(0.25)


def test_payouts_lower_both_prices_from_the_day_they_take_effect():
    paid = [{"date": "2026-06-30", "cash": 3.5, "extra": 0}]
    assert (look(68, paid)["buy"], look(68, paid)["sell"], look(68, paid)["state"]) == (66.5, 96.5, "between")
    before = look(70, paid, day="2026-06-29")  # 还没除息，股价和买卖价都是除息前的
    assert (before["buy"], before["state"], before["payouts"]) == (70, "buy", [])
    split = look(40, [*paid, {"date": "2026-06-30", "cash": 0, "extra": 1}])  # 每股再送转一股
    assert (split["buy"], split["sell"]) == (33.25, 48.25)
    unknown = look(68, None)
    assert (unknown["buy"], unknown["payouts_known"], unknown["state"]) == (70, False, "buy")


def test_price_hit_reminds_once_a_day():
    hit = look(69.5)["hit"]
    assert hit["key"] == "buy" and "69.5 元，跌到了买入价 70 元" in hit["text"] and not hit["done"]
    assert look(69.5, buy={"day": "2026-06-30"})["hit"]["done"] and look(69.5, buy={"day": "2026-07-01"})["hit"]["done"]  # 周末核对的也算
    assert not look(69.5, buy={"day": "2026-06-29"})["hit"]["done"] and not look(69.5, sell={"day": "2026-06-30"})["hit"]["done"]


def test_price_already_hit_when_written_reminds_only_once():
    first = look(105, wrote=110)["hit"]
    assert "105 元，在卖出价 100 元以上，写研报时就是" in first["text"] and first["old"] and not first["done"]
    assert look(105, wrote=110, sell={"day": "2026-01-05"})["hit"]["done"]
    assert not look(69, wrote=110, sell={"day": "2026-01-05"})["hit"]["done"]  # 后来跌到买入价，是新情况


def test_fetch_payouts_after_each_report(tmp_path):
    row = lambda code, day, cash, extra=None: {"SECURITY_CODE": code, "EX_DIVIDEND_DATE": day + " 00:00:00", "PRETAX_BONUS_RMB": cash, "BONUS_IT_RATIO": extra}
    rows = [row("600002", "2026-05-01", 1), row("600001", "2026-06-01", 35), row("600002", "2026-07-01", None, 20)]
    asked = []
    def reply(request):
        asked.append(request.url.params["filter"])
        return httpx.Response(200, json={"code": 0, "result": {"data": rows, "count": 3}})
    http = Http(tmp_path, httpx.Client(transport=httpx.MockTransport(reply)))
    assert fetch_payouts(http, [("600001", "2026-01-02"), ("600002", "2026-05-01")]) == {
        "600001": [{"date": "2026-06-01", "cash": 3.5, "extra": 0}], "600002": [{"date": "2026-07-01", "cash": 0, "extra": 2}]}
    assert "EX_DIVIDEND_DATE>'2026-01-02'" in asked[0] and fetch_payouts(http, []) == {}


def test_watch_splits_by_day_until_settled(root):
    folder, on = root / "output" / "600001-甲", lambda *day: shelf.reports(root, date(*day))[0]
    assert [w["text"] for w in on(2026, 4, 30)["todo"]] == ["年报"] and on(2026, 4, 30)["next"]["what"] == "中报"
    assert on(2027, 1, 1)["next"] is None and len(on(2027, 1, 1)["todo"]) == 2
    for result, left in (("还不能判断", 1), ("要改主意", 1), ("不用改", 0), ("要改主意", 1), ("知道了", 0)):
        shelf.record(folder, "2026-01-02", "2026-04-30", day="2026-05-01", by="GPT", result=result)
        assert len(on(2026, 5, 1)["todo"]) == left and on(2026, 5, 1)["checks"]["2026-04-30"]["result"] == result
    (folder / "摘要.json").write_text(json.dumps(SUMMARY | {"date": "2026-05-02"}), "utf-8")  # 重写后，旧的核对不算数
    assert len(on(2026, 5, 3)["todo"]) == 1 and on(2026, 5, 3)["checks"] == {}


def test_report_date_follows_the_appointed_day():
    item = {"checks": {}, "watch": [{"date": "2026-04-30", "what": "年报", "period": "2025-12-31"}, {"date": "2026-04-15", "what": "公告"}]}
    plain, booked = shelf.due(item, date(2026, 4, 10)), shelf.due(item, date(2026, 4, 10), {"2025-12-31": "2026-04-12"})
    assert [(w["on"], w["appointed"]) for w in plain["watch"]] == [("2026-04-15", False), ("2026-04-30", False)]
    assert (booked["next"]["what"], booked["next"]["on"], booked["next"]["appointed"]) == ("年报", "2026-04-12", True)
    assert [x["key"] for x in shelf.due(item, date(2026, 4, 12), {"2025-12-31": "2026-04-12"})["todo"]] == ["2026-04-30"]  # 名字还是研报里写的那天


NEWS = [{"key": "公告2", "date": "2026-01-06", "title": "提价", "url": "https://x.test/2.PDF"}, {"key": "公告1", "date": "2026-01-05", "title": "担保", "url": "https://x.test/1.PDF"}]


def test_news_can_be_seen_or_checked(root):
    asked, jobs = [], []

    class Fake:
        check = lambda self, *a: jobs.append(a)
        state = lambda self: {}

    def notices(http, company, since):
        asked.append((company.code, since))
        return NEWS
    web = client(root, lambda *a: {}, notices=notices, schedule=lambda http, codes, since: {"600001": {}}, jobs=Fake())
    first = web.get("/api/news").json()["600001"]
    assert [(n["title"], n["done"]) for n in first["news"]] == [("提价", False), ("担保", False)] and first["next"] is None and len(first["todo"]) == 2
    assert web.post("/api/reports/600001/seen", json={"keys": ["公告1", "公告2"]}).status_code == 200
    assert all(n["done"] for n in web.get("/api/news").json()["600001"]["news"]) and asked == [("600001", "2026-01-02")]  # 半小时内只查一次
    assert web.post("/api/reports/600001/seen", json={"keys": ["公告9"]}).status_code == 404
    assert web.post("/api/reports/600001/check", json={"key": "公告2", "writer": "gemini"}).status_code == 200
    assert jobs[0][1] == "公告2" and "《提价》" in jobs[0][2] and "https://x.test/2.PDF" in jobs[0][2]
    assert web.post("/api/reports/600001/check", json={"key": "公告9", "writer": "gemini"}).status_code == 404


def test_news_failure_is_said_and_tried_again(root):
    tried = []

    def broken(*a):
        tried.append(1)
        raise FetchError("断网")
    web = client(root, None, notices=broken, schedule=broken)
    for _ in range(2):
        found = web.get("/api/news").json()["600001"]
        assert found["news"] is None and found["watch"][0]["on"] == "2026-04-30"
    assert len(tried) == 4


def test_draft_until_committed_and_history_keeps_rating_changes(root):
    folder = root / "output" / "600001-甲"
    assert shelf.reports(root)[0]["draft"] is False
    assert [(x["rating"], x["headline"]) for x in shelf.history(root, folder)] == [("中性", "等"), ("偏空", "")]
    save(root, "中性", "还是等")  # 同一天、评级没变，不另算一次
    assert [x["rating"] for x in shelf.history(root, folder)] == ["中性", "偏空"]
    save(root, "偏多", "便宜了", commit=False)
    assert shelf.reports(root)[0]["draft"] is True


def test_pages_files_and_prices(root):
    web = client(root, lambda http, companies: {"600001": {"price": 69.0, "change": 0, "time": "2026-01-05 10:00"}})
    assert web.get("/").status_code == web.get("/read/600001").status_code == web.get("/page/common.js").status_code == 200
    assert web.get("/api/reports").json()[0]["name"] == "甲" and len(web.get("/api/reports/600001").json()["history"]) == 2
    assert web.get("/api/prices").json()["600001"]["state"] == "buy"
    assert "研报" in web.get("/files/600001.html").text and web.get("/files/600001.pdf").headers["content-type"] == "application/pdf"


def test_payout_failure_still_shows_prices(root):
    def broken(http, items):
        raise FetchError("断网")
    now = client(root, lambda http, companies: {"600001": {"price": 80.0, "change": 0, "time": "2026-01-05 10:00"}}, broken).get("/api/prices").json()["600001"]
    assert now["buy"] == 70 and now["payouts_known"] is False


def test_seen(root):
    web = client(root, None)
    assert web.post("/api/reports/600001/seen", json={"keys": ["2026-04-30"]}).json()["checks"]["2026-04-30"]["by"] == "你"
    assert web.post("/api/reports/600001/seen", json={"keys": ["2020-01-01"]}).status_code == 404
    outsider = TestClient(create_app(root, None), base_url="http://127.0.0.1")
    assert outsider.post("/api/reports/600001/seen", json={"keys": ["2026-04-30"]}).status_code == 422


def test_only_known_reports_and_local_host(root):
    web = client(root, None)
    for path in ("/read/000001", "/files/000001.html", "/files/600001.toml", "/files/..%2f..%2fx.html"):
        assert web.get(path).status_code == 404
    assert web.get("/api/reports", headers={"host": "evil.example"}).status_code == 400


def test_price_failure_is_reported(root):
    def broken(http, companies):
        raise FetchError("断网")
    reply = client(root, broken).get("/api/prices")
    assert reply.status_code == 502 and "断网" in reply.json()["detail"]


def test_live_price_uses_last_close_when_suspended(tmp_path):
    def line(code, price, before):
        v = [""] * 40
        v[2], v[3], v[4], v[30] = code, price, before, "20260105103000"
        return f'v_sh{code}="{"~".join(v)}";\n'
    text = line("600001", "11.00", "10.00") + line("600002", "0.00", "5.00") + 'v_pv_none_match="1";\n'
    http = Http(tmp_path, httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=text.encode("gbk")))))
    live = fetch_live(http, [Company("600001", "甲"), Company("600002", "乙")])
    assert live["600001"] == {"price": 11.0, "change": pytest.approx(0.1), "time": "2026-01-05 10:30"}
    assert live["600002"]["price"] == 5.0 and len(live) == 2 and fetch_live(http, []) == {}


def test_double_click_again_just_opens_the_page(tmp_path, monkeypatch, capsys):
    opened = []
    monkeypatch.setattr(web.webbrowser, "open", opened.append)
    with socket.create_server(("127.0.0.1", 0)) as busy:
        port = busy.getsockname()[1]
        monkeypatch.setattr(web, "already_open", lambda address: True)
        assert web.main(["--root", str(tmp_path), "--port", str(port)]) == 0 and opened == [f"http://127.0.0.1:{port}"]
        monkeypatch.setattr(web, "already_open", lambda address: False)  # 别的程序占着，不能把它当成研报打开
        assert web.main(["--root", str(tmp_path), "--port", str(port)]) == 1 and len(opened) == 1
    assert "被别的程序占着" in capsys.readouterr().out
