"""交付前检查：problems 必须改完才能交付，notes 请人看一眼。只查形式，不判断观点对不对。"""
from __future__ import annotations

import base64
import re
from collections import Counter
from datetime import date
from html import unescape

import fitz

from .calc import Number
from .layout import CHART, SLOT, fill

STEPS = ["公司业务与商业模式", "财务报表分析", "公司治理与管理层", "资本行为", "估值分析", "核心驱动与风险", "行业情况", "情景假设与结论"]
RATINGS = ("偏多", "中性", "偏空")
NUMBERS = ("value_low", "value_high", "return", "long_return", "hurdle", "buy", "sell")  # 每份都要有的几项，填数字的名字
WORDS = ("headline", "summary", "value_note", "long_note", "hurdle_note", "why", "holding", "new_money")
INTERNAL = re.compile(r"GPT|Claude|Codex|Gemini|Opus|Sonnet|DeepSeek|Qwen|语言模型|大模型|提示词|资料包|pack\.json|\.toml|RPT_\w+|TODO|待补|\{\{|\}\}|\bNone\b|\bnan\b", re.I)
RISK_TITLE, RISK_LIMIT, LIMIT = "风险与反证", 300, 4000
OFTEN = 5  # 同一个数说到第几遍就提醒
FINE = re.compile(r"\d[\d,]*\.\d\d+%|(?:\d{1,3}(?:,\d{3})+|\d{4,})\.\d+")  # 百分数两位小数，或者上千了还带小数
# 日期、期间、页码、步骤编号这类数字不需要出处
PLAIN = re.compile(r"(?:19|20)\d\d(?:[—-](?:19|20)\d\d)?\s*年?|\d{1,2}(?:[—-]\d{1,2})?\s*(?:月|日|个月|季度)|第\s*\d+\s*页|^#+ \d\.|^\d+\. ", re.M)
BARE = re.compile(r"[^\s，。；：、（）|]{0,8}(?:\d[\d,.]*\s*[%\w]?|[一二三四五六七八九两]成|[两三四五六七八九十]倍|翻[一两]?番)[^\s，。；：、（）|]{0,4}")


