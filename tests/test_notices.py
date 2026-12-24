"""公告、更多科目和整个换掉旧资料：用假的网站返回检查。"""
import io
import json
import zipfile
from datetime import date, datetime, timedelta

import fitz
import httpx
import pytest

from astrareport import calc, market, mineru, notices, pack, statements, subjects
from astrareport.company import Company
from astrareport.http import FetchError, Http

JIA = Company("600001", "甲")


def fake(tmp_path, handler):
    return Http(tmp_path / "原始返回", httpx.Client(transport=httpx.MockTransport(handler)), wait=0)


@pytest.fixture(autouse=True)
def no_real_key(tmp_path, monkeypatch):
    monkeypatch.setattr(mineru, "ENV", tmp_path / ".env")
    monkeypatch.setattr(mineru, "CACHE", tmp_path / "_MinerU")
    monkeypatch.setattr(mineru, "MINUTE", 0)
    monkeypatch.setattr(mineru, "PAUSE", 0)


def pdf(text: str) -> bytes:
    doc = fitz.open()
    doc.new_page().insert_textbox((50, 50, 550, 800), text)
    return doc.tobytes()


def site(titles, limited=0, refuse=""):
    """假的巨潮和 MinerU。标题里带“扫描”的 PDF 没有文字。返回（处理函数，被下载的网址，交给 MinerU 的批次）。"""
    downloads, batches, refused = [], [], [0]
    rows = [{"announcementTitle": t, "announcementTime": 1_790_000_000_000 - i, "adjunctUrl": f"f/{i}.PDF", "adjunctSize": size} for i, (t, size) in enumerate(titles)]

    def handler(request):
        url = str(request.url)
        if "mineru.net" in url:
            assert request.headers["authorization"] == "Bearer k1"
            if request.method == "POST":
                if refuse and batches:
                    return httpx.Response(200, json={"code": -60018, "msg": refuse})
                if refused[0] < limited:
                    refused[0] += 1
                    return httpx.Response(429)
                batches.append(json.loads(request.content)["files"])
                return httpx.Response(200, json={"code": 0, "data": {"batch_id": str(len(batches) - 1)}})
            done = [{"data_id": f["data_id"], "state": "done", "full_zip_url": "https://cdn.test/a.zip"} for f in batches[int(url.rsplit("/", 1)[1])]]
            return httpx.Response(200, json={"code": 0, "data": {"extract_result": done}})
        if "cdn.test" in url:
            packed = io.BytesIO()
            with zipfile.ZipFile(packed, "w") as z:
                z.writestr("full.md", "| 表 | 1 |")
            return httpx.Response(200, content=packed.getvalue())
        if url.endswith(".PDF"):
            downloads.append(url)
            scan = "扫描" in titles[int(url.rsplit("/", 1)[1][:-4])][0]
            return httpx.Response(200, content=pdf("" if scan else "Output 923.14 " + "word " * 40))
        if "hisAnnouncement" in url:
            relation = b"relation" in request.content
            return httpx.Response(200, json={"announcements": [] if relation else rows, "hasMore": False})
        return httpx.Response(200, json=[{"code": JIA.code, "orgId": "o1"}])

    return handler, downloads, batches


def index(tmp_path):
    return {e["title"]: e for e in json.loads((tmp_path / notices.INDEX).read_text("utf-8"))}


def test_notices_skip_routine_and_name_twins(tmp_path):
    handler, downloads, batches = site([("发电量公告", 100), ("发电量公告", 100), ("关于某事的法律意见书", 100), ("环境报告", 9000), ("扫描的公告", 100)])
    told = notices.fetch_notices(fake(tmp_path, handler), JIA, tmp_path)
    assert (told["count"], told["saved"], told["failed"], told["markdown"], told["markdown_problem"]) == (5, 2, 1, 0, "")
    assert len(downloads) == 3 and batches == []  # 没写密钥就不去找 MinerU
    files = sorted(p.name for p in (tmp_path / "公告").glob("*.txt"))
    assert len(files) == 2 and files[0] != files[1]
    found = index(tmp_path)
    assert found["关于某事的法律意见书"]["file"] == found["环境报告"]["file"] == "" and found["环境报告"]["url"].endswith("f/3.PDF")
    assert "扫描件" in found["扫描的公告"]["note"] and "scan" not in found["扫描的公告"]


