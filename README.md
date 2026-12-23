# AstraReport

输入一家 A 股公司，生成一份给人看的八步投资研报（网页和 PDF）。

- 需求：[docs/需求.md](docs/需求.md)
- 开发规则：[AGENTS.md](AGENTS.md)

对 Claude Code 或 Codex 说一句“写美的集团的研报”，它会按 [prompts/流程.md](prompts/流程.md) 自动走完取数、写稿、审稿、修改和交付。下面是各步单独运行的方法。

## 准备资料包

需要 Python 3.11 以上。

```powershell
pip install -e ".[dev]"
python -m astrareport 美的集团
```

结果在 `data/000333-美的集团/`：`资料包.html` 给人看，`pack.json` 给模型用，另有最新年报、中报、季报的 PDF 与文字，`原始返回/` 是接口原样返回的内容。自动选的同行不合适时，用 `--peers 000651 600690` 指定。

## 出研报

1. 让写稿的模型按 `prompts/写研报.md` 工作，在 `output/600519-贵州茅台/` 这样的文件夹里写好 `假设.toml`（全部数字、出处和理由）和 `研报.md`（正文）。
2. 生成网页和 PDF：

```powershell
python -m astrareport.report output/600519-贵州茅台
```

3. 换一个模型按 `prompts/审稿.md` 审，写稿的模型按意见改，再运行一遍。

改 `假设.toml` 里的一个假设再运行，表、图、正文的数字一起变；文字里的判断不会自动变，要自己重读。命令列出“要改”时不会生成 PDF。

运行测试：`python -m pytest`

## 做到哪了

- 已完成：取数、资料包、公式、图表、提示词、排版、交付前检查；贵州茅台和美的集团研报；一句话启动的流程在美的上完整跑过一次。
- 还没做：再跑一家不同行业的公司；本机网页。

## 代码从哪看起

| 文件 | 做什么 |
|---|---|
| `cli.py` | 命令入口 |
| `pack.py` | 总流程：先取必须有的，再取应该有的，最后自查 |
| `company.py` | 名字变成公司，银行保险券商提前停下 |
| `statements.py` | 三大报表 |
| `market.py` | 股价、股本、历史估值、同行 |
| `datasets.py` | 分红、股东、质押等，每类一行配置 |
| `filings.py` | 年报、中报和最新季报原文 |
| `http.py` | 联网和重试 |
| `view.py` | 资料包网页 |
| `formulas.py`、`valuation.py` | 财务公式、估值公式 |
| `charts.py`、`pdf.py` | 图表、网页转 PDF |
| `report.py` | 出研报的命令入口：算数、排版、检查、转 PDF |
| `calc.py` | 读假设文件，核对年报、中报、季报页码，算出每个数 |
| `layout.py` | 研报网页版式：结论、正文、附录 |
| `check.py` | 交付前检查：八步、必给项、数字出处、字数上限等 |
