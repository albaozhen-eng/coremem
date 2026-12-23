#!/usr/bin/env python3
"""路径根与部署漏改护栏（2026-12-23）。

锁三件事：
  1. src/paths.py 单根解析：coremem / plugmem 两种布局 + COREMEM_ROOT 覆盖
  2. plugmem-suite-cli profile 部署产物：paths.py 默认布局为 plugmem、
     无残留 ~/.coremem 代码字面量（负控：人为加一行必须被 preflight 拦住）
  3. 两个根同时活跃且互相独立时 preflight 拒绝；符号链接合并后放行

运行：python3 tests/test_path_layout.py
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
PREFLIGHT = REPO / "deploy" / "preflight-roots.py"
PATCH = REPO / "deploy" / "patch_deploy.py"
FAILS = []


def check(name, cond, detail=""):
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f"：{detail}" if detail else ""))
    if not cond:
        FAILS.append(name)


def run(cmd, env=None):
    e = {k: v for k, v in os.environ.items() if k not in ("MEM_DAILY_NOTES_DIR",) and not k.startswith("COREMEM_")}
    if env:
        e.update(env)
    return subprocess.run(cmd, env=e, capture_output=True, text=True, timeout=60)


# 1. paths.py 布局
code = (
    "import sys, json; sys.path.insert(0, %r); import paths; "
    "print(json.dumps({'layout': paths.layout(), 'root': str(paths.root()), "
    "'memory': str(paths.get('memory')), 'scripts': str(paths.get('scripts')), "
    "'health': str(paths.get('health')), 'plugmem_config': str(paths.get('plugmem_config'))}))"
    % str(REPO / "src")
)
r = run([sys.executable, "-c", code], env={"HOME": "/tmp/fake-home-paths", "COREMEM_LAYOUT": "coremem"})
d = json.loads(r.stdout) if r.returncode == 0 else {}
check("coremem 布局：memory=~/ .coremem/memory", d.get("memory") == "/tmp/fake-home-paths/.coremem/memory", str(d))
check("coremem 布局：plugmem_config=~/.coremem/plugmem/config.json",
      d.get("plugmem_config") == "/tmp/fake-home-paths/.coremem/plugmem/config.json", str(d))

r = run([sys.executable, "-c", code], env={"HOME": "/tmp/fake-home-paths", "COREMEM_LAYOUT": "plugmem"})
d = json.loads(r.stdout) if r.returncode == 0 else {}
check("plugmem 布局：memory=~/.plugmem/workspace/memory", d.get("memory") == "/tmp/fake-home-paths/.plugmem/workspace/memory", str(d))
check("plugmem 布局：scripts=~/.plugmem/cli", d.get("scripts") == "/tmp/fake-home-paths/.plugmem/cli", str(d))
check("plugmem 布局：health=~/.plugmem/logs/health", d.get("health") == "/tmp/fake-home-paths/.plugmem/logs/health", str(d))
check("plugmem 布局：plugmem_config=~/.plugmem/config/plugmem.json",
      d.get("plugmem_config") == "/tmp/fake-home-paths/.plugmem/config/plugmem.json", str(d))
r = run([sys.executable, "-c", code], env={"HOME": "/tmp/fake-home-paths", "COREMEM_LAYOUT": "plugmem", "COREMEM_ROOT": "/tmp/custom-root"})
check("COREMEM_ROOT 覆盖根目录", "/tmp/custom-root" in (r.stdout or ""), r.stdout.strip())

# 2. 部署产物 + post 体检
with tempfile.TemporaryDirectory(prefix="layout-deploy-") as td:
    td = Path(td)
    home = td / "home"
    dest = home / ".plugmem" / "cli"
    (home / ".plugmem" / "config").mkdir(parents=True)
    (home / ".plugmem" / "config" / "plugmem.json").write_text(json.dumps({"defaultGraphId": "brian-main"}))
    r = run([sys.executable, str(PATCH), str(REPO), str(dest), "--profile", "plugmem-suite-cli"], env={"HOME": str(home)})
    check("patch_deploy 成功", r.returncode == 0, (r.stderr or r.stdout)[-200:])
    ptxt = (dest / "paths.py").read_text()
    check("部署后 paths.py 默认布局 = plugmem", 'DEFAULT_LAYOUT = "plugmem"' in ptxt)
    r = run([sys.executable, str(PREFLIGHT), "--repo", str(REPO), "--dest", str(dest),
             "--profile", "plugmem-suite-cli", "--phase", "post"], env={"HOME": str(home)})
    check("post 体检通过（无漏改）", r.returncode == 0, (r.stdout or "")[-300:])
    btxt = (dest / "plugmem_backup.py").read_text()
    check("部署后 plugmem_backup.py 走 paths 解析（不再硬编码 MEMORY.md 路径）",
          all(k in btxt for k in ("_paths.get(\"memory_md\")", "_paths.get(\"plugmem_data\")", "_paths.get(\"backups\")")),
          "缺少 paths.get 调用")
    # 负控：人为塞一行未替换路径 → 必须 fail
    with open(dest / "mo_common.py", "a") as f:
        f.write('\n_BAD = Path.home() / ".coremem/memory"\n')
    r = run([sys.executable, str(PREFLIGHT), "--repo", str(REPO), "--dest", str(dest),
             "--profile", "plugmem-suite-cli", "--phase", "post"], env={"HOME": str(home)})
    check("负控：残留 .coremem 代码字面量被拦", r.returncode == 2 and "mo_common.py" in (r.stdout or ""),
          f"rc={r.returncode}")

# 3. pre 体检：双根同时活跃 → 拒；符号链接合并 → 放行
with tempfile.TemporaryDirectory(prefix="layout-roots-") as td:
    home = Path(td)
    (home / ".coremem" / "memory").mkdir(parents=True)
    (home / ".coremem" / "memory" / "2026-12-01.md").write_text("x")
    (home / ".plugmem" / "data").mkdir(parents=True)
    (home / ".plugmem" / "data" / "write_ledger.jsonl").write_text('{"x":1}\n')
    r = run([sys.executable, str(PREFLIGHT), "--repo", str(REPO), "--phase", "pre"], env={"HOME": str(home)})
    check("双根独立且活跃 → pre 拒", r.returncode == 2, f"rc={r.returncode}")
    import shutil
    shutil.rmtree(home / ".coremem")
    os.symlink(home / ".plugmem", home / ".coremem")
    r = run([sys.executable, str(PREFLIGHT), "--repo", str(REPO), "--phase", "pre"], env={"HOME": str(home)})
    check("符号链接合并为单根 → pre 放行", r.returncode == 0, (r.stdout or "")[-200:])

print()
print("全部通过" if not FAILS else f"失败 {len(FAILS)}: {FAILS}")
sys.exit(1 if FAILS else 0)
