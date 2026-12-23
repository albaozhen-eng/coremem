#!/usr/bin/env python3
"""deploy/preflight-roots.py — 部署前/后的路径根体检（防 ~/.coremem 与 ~/.plugmem 分叉）

背景：仓库默认路径是 ~/.coremem/*，独立部署机真实布局是 ~/.plugmem/*
（部署 profile 做字符串替换）。这套替换很脆弱，已经发生过：
  - 新文件忘加进 deploy/files.manifest（eval_config.py → 升级后 ModuleNotFoundError）
  - 多段拼接写法漏替换（plugmem_backup.py 的 MEMORY.md 指向不存在的 ~/.coremem）
  - 替换错位（memory_health.py 的 PLUGMEM_DATA 被映射到 ~/.plugmem/config）

本脚本做三类检查，默认 fail-closed：
  pre  : 两个根是否同时「活跃」且互相独立（必须先合并/符号链接）；
  post : 部署目录是否残留未替换的 .coremem 代码字面量、是否缺文件、
         paths.py 默认布局是否被 profile 改写、PlugMem 配置是否存在、打印无 env 默认解析结果。
  all  : 两者都做（默认）。

用法: python3 deploy/preflight-roots.py [--repo REPO] [--dest DEST] [--profile NAME] [--phase pre|post|all]
退出码: 0 = 通过；2 = 有阻断项
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import subprocess
import sys
from pathlib import Path

AP = argparse.ArgumentParser()
AP.add_argument("--repo", type=Path, default=Path(__file__).resolve().parent.parent)
AP.add_argument("--dest", type=Path, default=None)
AP.add_argument("--profile", default=None)
AP.add_argument("--phase", choices=["pre", "post", "all"], default="all")
args = AP.parse_args()

FAIL, WARN = [], []


def fail(msg):
    FAIL.append(msg)
    print(f"  ❌ {msg}")


def ok(msg):
    print(f"  ✅ {msg}")


def warn(msg):
    WARN.append(msg)
    print(f"  ⚠️  {msg}")


# 允许部署后仍出现 .coremem 字面量的文件（各自有明确理由）
ALLOW_RESIDUAL = {
    "paths.py": "双布局表（coremem/plugmem 的根名与子目录定义本身）",
    "openclaw_archive.py": "历史 openclaw 归档 legacy 默认路径，不影响活动根",
}


def markers(root: Path) -> list[str]:
    """一个根目录被视为「活跃」的标记（有真实数据/运行件，不只是空壳）。"""
    m = []
    for rel in ("memory", "workspace/memory"):
        d = root / rel
        if d.is_dir() and any(d.glob("2026-*.md")):
            m.append(rel + "/")
    for rel in ("data/write_ledger.jsonl", "data/chroma/chroma.sqlite3",
                "data/l1_prefix_index.json", "cli", "scripts"):
        if (root / rel).exists():
            m.append(rel)
    return m


def code_coremem_strings(path: Path) -> list[tuple[int, str]]:
    """AST 找非 docstring 的代码字符串常量里带 .coremem 的（注释/文档串不算）。"""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError as e:
        return [(-1, f"syntax error: {e}")]
    skip = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                skip.add(id(body[0].value))
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and ".coremem" in node.value and id(node) not in skip:
            hits.append((node.lineno, node.value[:100]))
    return hits


def check_roots():
    home = Path.home()
    roots = {n: home / n for n in (".coremem", ".plugmem")}
    existing = {n: r for n, r in roots.items() if r.exists() or r.is_symlink()}
    if not existing:
        print("  ℹ 未发现现有路径根（首次部署机器）")
    linked = False
    if len(existing) == 2:
        try:
            linked = roots[".coremem"].resolve() == roots[".plugmem"].resolve()
        except OSError:
            linked = False
    if linked:
        ok("~/.coremem 与 ~/.plugmem 指向同一目录（单根，安全）")
        return
    active = {n: markers(r) for n, r in existing.items() if r.exists()}
    both = [n for n, v in active.items() if v]
    if len(both) == 2:
        fail("两套路径根同时活跃且互相独立：" +
             "; ".join(f"~/{n} [{','.join(active[n])}]" for n in sorted(active)) +
             " —— 先把其中一个归档或改成符号链接（ln -s ~/.plugmem ~/.coremem 或反向）")
    else:
        for n, v in active.items():
            print(f"  ℹ ~/{n}: {'活跃 ' + ','.join(v) if v else '存在但无活跃数据'}")


def check_dest():
    if not args.dest:
        warn("未指定 --dest，跳过部署目录检查")
        return
    dest = args.dest.expanduser().resolve()
    repo = args.repo.resolve()
    manifest = [l.strip() for l in (repo / "deploy/files.manifest").read_text(encoding="utf-8").splitlines()
                if l.strip() and not l.strip().startswith("#")]
    exclude = set()
    if args.profile:
        pf = repo / "deploy/profiles" / f"{args.profile}.json"
        if pf.exists():
            exclude = set(json.loads(pf.read_text()).get("exclude", []))
    expected = [Path(p).name for p in manifest if Path(p).name not in exclude]
    if not dest.exists():
        fail(f"部署目录不存在: {dest}")
        return
    missing = [n for n in expected if not (dest / n).exists()]
    if missing:
        fail("部署目录缺文件: " + ", ".join(missing))
    else:
        ok(f"部署文件齐全（{len(expected)} 个）")

    residual = []
    for name in expected:
        f = dest / name
        if not name.endswith(".py") or not f.exists() or name in ALLOW_RESIDUAL:
            continue
        hits = code_coremem_strings(f)
        if hits:
            residual.append((name, hits[:3]))
    if residual:
        msg = "; ".join(f"{name}{h[:2]}" for name, h in residual)
        if args.profile == "plugmem-suite-cli":
            fail(f"部署后仍残留 ~/.coremem 代码字面量（profile 漏改）: {msg}")
        elif args.profile:
            warn(f"非 plugmem profile，保留 .coremem 字面量: {msg}")
        else:
            print(f"  ℹ 无 profile：.coremem 字面量（预期，coremem-local 布局）")
    else:
        ok("部署后无残留 ~/.coremem 代码字面量")

    pp = dest / "paths.py"
    if pp.exists() and args.profile == "plugmem-suite-cli":
        txt = pp.read_text(encoding="utf-8")
        if 'DEFAULT_LAYOUT = "plugmem"' in txt:
            ok('paths.py 默认布局 = plugmem（profile 改写生效）')
        else:
            fail('paths.py 的 DEFAULT_LAYOUT 未被 profile 改写为 "plugmem"')

    # 部署目录无 env 时的默认解析结果（模拟 launchd 干净环境）
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MEM_", "COREMEM_"))}
    code = (
        "import sys, json; sys.path.insert(0, %r); import paths; "
        "print(paths.layout(), paths.root()); "
        "print(json.dumps({k: str(v) for k, v in paths.all_paths().items()}, ensure_ascii=False))"
        % str(dest)
    )
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=15)
    if r.returncode:
        fail("无法导入部署后的 paths.py: " + (r.stderr or "").strip()[:200])
    else:
        lines = [l for l in r.stdout.strip().splitlines() if l]
        print("  ℹ 默认解析（无 env）:", lines[0] if lines else "?")
        if args.profile == "plugmem-suite-cli" and lines and not lines[0].startswith("plugmem "):
            fail("部署后 paths.py 默认布局不是 plugmem：" + lines[0])

    if args.profile == "plugmem-suite-cli":
        cands = [dest.parent / "config/plugmem.json", Path.home() / ".plugmem/config/plugmem.json"]
        cfg = next((p for p in cands if p.exists()), None)
        if not cfg:
            fail("找不到 PlugMem 配置 ~/.plugmem/config/plugmem.json（部署前先准备配置）")
        else:
            try:
                d = json.loads(cfg.read_text(encoding="utf-8"))
                graph = d.get("graph_id") or d.get("defaultGraphId") or d.get("graphId")
                if graph:
                    ok(f"PlugMem 配置可用（graph_id={graph}）")
                else:
                    warn(f"PlugMem 配置 {cfg} 里未找到 graph_id/defaultGraphId")
            except (OSError, ValueError) as e:
                fail(f"PlugMem 配置无法解析 {cfg}: {e}")


if args.phase in ("pre", "all"):
    print("== 路径根检查 ==")
    check_roots()
if args.phase in ("post", "all"):
    print("== 部署目录检查 ==")
    check_dest()

print()
if FAIL:
    print(f"✗ 路径体检未通过（{len(FAIL)} 项阻断）：")
    for m in FAIL:
        print("  -", m)
    sys.exit(2)
print("✅ 路径体检通过" + (f"（{len(WARN)} 项提示）" if WARN else ""))
