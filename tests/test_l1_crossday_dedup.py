#!/usr/bin/env python3
"""L1 跨天重复捕获必须被查重挡住（2026-12-23）。

实测：12-18 与 12-21 各有一条完全同文的打印机事实；旧查重只看当天 →
12-21 又写进 L1 → L2 服务端相似度去重 → 按 12-21 session 回查 count=0 → 假 missing 红灯。
查重窗口扩到最近 L1_DEDUP_DAYS 天（默认 7）。
"""
import importlib.util
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"

home = Path(tempfile.mkdtemp(prefix="crossday-"))
mem = home / "memory"
mem.mkdir(parents=True)

today = datetime.now().date()
d2 = (today - timedelta(days=2)).strftime("%Y-%m-%d")
d20 = (today - timedelta(days=20)).strftime("%Y-%m-%d")
(mem / f"{d2}.md").write_text(
    f"- {d2}T10:00:00+08:00 [自动捕获] 用户 Mac 的默认打印机为 打印机_X\n", encoding="utf-8")
(mem / f"{today}.md").write_text(
    f"- {today}T10:00:00+08:00 [自动捕获] 今天别的事实\n", encoding="utf-8")
(mem / f"{d20}.md").write_text(
    f"- {d20}T10:00:00+08:00 [自动捕获] 很早以前的事实\n", encoding="utf-8")

os.environ.update(MEMORY_HOME=str(home), MEM_DAILY_NOTES_DIR=str(mem),
                  MEM_DATA_DIR=str(home / "data"), MEM_SEMANTIC_GRAPH_ID="test-graph")
sys.path.insert(0, str(SRC))
import remember  # noqa: E402

hit = remember.find_l1_duplicate("用户 Mac 的默认打印机为 打印机_X")
assert hit and hit["file"] == f"{d2}.md", hit
assert hit["ref"] == f"{d2}.md:1", hit

old = remember.find_l1_duplicate("很早以前的事实")
assert old is None, old

print("PASS: 跨天查重命中 2 天前的同文事实；超出 7 天窗口的不算")
