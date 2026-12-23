#!/usr/bin/env python3
"""L1 排序/节选修复回归（2026-12-23，golden g03/g07 掉出 top3 的根因）。

三个独立改动各锁一条不变量：
  1. token 预算 24：中文长 query 的 bigram 不能把内容词挤出预算（g07 丢了「决定」）
  2. 同分时短行优先：否则按文件新旧断平，简洁答案行被长行/无关行压到 top3 外
  3. >600 字长行按命中词最密处节选：否则行首截断把答案（如 :8089 在第 806 字）切掉

运行：python3 tests/test_ranking_fixes.py
"""
import importlib.util
import os
import pathlib
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
SRC = HERE.parent / "src" / "memory_recall.py"
assert SRC.exists(), f"必须测仓库代码，找不到 {SRC}"

_tmp = tempfile.mkdtemp(prefix="ranking-fixes-")
os.environ["MEMORY_HOME"] = _tmp
os.environ["MEM_DAILY_NOTES_DIR"] = os.path.join(_tmp, "memory")
memdir = pathlib.Path(os.environ["MEM_DAILY_NOTES_DIR"])
memdir.mkdir(parents=True, exist_ok=True)

long_filler = "填" * 700
(memdir / "2026-12-01.md").write_text(
    # 长行（同分）与短行（同分）
    "- 2026-12-01T10:00:00+08:00 [自动捕获] PlugMem 端口 " + "无关内容" * 100 + "\n"
    "- 2026-12-01T10:01:00+08:00 [自动捕获] PlugMem 服务端口为 :8089\n"
    # 答案在 600 字之后的长行：PlugMem 出现两次，第二处与「端口」相邻
    "- 2026-12-01T10:02:00+08:00 [自动捕获] PlugMem " + long_filler + " PlugMem 端口 7788\n",
    encoding="utf-8",
)

sys.path.insert(0, str(SRC.parent))
spec = importlib.util.spec_from_file_location("mr_rank", SRC)
m = importlib.util.module_from_spec(spec)
sys.modules["mr_rank"] = m
spec.loader.exec_module(m)

FAILS = []


def check(name, cond, detail=""):
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f"：{detail}" if detail else ""))
    if not cond:
        FAILS.append(name)


# 1. token 预算
toks = m.split_tokens("用户对删除 OpenClaw 占用磁盘的决定")
check("长中文 query 仍保留内容词「决定」", "决定" in toks, f"{toks}")
check("MAX_TOKENS 至少 16", m.MAX_TOKENS >= 16, str(m.MAX_TOKENS))

# 2. 同分短行优先
rows = m.search_daily_logs("PlugMem 端口", max_results=10)
check("同分时短行排在长行前",
      rows and "8089" in rows[0]["content"], f"top1={rows[0]['content'][:40] if rows else None}")

# 3. 长行按命中密集处节选
hit_rows = [r for r in rows if "7788" in r["content"] or "填" in r["content"]]
check("长行节选保留第 600 字之后的答案", any("7788" in r["content"] for r in rows),
      f"long rows={[r['content'][:20] for r in hit_rows]}")
check("节选后长度仍受限", all(len(r["content"]) <= 601 for r in rows),
      str(max((len(r["content"]) for r in rows), default=0)))

print()
print("全部通过" if not FAILS else f"失败 {len(FAILS)}: {FAILS}")
sys.exit(1 if FAILS else 0)
