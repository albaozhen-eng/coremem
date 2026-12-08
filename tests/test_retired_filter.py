#!/usr/bin/env python3
"""P1 已撤销行过滤回归（2026-12-08）。

背景：L1 daily log 里被就地标记「[已撤销] 」的行是已作废事实（退化重复输出、
自测样本等），但 search_daily_logs 一直把它们当正常事实召回，导致新旧事实打架。
本测试锁定：
  该过滤的拦住 —— [已撤销] 后跟空白/行尾的**状态标记**行默认不召回
  不该过滤的别拦 —— 正常事实、句子中间引用「就地标记[已撤销]是…」照常召回
  include_retired=True —— 仍能显式查回，并带 retired=True 标记

负控是「已撤销行必须消失」，正控是「正常行必须还在」——光有一个方向就会变成
「改了也不红」的空转测试。

运行：python3 tests/test_retired_filter.py
"""
import importlib.util
import os
import pathlib
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
SRC = HERE.parent / "src" / "memory_recall.py"
assert SRC.exists(), f"必须测仓库代码，找不到 {SRC}"

# MEMORY_DIR / DATA_DIR 在模块 import 时从环境变量求值，必须在 import 前指到临时目录
_tmp = tempfile.mkdtemp(prefix="retired-filter-")
os.environ["MEMORY_HOME"] = _tmp
os.environ["MEM_DAILY_NOTES_DIR"] = os.path.join(_tmp, "memory")
memdir = pathlib.Path(os.environ["MEM_DAILY_NOTES_DIR"])
memdir.mkdir(parents=True, exist_ok=True)

# 受控 daily log：三行分别代表 正常事实 / 已撤销标记 / 句子中间引用
(memdir / "2026-12-01.md").write_text(
    "- 2026-12-01T10:00:00+08:00 [自动捕获] 决定使用中文嵌入模型 bge-small-zh-v1.5\n"
    "- 2026-12-01T10:05:00+08:00 [自动捕获] [已撤销] 退化重复输出，非事实（清理）\n"
    "- 2026-12-01T10:06:00+08:00 [自动捕获] 修复就地标记[已撤销]是文档认可的合法改写\n",
    encoding="utf-8",
)

sys.path.insert(0, str(SRC.parent))  # 让 from plugmem_config import ... 可解析
spec = importlib.util.spec_from_file_location("mr_retired", SRC)
m = importlib.util.module_from_spec(spec)
sys.modules["mr_retired"] = m
spec.loader.exec_module(m)

FAILS = []


def check(name, cond, detail=""):
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f"：{detail}" if detail else ""))
    if not cond:
        FAILS.append(name)


# ── 负控：已撤销标记行默认不召回 ──
rows = m.search_daily_logs("退化", max_results=10)
check("已撤销标记行默认不召回",
      all("退化重复输出" not in (r.get("content") or "") for r in rows),
      f"命中 {len(rows)} 行：{[r.get('content') for r in rows]}")

# ── 正控：正常事实仍召回（改动没有一刀切把 [已撤销] 前后都滤掉）──
rows = m.search_daily_logs("嵌入模型", max_results=10)
check("正常事实仍召回",
      any("bge-small-zh-v1.5" in (r.get("content") or "") for r in rows))

# ── 边界：句子中间引用「[已撤销]是」不误伤 ──
rows = m.search_daily_logs("合法改写", max_results=10)
check("引用[已撤销]是 不误伤（正常事实）",
      any("合法改写" in (r.get("content") or "") for r in rows))

# ── include_retired=True：显式查回 + retired 标记 ──
rows = m.search_daily_logs("退化", max_results=10, include_retired=True)
hits = [r for r in rows if "退化重复输出" in (r.get("content") or "")]
check("include_retired 能召回已撤销行", len(hits) >= 1, f"命中 {len(hits)}")
check("已撤销行带 retired=True", all(r.get("retired") is True for r in hits))

# ── 标记精确性：引用行即使 include_retired=True 也不判 retired ──
rows = m.search_daily_logs("合法改写", max_results=10, include_retired=True)
check("引用行不判 retired", all(not r.get("retired") for r in rows))

print()
print("全部通过" if not FAILS else f"失败 {len(FAILS)}: {FAILS}")
sys.exit(1 if FAILS else 0)
