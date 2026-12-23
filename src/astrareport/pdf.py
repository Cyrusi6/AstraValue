"""网页转 PDF：用本机的 Edge 或 Chrome 打印。搬自旧项目 exports.py。"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import fitz

BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
]


def is_valid_pdf(path: Path) -> bool:
    try:
        with fitz.open(path) as document:
            return document.is_pdf and document.page_count > 0
    except (OSError, RuntimeError, ValueError):
        return False


def html_to_pdf(html_path: Path, pdf_path: Path, timeout: float = 90) -> Path:
    browser = next((b for b in BROWSERS if Path(b).exists()), None)
    if browser is None:
        raise RuntimeError("没有找到 Edge 或 Chrome，无法生成 PDF")
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        printed = Path(profile) / "printed.pdf"
        done = subprocess.run(
            [browser, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-background-networking",
             "--host-resolver-rules=MAP * ~NOTFOUND",  # 网页必须自带全部内容，打印时不联网
             "--no-pdf-header-footer", "--virtual-time-budget=10000", f"--user-data-dir={profile}",
             f"--print-to-pdf={printed}", html_path.resolve().as_uri()],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        # Edge 有时先退出、再由子进程写完文件，所以要等到文件能打开为止。
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if is_valid_pdf(printed):
                shutil.copy2(printed, pdf_path)
                return pdf_path
            time.sleep(0.2)
    raise RuntimeError("PDF 生成失败：" + (done.stderr.strip()[-300:] or f"浏览器退出码 {done.returncode}"))
