"""固定图表：输入数字，输出 PNG。配色和版式搬自旧项目 research/charts.py。"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

plt.rcParams.update({"font.sans-serif": ["Microsoft YaHei", "SimHei", "DejaVu Sans"], "axes.unicode_minus": False})
MAIN, SECOND, LIGHT = "#225b72", "#bd8549", "#9eb9c4"


def _save(fig, ax, title: str, path: Path) -> Path:
    ax.set_title(title, loc="left", pad=14, fontweight="bold")
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=160, bbox_inches="tight")
    plt.close(fig)
    return path


def trend(path: Path, title: str, periods: list[str], series: dict[str, list[float | None]],
          unit: str = "亿元", style: str = "line") -> Path:
    """多条序列随时间变化；style 为 line 或 bar。缺失值留空，不画成 0。"""
    fig, ax = plt.subplots(figsize=(9.5, 4.2))
    width = 0.8 / max(len(series), 1)
    for i, (label, raw) in enumerate(series.items()):
        values = [float("nan") if v is None else v for v in raw]
        color = [MAIN, SECOND, LIGHT][i % 3]
        if style == "bar":
            ax.bar([x + (i - (len(series) - 1) / 2) * width for x in range(len(periods))], values,
                   width=width * 0.92, label=label, color=color)
        else:
            ax.plot(range(len(periods)), values, marker="o", linewidth=2.2, label=label, color=color)
    ax.set_xticks(range(len(periods)), periods)
    ax.set_ylabel(unit)
    ax.grid(axis="y", alpha=0.2)
    ax.legend(frameon=False)
    return _save(fig, ax, title, path)


def multiple_history(path: Path, title: str, points: list[tuple[str, float]], reference: float | None = None) -> Path:
    """历史估值倍数；reference 是参考线，例如历史中位数。"""
    fig, ax = plt.subplots(figsize=(9.5, 4.2))
    ax.plot([date.fromisoformat(d) for d, _ in points], [v for _, v in points], color=MAIN, linewidth=1.8)
    if reference is not None:
        ax.axhline(reference, color=SECOND, linestyle="--", label=f"参考线 {reference:.1f} 倍")
        ax.legend(frameon=False)
    ax.set_ylabel("倍")
    ax.grid(axis="y", alpha=0.2)
    return _save(fig, ax, title, path)


def compare(path: Path, title: str, items: list[tuple[str, float]], unit: str) -> Path:
    """几家公司比同一个指标，第一家是研究对象，用深色。"""
    fig, ax = plt.subplots(figsize=(9.5, 4.2))
    bars = ax.bar([n for n, _ in items], [v for _, v in items], color=[MAIN] + [LIGHT] * (len(items) - 1))
    whole = all(float(v).is_integer() for _, v in items)
    ax.bar_label(bars, fmt="{:,.0f}" if whole else "{:,.1f}", padding=3)
    ax.margins(y=0.12)  # 给柱顶的数字留位置
    ax.set_ylabel(unit)
    ax.grid(axis="y", alpha=0.2)
    return _save(fig, ax, title, path)


def heatmap(path: Path, title: str, rows: list[dict]) -> Path:
    """敏感性图，rows 来自 valuation.sensitivity。"""
    growths = sorted({r["growth"] for r in rows})
    multiples = sorted({r["multiple"] for r in rows})
    values = {(r["growth"], r["multiple"]): r["value"] for r in rows}
    fig, ax = plt.subplots(figsize=(9.5, 4.2))
    image = ax.imshow([[values[g, m] for m in multiples] for g in growths], cmap="Blues", aspect="auto")
    ax.set_xticks(range(len(multiples)), [f"{m:g}倍" for m in multiples])
    ax.set_yticks(range(len(growths)), [f"{g:.0%}" for g in growths])
    ax.set_xlabel("市盈率")
    ax.set_ylabel("盈利增长假设")
    for i, g in enumerate(growths):
        for j, m in enumerate(multiples):
            dark = image.norm(values[g, m]) > 0.55
            ax.text(j, i, f"{values[g, m]:.0f}", ha="center", va="center", color="white" if dark else "#121e29")
    return _save(fig, ax, title, path)
