"""网页后端：用临时文件夹里的虚构研报，看列表、现价、定稿状态、历次评级和文件读取对不对。"""
import json
import subprocess
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from astrareport import shelf
from astrareport.company import Company
from astrareport.http import FetchError, Http
from astrareport.market import fetch_live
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


def client(root, live):
    return TestClient(create_app(root, live), base_url="http://127.0.0.1")


def test_position():
    assert shelf.position(70, 70, 100)["state"] == "buy" and shelf.position(100, 70, 100)["state"] == "sell"
    middle = shelf.position(80, 70, 100)
    assert middle["state"] == "between" and middle["to_buy"] == pytest.approx(-0.125) and middle["to_sell"] == pytest.approx(0.25)


def test_watch_splits_by_day(root):
    item = shelf.reports(root, date(2026, 4, 30))[0]
    assert [w["what"] for w in item["due"]] == ["年报"] and item["next"]["what"] == "中报"
    assert shelf.reports(root, date(2027, 1, 1))[0]["next"] is None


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
