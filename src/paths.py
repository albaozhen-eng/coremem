#!/usr/bin/env python3
"""paths.py — 单一权威路径解析器（2026-12-23：消灭 ~/.coremem 与 ~/.plugmem 两套硬编码根）

背景：仓库代码默认 ~/.coremem/*，独立部署机的真实布局是 ~/.plugmem/*
（memory 在 workspace/memory、scripts 在 cli、plugmem 数据在 data …）。
过去靠 deploy/profiles/<name>.json 的字符串替换在部署时改写，脆弱且已多次漏改
（eval_config.py 未进 manifest、plugmem_backup.py 的 MEMORY.md、memory_health 的
PLUGMEM_DATA 被错映射到 config）。本模块是**唯一**允许出现布局表的地方：

  - 布局：环境变量 COREMEM_LAYOUT=coremem|plugmem；默认值由部署 profile 改写这一行
  - 根：环境变量 COREMEM_ROOT 可覆盖（测试/临时目录）
  - 子路径全部由根派生，调用方用 get("memory") 等取，不再散落 Path.home() / ".coremem/..."

既有的细粒度环境变量（MEM_DAILY_NOTES_DIR / MEM_DATA_DIR / MEM_MEMORY_MD …）仍由
调用方优先读取，本模块只负责「没有 env 时的默认值」。
"""
from __future__ import annotations

import os
from pathlib import Path

# ⚠️ 部署 profile 会用字符串替换改写这一行（plugmem-suite-cli → "plugmem"）。
# 不要改写法；deploy/preflight-roots.py 会校验部署副本里的默认布局。
DEFAULT_LAYOUT = "coremem"

_DEFAULT_ROOTS = {"coremem": ".coremem", "plugmem": ".plugmem"}

_SUBDIRS = {
    "coremem": {
        "memory": "memory",
        "memory_md": "MEMORY.md",
        "scripts": "scripts",
        "data": "data",
        "plugmem_data": "plugmem",
        "logs": "logs",
        "health": "health",
        "config": "config",
        "plugmem_config": "plugmem/config.json",
        "backups": "backups",
        "sessions": "sessions",
        "vault": "vault/Memory",
    },
    "plugmem": {
        "memory": "workspace/memory",
        "memory_md": "workspace/MEMORY.md",
        "scripts": "cli",
        "data": "data",
        "plugmem_data": "data",
        "logs": "logs",
        "health": "logs/health",
        "config": "config",
        "plugmem_config": "config/plugmem.json",
        "backups": "backups",
        "sessions": "sessions",
        "vault": "../memory-vault",
    },
}


def layout() -> str:
    v = os.environ.get("COREMEM_LAYOUT") or DEFAULT_LAYOUT
    return v if v in _SUBDIRS else "coremem"


def root() -> Path:
    override = os.environ.get("COREMEM_ROOT")
    if override:
        return Path(override).expanduser()
    return Path.home() / _DEFAULT_ROOTS[layout()]


def get(name: str) -> Path:
    sub = _SUBDIRS[layout()].get(name)
    if sub is None:
        raise KeyError(f"paths: unknown name {name!r} (layout={layout()})")
    return (root() / sub)


def all_paths() -> dict:
    return {k: get(k) for k in _SUBDIRS[layout()]}