def check(spec: dict, text: str, numbers: dict[str, Number], html: str) -> tuple[list[str], list[str]]:
    c, problems, notes = spec["conclusion"], [], []
    body = text.partition("\n## 附录")[0]

    titles = [re.sub(r"^\d+\.\s*|（.*", "", t).strip() for t in re.findall(r"^## (.+)$", body, re.M)]
    if titles != STEPS:
        problems.append(f"八步不齐或顺序不对：现在是 {titles}")

    problems += [f"结论缺少 {key}" for key in (*NUMBERS, *WORDS) if not c.get(key)]
    problems += [f"结论的 {key} 要填一个定义过的数字，现在是 {c[key]}" for key in NUMBERS if c.get(key) and c[key] not in numbers]
    if c.get("rating") not in RATINGS:
        problems.append(f"评级要在{'、'.join(RATINGS)}里选一个，现在是 {c.get('rating')}")
    if c.get("rating") == "中性" and not c.get("waiting"):
        problems.append("评级是中性，要写 waiting：在等什么")
    if not {"基准", "乐观", "悲观"} <= {s["name"] for s in c.get("scenarios", [])}:
        problems.append("要有基准、乐观、悲观三种情景")
    if {c.get("value_low"), c.get("value_high")} <= set(numbers) and numbers[c["value_low"]].value >= numbers[c["value_high"]].value:
        problems.append("合理价值区间的下限不小于上限")

    if {c.get("buy"), c.get("sell")} <= set(numbers) and numbers[c["buy"]].value >= numbers[c["sell"]].value:
        problems.append("买入价不小于卖出价")
    for key, words, who in (("buy", "new_money", "新增资金"), ("sell", "holding", "已有持仓")):
        if c.get(key) in numbers and c[key] not in {m[1] for m in SLOT.finditer(c.get(words, ""))}:
            problems.append(f"{who}里没有写出 {key} 填的价位 {c[key]}")
    if not c.get("watch") or not all(type(w.get("date")) is date and w.get("what") for w in c["watch"]):
        problems.append("结论的 watch 至少要有一条，每条写 date（不加引号的日期）和 what")
    problems += [f"watch 的 period 要写等的那份财报的报告期，例如 2026-12-31，不加引号，现在是 {w['period']!r}" for w in c.get("watch", [])
                 if "period" in w and not (type(w["period"]) is date and (w["period"].month, w["period"].day) in ((3, 31), (6, 30), (9, 30), (12, 31)))]

    risks = re.findall(rf"^#+ [^\n]*{RISK_TITLE}[^\n]*\n(.*?)(?=^#|\Z)", text, re.M | re.S)
    if len(risks) != 1:
        problems.append(f"“{RISK_TITLE}”要有且只有一处，现在有 {len(risks)} 处")
    elif (size := len(re.sub(r"\s", "", fill(risks[0], numbers)))) > RISK_LIMIT:
        problems.append(f"“{RISK_TITLE}”有 {size} 字，超过 {RISK_LIMIT} 字")

    if (size := length(html)) > LIMIT:
        problems.append(f"结论加正文有 {size} 字，超过 {LIMIT} 字")

    images = re.findall(r'<img [^>]*src="data:image/png;base64,([^"]+)"', html)
    if len(images) != html.count("<img ") or len(images) != len(CHART.findall(text)):
        problems.append("有图片没有放进网页")
    for i, data in enumerate(images, 1):
        try:
            fitz.Pixmap(base64.b64decode(data))
        except (RuntimeError, ValueError):
            problems.append(f"第 {i} 张图打不开")

    visible = unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<style>.*?</style>", "", html)))
    problems += [f"正文混入内部信息：{word}" for word in sorted(set(INTERNAL.findall(visible)))]

    top = "\n".join([str(c.get(k, "")) for k in (*WORDS, "waiting")] + [x.get("what", "") for x in c.get("scenarios", []) + c.get("watch", [])])
    said = re.sub(r"\]\(http[^)]*\)", "", SLOT.sub("", CHART.sub(r"\1", text + "\n" + top)))  # 网址里的数字不算
    said = PLAIN.sub("", said)
    for word in spec.get("plain_words", []):  # 名称里自带的数字，例如型号
        said = said.replace(word, "")
    problems += [f"没有出处的数字：{m.strip()}" for m in dict.fromkeys(BARE.findall(said))]

    seen = Counter(m[1] for m in SLOT.finditer(body + str(c)))
    if often := [f"{numbers[name].label}（{name}）{times} 遍" for name, times in seen.most_common() if times >= OFTEN]:
        notes.append("同一个数说得太多，只留最要紧的几处：" + "、".join(often))
    if fine := list(dict.fromkeys(FINE.findall(fill(top, numbers)))):
        notes.append("结论里的数太细，按用途取整：" + "、".join(fine))

    used = {m[1] for m in SLOT.finditer(text + str(c))} | {x for x in c.values() if isinstance(x, str)}
    used |= {s[k] for s in c.get("scenarios", []) for k in ("value", "return")}
    formulas = " ".join([x.source for x in numbers.values() if x.kind == "calc"] + list(spec.get("charts", {}).values()))
    idle = [n for n in numbers if n not in used and not re.search(rf"\b{n}\b", formulas)]
    if idle:
        notes.append("定义了但没用到：" + "、".join(idle))
    notes.append(f"结论加正文 {size} 字（上限 {LIMIT}，连数字和标点，表格和图不算），{len(images)} 张图")
    return problems, notes


def length(html: str) -> int:
    """结论加正文的字数：连数字和标点，不算表格、图、附录和程序自动排的那一块。"""
    main = html.partition('<section class="top">')[2].partition('<section class="appendix">')[0]
    main = re.sub(r"(?s)<section class=\"steady\">.*?</section>|<table>.*?</table>|<figure>.*?</figure>", "", main)
    return len(re.sub(r"\s", "", unescape(re.sub(r"<[^>]+>", "", main))))