def test_markdown_comes_from_mineru_once(tmp_path):
    (tmp_path / ".env").write_text("MINERU_API=k1\n", "utf-8")
    handler, _, batches = site([("甲公告", 100), ("扫描的公告", 100)], limited=4)  # 先被限流
    for _ in range(2):
        told = notices.fetch_notices(fake(tmp_path, handler), JIA, tmp_path)
        assert (told["markdown"], told["markdown_problem"], len(batches)) == (2, "", 1)  # 第二次用存下的
    found = index(tmp_path)
    assert (tmp_path / found["甲公告"]["markdown"]).read_text("utf-8") == "| 表 | 1 |"
    assert found["扫描的公告"]["file"] == "" and found["扫描的公告"]["markdown"].endswith(".md")


def test_accepted_batches_are_kept_when_a_later_one_is_refused(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("MINERU_API = 'k1'", "utf-8")
    monkeypatch.setattr(mineru, "BATCH", 1)
    handler, _, _ = site([("甲公告", 100), ("乙公告", 100)], refuse="今天的额度用完了")
    told = notices.fetch_notices(fake(tmp_path, handler), JIA, tmp_path)
    assert (told["saved"], told["markdown"]) == (2, 1) and "额度用完" in told["markdown_problem"]


def test_expired_key_is_said_plainly(tmp_path):
    (tmp_path / ".env").write_text("MINERU_API=k1", "utf-8")
    with pytest.raises(FetchError, match="过期"):
        mineru.convert(fake(tmp_path, lambda r: httpx.Response(401)), ["https://x.test/1.PDF"])


def test_new_notices_after_a_day_without_routine_ones(tmp_path):
    today = date.today()
    at = lambda back: datetime.combine(today - timedelta(back), datetime.min.time()).timestamp() * 1000 + 12 * 3600_000
    titles = [("提价<em>公告</em>", 1), ("2026年年度报告", 1), ("2026年年度报告摘要", 1), ("关于回购股份的进展公告", 1), ("写稿那天的公告", 3)]
    rows = [{"announcementTitle": t, "announcementTime": at(back) - i, "adjunctUrl": f"f/12{i}.PDF", "adjunctSize": 1} for i, (t, back) in enumerate(titles)]
    asked = []

    def handler(request):
        if "topSearch" in str(request.url):
            return httpx.Response(200, json=[{"code": JIA.code, "orgId": "o1"}])
        asked.append(request.content)
        return httpx.Response(200, json={"announcements": rows, "hasMore": False})

    found = notices.fetch_new(fake(tmp_path, handler), JIA, (today - timedelta(3)).isoformat())
    assert [(x["key"], x["title"]) for x in found] == [("公告120", "提价公告"), ("公告121", "2026年年度报告")] and found[0]["url"].endswith("f/120.PDF")
    assert notices.fetch_new(fake(tmp_path, handler), JIA, today.isoformat()) == [] and len(asked) == 1


PAGE = """<script id="lrb_qy" type="text/template"><tr><td><span>其中:利息收入</span></td><td>{{value.FE_INTEREST_INCOME)}}</td></tr></script>
<script id="zcfzb_qy" type="text/template"><tr><td><span>应付票据</span></td><td>{{value.NOTE_PAYABLE)}}</td></tr></script>"""


def test_other_subjects_can_be_used_in_formulas(tmp_path):
    raw = tmp_path / "原始返回"
    raw.mkdir()
    income, balance = [t for t, (path, _, _) in statements.TABLES.items() if path in ("lrb", "zcfzb")][::-1]
    if statements.TABLES[income][0] != "lrb":
        income, balance = balance, income
    row = lambda day, **x: {"REPORT_DATE": day + " 00:00:00", "REPORT_TYPE": "报告", "EMPTY_ONE": None, "ALL_ZERO": 0, **x}
    for table, field, a, b in ((income, "FE_INTEREST_INCOME", 30, 50), (balance, "NOTE_PAYABLE", 7, 9)):
        (raw / f"{table}-2026-06-30.json").write_text(json.dumps({"data": [row("2026-03-31", **{field: a}), row("2026-06-30", **{field: b, field + "_YOY": 1})]}), "utf-8")
    found = subjects.collect(raw, PAGE, dict.fromkeys(statements.TABLES, "东方财富"))
    assert found[income] == {"FE_INTEREST_INCOME": {"名称": "利息收入", "2026-03-31": 30, "2026-06-30": 50}}
    assert subjects.write(tmp_path, found) == {"file": "更多科目.json", "count": 2}
    assert json.loads((tmp_path / "更多科目.json").read_text("utf-8")) == found

    tool = calc.tools({"annual": {}, "quarterly": {"2026-06-30": {"revenue": 1}}, "more": found, "quote": {}, "datasets": {}, "peers": []})
    assert tool["quarter"](2026, 2, "FE_INTEREST_INCOME") == 20 and tool["ytd"](2026, 2, "FE_INTEREST_INCOME") == 50
    assert tool["quarter"](2026, 2, "NOTE_PAYABLE") == 9 and tool["quarter"](2026, 2, "revenue") == 1
    with pytest.raises(KeyError, match="没有公布利息收入"):
        tool["quarter"](2026, 3, "FE_INTEREST_INCOME")
    with pytest.raises(FetchError, match="备用"):
        subjects.collect(raw, PAGE, dict.fromkeys(statements.TABLES, "新浪财经"))


def test_statements_try_sina_when_eastmoney_loses_a_period(tmp_path):
    def handler(request, sina=True):
        if "DateAjax" in str(request.url):
            return httpx.Response(200, json={"data": [{"REPORT_DATE": f"{d} 00:00:00"} for d in ("2025-12-31", "2025-09-30")]})
        if "eastmoney" in request.url.host:
            return httpx.Response(200, json={"data": [{"REPORT_DATE": "2025-12-31 00:00:00"}]})
        items = [{"item_title": spec[2], "item_value": "10"} for _, _, fields in statements.TABLES.values() for spec in fields.values() if spec[2]]
        return httpx.Response(200, json={"result": {"data": {"report_list": {d: {"data": items} for d in ("20251231", "20250930")}}}}) if sina else httpx.Response(500)

    rows, used = statements.fetch_statements(fake(tmp_path, handler), JIA)
    assert set(used.values()) == {"新浪财经"} and set(rows) == {"2025-12-31", "2025-09-30"}
    rows, used = statements.fetch_statements(fake(tmp_path, lambda r: handler(r, sina=False)), JIA)
    assert set(used.values()) == {"东方财富"} and set(rows) == {"2025-12-31"}  # 都不全，用有的那份


def test_peer_has_latest_period(tmp_path):
    rows = [{"REPORT_DATE": "2026-09-30 00:00:00", "TOTALOPERATEREVE": 80, "TOTALOPERATEREVETZ": -5, "DJD_TOI_YOY": -12},
            {"REPORT_DATE": "2025-12-31 00:00:00", "TOTALOPERATEREVE": 100, "TOTALOPERATEREVETZ": 3}]
    http = fake(tmp_path, lambda r: httpx.Response(200, json={"code": 0, "result": {"data": rows, "count": 2}}))
    peer = market._peer_finance(http, {"SECURITY_CODE": "600002", "SECUCODE": "600002.SH", "SECURITY_NAME_ABBR": "乙"})
    assert (peer["year"], peer["revenue"], peer["revenue_growth"]) == ("2025", 100, 0.03)
    assert (peer["latest"]["period"], peer["latest"]["revenue"], peer["latest"]["quarter_revenue_growth"]) == ("2026-09-30", 80, -0.12)


def test_failed_fetch_leaves_old_data_alone(tmp_path, monkeypatch):
    old = tmp_path / "600001-甲"
    old.mkdir()
    (old / "季报.txt").write_text("旧", "utf-8")
    monkeypatch.setattr(pack, "find_company", lambda http, text: JIA)
    monkeypatch.setattr(pack, "check_supported", lambda http, company: PAGE)
    with pytest.raises(pack.MissingData):
        pack.build_pack("甲", tmp_path, http=fake(tmp_path, lambda r: httpx.Response(500)))
    assert (old / "季报.txt").read_text("utf-8") == "旧"


def test_replace_leaves_no_old_file_behind(tmp_path, monkeypatch):
    fresh, final = tmp_path / "_取数" / "甲", tmp_path / "甲"
    for folder, name in ((fresh, "新.txt"), (final, "旧.txt")):
        folder.mkdir(parents=True)
        (folder / name).write_text("", "utf-8")
    real = type(fresh).rename
    monkeypatch.setattr(type(fresh), "rename", lambda self, to: (_ for _ in ()).throw(PermissionError()) if self == fresh else real(self, to))
    with pytest.raises(pack.MissingData, match="关掉再试"):
        pack.replace(fresh, final)
    assert [p.name for p in final.iterdir()] == ["旧.txt"]  # 换不成，旧的放回来
    monkeypatch.undo()
    pack.replace(fresh, final)
    assert [p.name for p in final.iterdir()] == ["新.txt"] and list((tmp_path / "_取数").iterdir()) == []
