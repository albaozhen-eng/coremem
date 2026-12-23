#!/usr/bin/env python3
from __future__ import annotations

"""记忆系统全局心跳（W1）
单一探针：只读，不改任何现有链路。
输出 ~/.coremem/health/memory-health.json + 一行人类可读摘要。
退出码：0=全绿/黄，2=有红灯。
"""
import hashlib
import json
import os
import re
import statistics
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mo_common  # noqa: E402  （P0 新增）
import paths as _paths  # noqa: E402  （单一权威路径解析器）

HOME = Path.home()
SCRIPTS_DIR = _paths.get("scripts")
GOLDEN_DIR = mo_common.GOLDEN_DIR  # 与 mo_common 共用路径（支持环境变量覆盖，便于测试）
OUT_DIR = Path(os.environ.get("MEM_CHECKUP_HEALTH_DIR", str(_paths.get("health"))))
OUT = OUT_DIR / "memory-health.json"

CAPTURE_LOG = _paths.get("logs") / "memory_capture_30m.log"
WD_STATE = _paths.get("logs") / "plugmem-watchdog.json"
MEMORY_MD = _paths.get("memory_md")
BUFFER = _paths.get("data") / "memory_buffer.jsonl"
def _plugmem_err_path():
    # coremem layout: PlugMem service keeps its own root at ~/.plugmem/logs;
    # plugmem layout: logs live under the single root.
    if _paths.layout() == "plugmem":
        return _paths.get("logs") / "service.err.log"
    env = os.environ.get("MEM_PLUGMEM_ERR")
    return Path(env) if env else Path.home() / ".plugmem" / "logs" / "service.err.log"


PLUGMEM_ERR = _plugmem_err_path()
PLUGMEM_DATA = _paths.get("plugmem_data")
MEMORY_DIR = mo_common.MEMORY_DIR  # 统一路径源
EVAL_DIR = MEMORY_DIR

NOW = time.time()


def age_h(path: Path) -> float | None:
    try:
        return (NOW - path.stat().st_mtime) / 3600
    except OSError:
        return None


def check(cid, label, age, warn, red, detail="", unit="h"):
    level = "green"
    if age is not None and age >= red:
        level = "red"
    elif age is not None and age >= warn:
        level = "yellow"
    if age is None:
        level, age = "red", None
    return {
        "id": cid,
        "label": label,
        "level": level,
        "value": None if age is None else round(age, 1),
        "unit": unit,
        "warn_at": warn,
        "red_at": red,
        "detail": detail,
    }


CAPTURE_STATE = mo_common.DATA_DIR / "memory_capture_state.json"


def probe_capture():
    """Prefer structured last-success state; fall back to log mtime for old installs."""
    try:
        state = json.loads(CAPTURE_STATE.read_text(encoding="utf-8"))
        last = state.get("capture_last") or {}
        if last.get("success_at"):
            try:
                dt = datetime.fromisoformat(last["success_at"])
                age = (datetime.now().astimezone() - dt.astimezone()).total_seconds() / 3600
            except (TypeError, ValueError):
                age = None
            detail = (f"最近成功捕获 {last.get('success_at')}"
                      f"（processed={last.get('processed', 0)}, facts={last.get('facts', 0)}）")
            c = check("capture", "捕获心跳（30min job）", age, 1.5, 6, detail)
            if last.get("stopped_on_failure") or int(last.get("failure_streak") or 0) >= 3:
                c["level"] = "red"
                c["detail"] = f"最近一次捕获连续失败停止：{detail}"
            return c
    except (OSError, ValueError, TypeError):
        pass
    a = age_h(CAPTURE_LOG)
    return check("capture", "捕获心跳（30min job）", a, 1.5, 6, "memory_capture_30m.log 的 mtime")


def probe_l1():
    """L1 是事实 SoT：今天或昨天的笔记必须存在且在更新。"""
    today = datetime.now().astimezone()
    cands = [MEMORY_DIR / f"{today:%Y-%m-%d}.md",
             MEMORY_DIR / f"{(today - timedelta(days=1)):%Y-%m-%d}.md"]
    for p in cands:
        if p.exists():
            return check("l1", "L1 每日笔记（SoT）", age_h(p), 26, 50, p.name, unit="h")
    return check("l1", "L1 每日笔记（SoT）", None, 26, 50, "今天和昨天都没有笔记")


def probe_auto_retired():
    """AUTO 区块已于 2026-10-19 退役；若有人把它写回来，这里会变黄。"""
    try:
        text = MEMORY_MD.read_text(errors="ignore")
    except OSError as e:
        return check("auto", "AUTO 退役状态", None, 1, 2, f"读不到：{e}")
    has_stamp = bool(re.search(r"自动同步：\d{4}-\d{2}-\d{2}T", text))
    level = "yellow" if has_stamp else "green"
    return {"id": "auto", "label": "AUTO 退役状态", "level": level,
            "value": 1 if has_stamp else 0, "unit": "处",
            "warn_at": 1, "red_at": None,
            "detail": "检测到自动同步戳，AUTO 可能被写回" if has_stamp else "已退役，仅保留标记位"}


def probe_buffer():
    """P3：缓冲区积压。

    原先只看条数（warn 6 / red 30）—— 于是「1 条卡了 7 天」永远是绿的。
    现在同时看**最老条目的年龄**：正常情况 30min 内就该被重试掉。
    """
    lines = []
    try:
        lines = [l for l in BUFFER.read_text(errors="ignore").splitlines() if l.strip()]
    except OSError:
        lines = []
    n = len(lines)

    oldest_h = None
    for l in lines:
        try:
            ts = json.loads(l).get("timestamp")
            if not ts:
                continue
            dt = datetime.fromisoformat(ts)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
            age = (datetime.now().astimezone() - dt).total_seconds() / 3600
            oldest_h = age if oldest_h is None else max(oldest_h, age)
        except (ValueError, TypeError):
            continue
    oldest_h = round(oldest_h, 1) if oldest_h is not None else None

    level = "green"
    if oldest_h is not None:
        if oldest_h >= 72:
            level = "red"
        elif oldest_h >= 24:
            level = "yellow"
    if n >= 30:
        level = "red"
    elif n >= 6 and level == "green":
        level = "yellow"

    detail = f"{n} 条积压"
    if oldest_h is not None:
        detail += f" · 最老 {oldest_h} 小时"
    return {"id": "buffer", "label": "写入缓冲区积压", "level": level, "value": n,
            "unit": "条", "warn_at": 6, "red_at": 30, "detail": detail,
            "oldest_age_hours": oldest_h}


def probe_consolidation():
    """err log 无时间戳 → 用「自上次心跳以来的新增失败数」做增量探针。
    状态存在 ~/.coremem/health/.consolidation-count，避免重扫全量日志。"""
    state_file = OUT_DIR / ".consolidation-count"
    try:
        total = 0
        with PLUGMEM_ERR.open(errors="ignore") as f:
            for line in f:
                if "failed, skipped" in line:
                    total += 1
    except OSError:
        return check("consolidation", "PlugMem 巩固（新增跳过）", None, 0, 1, "读不到 err log")

    try:
        prev = int(state_file.read_text().strip())
    except (OSError, ValueError):
        prev = total  # 首次运行只记基线，不报红
    delta = total - prev if total >= prev else 0  # 日志轮转则归零
    state_file.write_text(str(total))

    level = "green" if delta == 0 else ("red" if delta > 20 else "yellow")
    return {
        "id": "consolidation",
        "label": "PlugMem 巩固（新增 merge 跳过）",
        "level": level,
        "value": delta,
        "unit": "次/15min",
        "warn_at": 1,
        "red_at": 20,
        "detail": f"累计 {total} 次",
    }


def probe_eval():
    """评测新鲜度：优先看 weekly golden 门禁（health/golden.json），退回旧 karpathy-eval 产物。"""
    gj = HOME / ".coremem/health/golden.json"
    try:
        d = json.loads(gj.read_text())
        ts = datetime.fromisoformat(d["generated_at"]).astimezone(timezone.utc)
        age = (datetime.now(timezone.utc) - ts).total_seconds() / 3600
        c = check("eval", "golden 门禁最近运行", age, 192, 336,
                  f"{d.get('current')}% vs 基线 {d.get('baseline')}%（门禁 {d.get('overall')}）", unit="h")
        # 复核指出：此前只看新鲜度，门禁判红也不会让这里变红 —— 门禁形同虚设。
        # 现在把整体级别一并考虑（红/黄都要冒出来）。
        _g = d.get("overall")
        if _g == "red":
            c["level"] = "red"
            c["detail"] += f"；门禁判定：{d.get('line')}"
        elif _g == "yellow" and c["level"] == "green":
            c["level"] = "yellow"
            c["detail"] += f"；门禁判定：{d.get('line')}"
        return c
    except Exception:
        pass
    files = [p for p in EVAL_DIR.glob("memory-karpathy-eval-*.md")] if EVAL_DIR.exists() else []
    if not files:
        return check("eval", "评测最近运行", None, 192, 336, "无任何评测产物")
    latest = max(files, key=lambda p: p.stat().st_mtime)
    return check("eval", "评测最近运行", age_h(latest), 192, 336, latest.name, unit="h")


def probe_backup():
    """L2 语义图快照：~/.coremem/backups/plugmem/<YYYY-MM-DD>/，优先读 snapshot.json"""
    root = HOME / ".coremem/backups/plugmem"
    snaps = [d for d in root.iterdir() if d.is_dir()] if root.exists() else []
    if not snaps:
        return check("backup", "L2 语义图快照", None, 48, 96, f"{root} 下无快照")

    def snap_time(d: Path):
        marker = d / "snapshot.json"
        try:
            return datetime.fromisoformat(json.loads(marker.read_text())["created_at"])
        except Exception:
            try:
                return datetime.strptime(d.name, "%Y-%m-%d").astimezone()
            except ValueError:
                return datetime.fromtimestamp(d.stat().st_mtime).astimezone()

    latest = max(snaps, key=snap_time)
    ts = snap_time(latest).astimezone(timezone.utc)
    age = (datetime.now(timezone.utc) - ts).total_seconds() / 3600
    return check("backup", "L2 语义图快照", age, 48, 96,
                 f"最新 {latest.name}（共 {len(snaps)} 份）", unit="h")


def probe_plugmem():
    try:
        with urllib.request.urlopen("http://127.0.0.1:8089/api/v1/health", timeout=5) as r:
            d = json.loads(r.read())
        ok = all(d.get(k) for k in ("llm_available", "embedding_available", "chroma_available"))
        return {"id": "plugmem", "label": "PlugMem 服务", "level": "green" if ok else "red",
                "value": None, "unit": "", "warn_at": None, "red_at": None,
                "detail": json.dumps(d, ensure_ascii=False)}
    except Exception as e:  # noqa: BLE001
        return {"id": "plugmem", "label": "PlugMem 服务", "level": "red",
                "value": None, "unit": "", "warn_at": None, "red_at": None, "detail": str(e)}



# ============ P0 新增探针 ============

def _recall_l1(query: str):
    """只取 L1 层的检索结果（canary 用）。失败返回 None。"""
    try:
        p = subprocess.run(["python3", str(SCRIPTS_DIR / "memory_recall.py"), "all", query, "--json"],
                           capture_output=True, text=True, timeout=90, cwd=str(SCRIPTS_DIR))
        if p.returncode != 0 or not p.stdout.strip():
            return None
        return (json.loads(p.stdout).get("layers") or {}).get("l1") or []
    except Exception:  # noqa: BLE001
        return None


def _canary_queries(n=5):
    """从最新的每日笔记里确定性抽 n 行，用行内稀有词做 canary 查询。"""
    files = mo_common.daily_files()
    out = []
    for f in files[:3]:
        for i, line in enumerate(mo_common.read_lines(f), 1):
            t = line.strip()
            if len(t) < 24 or t.startswith("#"):
                continue
            words = [w for w in re.findall(r"[A-Za-z0-9_.\-]{4,}|[\u4e00-\u9fff]{3,}", t)
                     if not re.match(r"^\d+$", w)]
            if len(words) < 2:
                continue
            seed = int(hashlib.sha256(f"{f.name}:{i}".encode()).hexdigest()[:8], 16)
            words.sort(key=lambda w: (-len(w), w))
            picked = words[:2]
            out.append({"ref": f"{f.name}:{i}", "sha": mo_common.line_sha(t),
                        "text": t, "query": " ".join(picked), "seed": seed})
        if len(out) >= n:
            break
    out.sort(key=lambda x: x["seed"])
    return out[:n]


def probe_provenance():
    """P0-M2：L1 层的行号回指完整性（canary 查询）。"""
    canaries = _canary_queries(5)
    if not canaries:
        return mo_common.check("provenance", "L1 行号回指（canary）", "green", None, "",
                               "无可用每日笔记，跳过", record_only=True)
    returned = with_ref = resolvable = verbatim = canary_hit = 0
    probe_error = None
    for c in canaries:
        items = _recall_l1(c["query"])
        if items is None:
            probe_error = "memory_recall 调用失败"
            break
        for r in items:
            returned += 1
            ref = r.get("file") or ""
            if not mo_common.parse_ref(ref):
                continue
            with_ref += 1
            src = mo_common.resolve(ref)
            if src is None:
                continue
            resolvable += 1
            got = r.get("content") or ""
            if mo_common.line_sha(src) == mo_common.line_sha(got):
                verbatim += 1
            elif got.rstrip().endswith("…"):
                # 2026-11-11 审计：检索层对长行截 600 字加 … 是预期行为，
                # 原探针拿截断文本比全文 sha → 长行永远「不一致」（78.9% 假警报）。
                # 改验截断部分与源行前缀逐字一致。
                prefix = mo_common.norm(got.rstrip()[:-1])
                if prefix and mo_common.norm(src).startswith(prefix):
                    verbatim += 1
        for r in items:
            if mo_common.parse_ref(r.get("file") or "") and \
               mo_common.line_sha(mo_common.resolve(r.get("file")) or "") == c["sha"]:
                canary_hit += 1
                break
    if probe_error:
        # 复核指出：最常见的故障（检索崩/超时）此前给 record_only 绿灯 = 静默失效。
        return {"id": "provenance", "label": "L1 行号回指（canary）", "level": "red",
                "value": None, "unit": "", "warn_at": None, "red_at": None,
                "detail": f"canary 检索失败，无法核验回指：{probe_error}"}
    presence = round(100 * with_ref / returned, 1) if returned else None
    resv = round(100 * resolvable / with_ref, 1) if with_ref else None
    verb = round(100 * verbatim / resolvable, 1) if resolvable else None
    level = "green"
    if presence is not None and presence < 100:
        level = "red" if presence < 98 else "yellow"
    if resv is not None and resv < 100:
        level = "red" if resv < 98 else ("yellow" if level == "green" else level)
    # 复核指出：presence/resolvability 由 L1 的 ref 格式保证，结构性不可能失败 ——
    # 于是这条探针此前永远绿。让 canary 命中率参与判级，它才真的能响。
    n_can = len(canaries)
    if n_can and canary_hit == 0:
        level = "red"
    elif n_can and canary_hit < n_can / 2 and level == "green":
        level = "yellow"
    return mo_common.check(
        "provenance", "L1 行号回指（canary）", level,
        presence, "%", 
        f"ref存在 {presence}% ({with_ref}/{returned}) · 可解析 {resv}% · 逐字一致 {verb}% · canary命中 {canary_hit}/{len(canaries)}",
        warn_at=100, red_at=98)


def probe_sot_guard():
    """P0：单一事实源守卫（第③④项；①②属 P1）。"""
    probs = []
    # ③ golden 资产不能进入任何可检索层。
    # L1 用的是 MEMORY_DIR.glob("*.md")（非递归），所以 golden/ 子目录本身安全；
    # 真正的隐患是「golden 目录里存在看起来像每日笔记的文件」——一旦 glob 变成
    # 递归、或目录被移动，它就会立刻被当成事实源扫进来。这里做绊线。
    try:
        if GOLDEN_DIR.resolve() == mo_common.MEMORY_DIR.resolve():
            probs.append("golden 目录与 L1 目录同一层，会被直接扫描")
        dated = [f.name for f in GOLDEN_DIR.glob("*.md") if mo_common.DAILY_RE.match(f.name)]
        if dated:
            probs.append("golden 目录含疑似每日笔记文件 {}（glob 一旦递归即泄漏）".format(",".join(dated[:3])))
        scanned = {x.name for x in mo_common.daily_files()}
        leak = [f.name for f in GOLDEN_DIR.glob("*.md") if f.name in scanned]
        if leak:
            probs.append("golden 文件已在 L1 扫描集中：{}".format(",".join(leak[:3])))
    except OSError:
        pass
    facts = MEMORY_DIR / "unified-facts.jsonl"
    if facts.exists():
        try:
            gj = json.loads((GOLDEN_DIR / "golden-v0.json").read_text())
            qs = [it[2] for it in gj][:40]
            blob = facts.read_text(errors="ignore")
            leak = sum(1 for q in qs if mo_common.norm(q)[:20] in mo_common.norm(blob))
            if leak:
                probs.append(f"unified-facts 含 {leak} 条 golden 题干文本")
        except Exception:  # noqa: BLE001
            pass
    # ④ AUTO 退役状态
    try:
        if re.search(r"自动同步：\d{4}-\d{2}-\d{2}T", MEMORY_MD.read_text(errors="ignore")):
            probs.append("AUTO 自动同步戳被写回")
    except OSError:
        pass
    level = "red" if probs else "green"
    return mo_common.check("sot_guard", "单一事实源守卫", level, len(probs), "处",
                           "；".join(probs) if probs else "golden 未进检索层；AUTO 仍退役")


def _anchor_search_paths(fname):
    """锚点文件可能不在 L1 目录里。MEMORY.md 就在 memory/ 的上一层
    （coremem 架构里 L3=编译缓存不在 L1 目录内），所以要多找几处。"""
    md = mo_common.MEMORY_DIR
    cands = [md / fname, md.parent / fname]
    extra = os.environ.get("MEM_MEMORY_MD")
    if extra:
        cands.append(Path(extra))
    return cands


def _file_lines(fname, cache):
    """取锚点文件的全部行（多路径查找），带缓存。空列表 = 文件真的找不到。"""
    if fname not in cache:
        lines = []
        for cand in _anchor_search_paths(fname):
            if cand.name == fname and cand.exists():
                lines = mo_common.read_lines(cand)
                break
        cache[fname] = lines
    return cache[fname]


def _line_at(fname, n, cache):
    """按 (文件, 行号) 取行文本。文件不存在或行号越界都返回 None ——
    调用方要区分这两者时用 _file_lines()。"""
    lines = _file_lines(fname, cache)
    return lines[n - 1] if 1 <= n <= len(lines) else None


def probe_anchor_drift():
    """P2-M2d：黄金集锚点完整性（行号漂移检测）。

    结构性变更（退役/迁移/改口径）或人工编辑 L1 之后，锚点的 `文件:行号` 会失效。
    README 里写着「改结构后先检查锚点是否还存在」，这条探针把它自动化。

    判定粒度是「题」而不是「单个锚点」—— 一道题列多个锚点时，任一锚点能对上即算在位。
      ok     锚点行仍在原位且含应命中 token
      drifted 原位对不上，但在 ±50 行内找得到 → 行号漂了，题目需要修
      lost    完全找不到 → 内容已消失或锚点本来就不对
    """
    golden_file = Path(os.environ.get("MEM_GOLDEN_SET", GOLDEN_DIR / "golden-v0.json"))
    try:
        items = json.loads(golden_file.read_text())
    except (OSError, ValueError) as e:
        return mo_common.check("anchor_drift", "黄金集锚点完整性", "green", None, "",
                               f"读不到黄金集：{e}", record_only=True)

    cache = {}
    ok = drifted = lost = 0
    file_missing = set()
    bad = []
    for gid, typ, _q, anchors, tokens, _kw in items:
        if typ == "R" or not anchors or not tokens:
            continue
        refs = [a for a in anchors if mo_common.parse_ref(a)]
        if not refs:
            continue                      # 锚点不是 file:line（如 filesystem:...），跳过

        def line_matches(text):
            return bool(text) and all(t.lower() in text.lower() for t in tokens)

        # 先区分「文件找不到」与「行号越界/内容不在原位」
        missing = [mo_common.parse_ref(a)[0] for a in refs
                   if not _file_lines(mo_common.parse_ref(a)[0], cache)]
        if missing:
            file_missing.update(missing)
            lost += 1
            continue
        if any(line_matches(_line_at(*mo_common.parse_ref(a), cache)) for a in refs):
            ok += 1
            continue
        # 原位对不上 → 找 ±50 行
        found = False
        for a in refs:
            f, n = mo_common.parse_ref(a)
            for d in range(1, 51):
                if any(line_matches(_line_at(f, m, cache)) for m in (n - d, n + d)):
                    found = True
                    break
            if found:
                break
        if found:
            drifted += 1
            if len(bad) < 4:
                bad.append(f"{gid}@漂移")
        else:
            lost += 1
            if len(bad) < 4:
                bad.append(f"{gid}@丢失")

    total = ok + drifted + lost
    level = "red" if lost else ("yellow" if drifted else "green")
    detail = f"{golden_file.name} 在位 {ok}/{total} · 漂移 {drifted} · 丢失 {lost}"
    if file_missing:
        detail += f" · 文件缺失 {sorted(file_missing)}"
    if bad:
        detail += f" · {','.join(bad)}"
    return mo_common.check("anchor_drift", "黄金集锚点完整性", level, ok, "题", detail)


def probe_dup_guard():
    """P3：写入落地核验（抽样最近账本）。

    P3 发现写入路径有**双向歧义**：
      B1 报失败但其实已生效 → 重试即重复
      B2 报成功但其实没落地 → 静默丢记忆（实测账本里就有 1 例）
    账本自己记的是「声明成功」，所以不能只看账本。这里按 session_id 回查实际节点数：
      count >= 1 → 已落地
      count == 0 → 声明成功却没落地（丢）
      count >  1 → 重复
    """
    # 复核指出：只看最近 10 条 → 一条 missing 在再写入 10 条后自动移出窗口，
    # **告警自己消失、无需任何确认**。改为把未确认的 missing 累积在一个状态文件里，
    # 只有维护流程显式确认才会清除。
    STATE = OUT_DIR / ".unacked-missing.json"
    rows = mo_common.read_jsonl(mo_common.LEDGER)
    sample = [r for r in rows if r.get("l2_session_id")][-10:]
    try:
        unacked = json.loads(STATE.read_text()) if STATE.exists() else {}
    except (OSError, ValueError):
        unacked = {}
    def _ret(r):
        return r.get("l2_status") == "ack" or any(m in (r.get("note") or "") for m in ("removed", "retired"))

    # 每个 (ref, sha) 最近一次确认/退役的时间。2026-12-23：必须按 sha 精确定位
    # 到那一条缺失事件 —— 只按 ref 会误豁免同一行号后来变了的内容（sha 变了）。
    ack_ts = {}
    legacy_ack_ts = {}
    for r in rows:
        if r.get("ref") and _ret(r):
            _sha = r.get("sha") or ""
            if _sha:
                _k = (r["ref"], _sha)
                if r.get("ts", "") > ack_ts.get(_k, ""):
                    ack_ts[_k] = r.get("ts", "")
            elif any(m in (r.get("note") or "") for m in ("removed", "retired")):
                # 兼容 2026-12-23 之前 --ack-missing 留下的无 sha 行（note 含 retired）
                legacy_ack_ts[r["ref"]] = max(legacy_ack_ts.get(r["ref"], ""), r.get("ts", ""))
    for r in rows:
        if r.get("l2_status") in ("missing",) and r.get("ref") and not _ret(r):
            # seen 取该 ref **最近一次**缺失的时间，确认必须晚于它才算数
            prev = unacked.get(r["ref"])
            if prev is None or r.get("ts", "") > prev.get("seen", ""):
                unacked[r["ref"]] = {"sha": r.get("sha"), "seen": r.get("ts", "")}
    # 已被维护流程标为退役的条目移出未确认集合 —— 只认**晚于**该次缺失、且
    # sha 相同的确认；否则同一 ref 以后再次缺失 / 内容被改（sha 变）会被旧的确认行静默掉。
    for r in rows:
        _u = unacked.get(r.get("ref"))
        if not (_u and _ret(r) and r.get("ts", "") >= _u.get("seen", "")):
            continue
        _sha = r.get("sha") or ""
        _legacy = (not _sha) and any(m in (r.get("note") or "") for m in ("removed", "retired"))
        if _sha == (_u.get("sha") or "") or _legacy:
            unacked.pop(r["ref"], None)
    # Latest verified state wins: a later ok proves the write landed, so an earlier
    # missing entry must not remain a permanent red alert. A newer missing still wins.
    latest = {}
    for i, r in enumerate(rows):
        ref = r.get("ref")
        if ref and r.get("l2_status"):
            key = (str(r.get("ts") or ""), i)
            if ref not in latest or key > latest[ref][0]:
                latest[ref] = (key, r)
    for ref in list(unacked):
        cur = latest.get(ref, (None, None))[1]
        if cur and cur.get("l2_status") == "ok":
            unacked.pop(ref, None)
    try:
        STATE.write_text(json.dumps(unacked, ensure_ascii=False, indent=1))
    except OSError:
        pass
    # 注意：上面这次写盘发生在「逐行回查」之前，所以现场新发现的缺失必须**再写一次**，
    # 否则本次运行新发现的条目要等到下次运行才落盘（复核第三轮指出了这一点）。
    if not sample:
        if unacked:
            return {"id": "dup_guard", "label": "写入落地核验", "level": "red",
                    "value": len(unacked), "unit": "条", "warn_at": None, "red_at": None,
                    "detail": f"尚无样本可回查，但**未确认的缺失累计 {len(unacked)} 条**"}
        return mo_common.check("dup_guard", "写入落地核验", "green", None, "",
                               "账本尚无带 session_id 的记录", record_only=True)
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from plugmem_config import session_status
    except Exception as e:  # noqa: BLE001
        # 复核指出：import 失败时给 record_only 绿灯 = 静默失效。
        # 拿不到核验能力本身就是问题（例如仓库单独部署缺 plugmem_config.py）。
        return {"id": "dup_guard", "label": "写入落地核验",
                "level": "red" if unacked else "yellow",
                "value": None, "unit": "", "warn_at": None, "red_at": None,
                "detail": f"核验能力不可用（session_status 导入失败）：{e}"}

    ok = lost = dup = unknown = 0
    bad = []
    hints = []
    for r in sample:
        _ref = r.get("ref")
        _cur = latest.get(_ref, (None, None))[1] if _ref else None
        # 账本 ok = 写入时已用 /sessions/<sid> 验证过 count>=1（482c34e 起），故可信任；
        # 这条跳过仅用于「同 ref 后面还有一条更新的 ok」→ 旧 missing 不再告警。
        if (_cur and _cur.get("l2_status") == "ok"
                and str(_cur.get("ts") or "") >= str(r.get("ts") or "")):
            ok += 1
            continue
        cnt, err = session_status(r["l2_session_id"])
        if cnt is None:
            unknown += 1
            continue
        # 曾经把这里按 l2_status == dedup_skipped 豁免（当作"预期去重"）。复核指出：
        # 客户端拿不出相似度证据，那个标签会把真实静默丢失一并掩盖。
        # 现在一律按「缺失」计并告警；如果账本带了 dup_candidates 线索，附在详情里供人判断。
        if cnt == 0 and (r.get("ts", "") <= ack_ts.get((r.get("ref"), r.get("sha") or ""), "")
                         or r.get("ts", "") <= legacy_ack_ts.get(r.get("ref"), "")):
            ok += 1; continue   # 已确认（--ack-missing）：按 (ref, sha) + 时间范围豁免（兼容旧无 sha ack）
        if cnt == 0:
            lost += 1
            # 复核指出（第三轮）：原先只把账本里 l2_status=="missing" 的行收进累积集合，
            # 而「现场回查发现 count==0」这条路径不入 —— 恰是当初要修的那个洞。
            if r.get("ref"):
                unacked[r["ref"]] = {"sha": r.get("sha"), "seen": r.get("ts", ""), "src": "runtime"}
            hint = r.get("dup_candidates")
            if hint is not None and len(hints) < 3:
                hints.append(f"{r['ref']}:候选{hint}")
            if len(bad) < 3:
                bad.append(f"{r['ref']}@缺失")
        elif cnt > 1:
            dup += 1
            if len(bad) < 3:
                bad.append(f"{r['ref']}@重复x{cnt}")
        else:
            ok += 1
    level = "red" if (lost or dup or unacked) else "green"
    detail = f"抽样 {len(sample)} 条：落地 {ok} · 缺失 {lost} · 重复 {dup}"
    if unacked:
        detail += f" · **未确认的缺失累计 {len(unacked)} 条**（{','.join(list(unacked)[:3])}）"

    if hints:
        detail += f" · 近似候选线索 {';'.join(hints)}"
    if unknown:
        detail += f" · 未判定 {unknown}"
    if bad:
        detail += f" · {','.join(bad)}"
    # 注：missing 无法在客户端区分「被去重」与「真丢」，所以一律告警；
    # dup_candidates 只是线索，不作为豁免依据。
    try:
        STATE.write_text(json.dumps(unacked, ensure_ascii=False, indent=1))
    except OSError:
        pass
    return mo_common.check("dup_guard", "写入落地核验", level, lost + dup, "条", detail)


def probe_kis():
    """P2-M6d：KIS 自检（读 golden/reports/kis-*.json）。

    最近两份结果做 McNemar 精确检验：
      显著退化（Δ≤−3 且 p<0.05）→ 红；仅趋势（|Δ|≥3 但不显著）→ 黄；否则绿。
    另做陈旧检测：超过 8 天没跑 → 黄；超过 15 天 → 红。
    KIS 是自指集合，只做前后成对比较，不与黄金集比绝对值。
    """
    rep_dir = GOLDEN_DIR / "reports"
    files = sorted(rep_dir.glob("kis-*.json")) if rep_dir.exists() else []
    if not files:
        return mo_common.check("kis", "KIS 自检（300 题）", "green", None, "",
                               "尚无 KIS 运行结果（等第一次周更）", record_only=True)
    try:
        latest = json.loads(files[-1].read_text())
    except (OSError, ValueError) as e:
        return mo_common.check("kis", "KIS 自检（300 题）", "green", None, "",
                               f"读不到最近结果：{e}", record_only=True)

    age_days = round((time.time() - files[-1].stat().st_mtime) / 86400, 1)
    cur_l3 = latest.get("kis_recall_layer3")
    cur_g3 = latest.get("kis_recall_l1top3")
    detail = f"layer3 {cur_l3}% / l1top3 {cur_g3}%（{latest.get('n_ok')} 题，{age_days} 天前）"

    level = "green"
    if age_days >= 15:
        level = "red"
    elif age_days >= 8:
        level = "yellow"

    if len(files) >= 2:
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import kis_eval as _ke
            prev = json.loads(files[-2].read_text())
            cmp_ = _ke.compare_maps(prev, latest, "hit_layer3")
            if cmp_ and "error" in cmp_:
                detail += f" · 未做比较：{cmp_['error']}"
            elif cmp_:
                b, c, p_ = cmp_["regressed"], cmp_["improved"], cmp_["p"]
                detail += f" · 对上次：退步 {b}/进步 {c}，Δ{cmp_['delta']:+}，p={p_:.3g}"
                if cmp_["delta"] <= -3 and p_ < 0.05 and level != "red":
                    level = "red"
                    detail += " → 显著退化"
                elif abs(cmp_["delta"]) >= 3 and level == "green":
                    level = "yellow"
                    detail += " → 仅趋势"
        except Exception as e:  # noqa: BLE001
            detail += f" ·（成对比较失败：{type(e).__name__}）"

    return mo_common.check("kis", "KIS 自检（300 题）", level, cur_l3, "%", detail,
                           warn_at=8, red_at=15)


def probe_unresolved():
    """持久未决集合（2026-11-17，四模型独立复核一致要求）。

    为什么新增：probe_write_fidelity 的 sample 是**近 24h 滚动窗口**，
    任何超过 24h 的失败写入会**永久隐形**。实测账本里 5 条最新状态仍为 failed
    （10-30 / 11-15 / 11-16），窗口滑过后探针显示 100% 绿 ——
    这就是历史教训「告警自己消失」的活体重演。

    本探针不用窗口、不用百分比，扫**全量账本**按 ref 归约到最新状态，分成两类：
      data_loss     : L1 解析不到 或 sha 不符 → 事实源真丢，零容忍
      index_pending : L1 已核验但 L2 状态非 ok → 索引待补，**不是数据丢失**
    只有**正向核验通过**才移出集合；不因时间、不因后续成功写入、不因重启而消失。
    """
    rows = mo_common.read_jsonl(mo_common.LEDGER)
    if not rows:
        return {**mo_common.check("unresolved", "未决集合（全量账本）", "green", 0, "条",
                                  "账本尚无数据", record_only=True),
                "source_verification_failed": {"count": 0, "sample_refs": []},
                "index_pending": {"count": 0, "sample_refs": []}}
    latest = {}
    for r in rows:
        ref = r.get("ref")
        if ref and r.get("l2_status"):
            prev = latest.get(ref)
            if prev is None or (r.get("ts") or "") >= (prev.get("ts") or ""):
                latest[ref] = r
    retired = {r.get("ref") for r in rows
               if "retired" in (r.get("note") or "") or "removed" in (r.get("note") or "")}
    # 2026-12-23：ack 只按 (ref, sha) 豁免，且只对确认时刻之前的缺失生效。
    # 原实现按 ref 永久豁免 —— 同 ref 之后的新缺失会被旧确认静默掩盖（又一种「告警自己消失」）。
    ack_ts = {}
    for r in rows:
        if r.get("l2_status") == "ack":
            _k = (r.get("ref"), r.get("sha") or "")
            ack_ts[_k] = max(ack_ts.get(_k, ""), r.get("ts") or "")

    def _ack_covers(r):
        if r.get("l2_status") == "ack":
            return True
        return ack_ts.get((r.get("ref"), r.get("sha") or ""), "") >= (r.get("ts") or "")

    data_loss, index_pending = [], []
    for ref, r in latest.items():
        if ref in retired or _ack_covers(r):
            continue
        st = r.get("l2_status")
        if st == "ok":
            continue
        line = mo_common.resolve(ref)
        sha = r.get("sha")
        verified = line is not None and ((not sha) or mo_common.line_sha(line) == sha)
        if not verified:
            # 连事实源都核验不了 → 真问题（dup_l1_skipped 查不到也归这里）
            data_loss.append(ref)
        elif st not in ("dup_l1_skipped", "dup_serverside"):
            # L1 安全但 L2 没落地 → 索引待补，与数据丢失分开计
            index_pending.append(ref)

    source_refs, index_refs = sorted(data_loss)[:3], sorted(index_pending)[:3]
    # Preserve the legacy red marker while older Pi extensions are still loaded.
    detail = (f"事实源核验失败（真丢失）{len(data_loss)} 条" if data_loss
              else "事实源核验失败 0 条")
    if source_refs:
        detail += f"：{source_refs}"
    detail += f"；索引待补 {len(index_pending)} 条"
    if index_refs:
        detail += f"（L1 已核验，非数据丢失）：{index_refs}"
    level = "red" if data_loss else "yellow" if index_pending else "green"
    return {**mo_common.check("unresolved", "未决集合（全量账本）", level,
                              len(data_loss) if data_loss else len(index_pending), "条", detail),
            "source_verification_failed": {"count": len(data_loss), "sample_refs": source_refs},
            "index_pending": {"count": len(index_pending), "sample_refs": index_refs}}


def probe_write_fidelity():
    """P1-M1：写入保真（读 data/write_ledger.jsonl）。

    M1a l1_append_ok : 账本里的 ref 能否解析回 L1，且 sha 一致 —— L1 是事实源，容忍度为 0
    M1b l2_ok_rate   : 写入满 60 min 的条目里，l2_status=ok 的比例
    账本尚无数据时只记录、不告警（record_only），避免新探针刷屏。
    """
    rows = mo_common.read_jsonl(mo_common.LEDGER)
    if not rows:
        return mo_common.check("write_fidelity", "写入保真（L1 回指/L2 落地）", "green", None, "",
                               "write_ledger.jsonl 尚未产生（等下一次 remember.py 写入）",
                               record_only=True)

    # ── 2026-11-17 Brian「都需要」：账本新鲜度闸 ────────────────────────
    # 查明：~/.openclaw/data/write_ledger.jsonl（旧副本）末行停在 10-30，18 天无写入，
    # 而探针抽样最后 N 条老记录 → 当然「全部落地」→ 假绿灯。
    # 现行账本在 ~/.coremem/data/，本身活跃；但一旦写入链路断掉，
    # 百分比仍会停在历史高位，看不出「已经不再写入」。故先验新鲜度再看比例。
    def _last_ledger_ts(rs):
        best = None
        for r in rs:
            try:
                d = datetime.fromisoformat(str(r.get("ts") or ""))
            except (ValueError, TypeError):
                continue
            if d.tzinfo is None:
                d = d.replace(tzinfo=datetime.now().astimezone().tzinfo)
            if best is None or d > best:
                best = d
        return best
    _lt = _last_ledger_ts(rows)
    if _lt is None:
        return mo_common.check("write_fidelity", "写入保真（L1 回指/L2 落地）", "red", None, "",
                               f"账本无可解析时间戳（{mo_common.LEDGER}）→ 无法核验，视为异常")
    _age_h = (datetime.now(_lt.tzinfo) - _lt).total_seconds() / 3600
    if _age_h > 24:
        return mo_common.check(
            "write_fidelity", "写入保真（L1 回指/L2 落地）",
            "red" if _age_h > 72 else "yellow", round(_age_h, 1), "小时",
            f"账本已 {_age_h:.0f} 小时无新写入（末行 {_lt.strftime('%Y-%m-%d %H:%M')}）"
            f"→ 百分比会停在历史高位造成假绿灯，先查写入链路是否断")

    def ts_of(r):
        """解析账本时间戳；无时区的历史行按本地时区处理，解析不了返回 None。
        （flush 曾写出过无时区的时间戳，与 remember 的行混在一起会做时间相减报错。）"""
        try:
            dt = datetime.fromisoformat(r.get("ts", ""))
        except (ValueError, TypeError):
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
        return dt

    now = datetime.now(ts_of(rows[-1]).tzinfo) if ts_of(rows[-1]) else datetime.now()
    recent = [r for r in rows if ts_of(r) and (now - ts_of(r)).total_seconds() <= 86400]
    sample = recent or rows[-50:]

    checked = ok = 0
    bad = []
    retired = 0
    # 2026-11-20 修：退役排除必须**按 ref**，不能只按行。
    # 原实现只看当前行自身的 note，而 --ack-missing 追加的确认行 sha=""，
    # 会在 `if not ref or not sha` 处先被跳过 → 原始写入行仍被校验；
    # 而「就地标记 [已撤销]」是文档认可的合法改写（见 offsite_restore_drill.py），
    # 内容变了 sha 必然变 → 合法撤销反被报成失配（实测 7 条自测样本撤销后 L1 回指 96.3%）。
    # L2 侧早已按 _retired_refs 集合排除，这里沿用同一机制，不是放宽阈值。
    _retired_refs_l1 = {r.get("ref") for r in rows
                        if "retired" in (r.get("note") or "")
                        or "removed" in (r.get("note") or "")}
    for r in sample[-200:]:
        ref, sha = r.get("ref"), r.get("sha")
        if not ref or not sha:
            continue
        # 维护性退役：只有维护流程（如清除误写样本）才允许打这个标记。
        # 单独计数、不当作失配 —— 否则探针会被一次清理永久钉在黄灯。
        if ref in _retired_refs_l1:
            retired += 1
            continue
        checked += 1
        line = mo_common.resolve(ref)
        if line is not None and mo_common.line_sha(line) == sha:
            ok += 1
        elif len(bad) < 3:
            bad.append(ref)

    # ack 行是确认记录而非写入：不进分母；被确认过的 (ref, sha) 也不再计为未落地
    # 2026-12-23：不再按 ref 永久豁免 —— 同 ref 后来出现的新缺失（ts 晚于确认）仍会进分母告警。
    _ack_ts = {}
    for r in rows:
        if r.get("l2_status") == "ack":
            _k = (r.get("ref"), r.get("sha") or "")
            _ack_ts[_k] = max(_ack_ts.get(_k, ""), r.get("ts") or "")

    def _ack_covers(r):
        if r.get("l2_status") == "ack":
            return True
        return _ack_ts.get((r.get("ref"), r.get("sha") or ""), "") >= (r.get("ts") or "")

    matured = [r for r in sample if ts_of(r) and (now - ts_of(r)).total_seconds() >= 3600
               and not _ack_covers(r)]
    # 2026-11-16：L2 落地率的分母要剔除已撤销/已确认的 ref。
    # L1 回指侧早就按 retired/removed 排除了，L2 侧没排除 → 主动停用的撤销节点
    # 被算成"未落地"，把 100% 拖成 97.9%。实测 26 条未落地全部是已登记 retired，
    # 零个无法解释的缺失。这里沿用同一机制，不是放宽阈值。
    _retired_refs = {r.get("ref") for r in rows
                     if "retired" in (r.get("note") or "") or "removed" in (r.get("note") or "")}
    matured = [r for r in matured
               if r.get("ref") not in _retired_refs]
    # 2026-11-16：按 ref 归约到**最新**一条记录再算落地率。
    # 原实现把每条账本行独立计数：同一 ref 先 failed 后 ok（重试成功/人工更正）时，
    # 旧的 failed 行仍进分母，且更正行因太新进不了 matured（需 ≥1h），
    # 于是永远显示未落地。实测 4 条 failed 其实早已落地，账本状态滞后。
    _latest = {}
    for r in rows:
        ref = r.get("ref")
        if ref and r.get("l2_status"):
            prev = _latest.get(ref)
            if prev is None or (r.get("ts") or "") >= (prev.get("ts") or ""):
                _latest[ref] = r
    matured = [_latest.get(r.get("ref"), r) for r in matured]
    # 2026-11-17：按 ref **去重**。上面只是把每行映射到最新记录，没有去重列表，
    # 同一个 ref 的多行会被反复计数。实测 matured 472 行只含 307 个唯一 ref
    # （dup_l1_skipped 165 行其实只有 10 个 ref），把落地率从 ~99% 压成 62.3%。
    _seen_refs = set()
    _deduped = []
    for r in matured:
        _ref = r.get("ref")
        if _ref and _ref in _seen_refs:
            continue
        if _ref:
            _seen_refs.add(_ref)
        _deduped.append(r)
    matured = _deduped
    # 2026-11-17 复核（kimi-k3.1-pro）指出：按 ref 去重会**吞掉同 ref 不同 sha 的冲突**。
    # 那不是重复，是同一锚点内容被改过 —— 必须暴露，不能被去重取最新掩盖。
    # 实测当前 0 例，属补隐患而非修现存故障。
    _shas_by_ref = {}
    for r in rows:
        _ref, _sha = r.get("ref"), r.get("sha")
        if _ref and _sha:
            _shas_by_ref.setdefault(_ref, set()).add(_sha)
    sha_conflicts = sorted(k for k, v in _shas_by_ref.items() if len(v) > 1)
    # 曾经把 dedup_skipped 排除出分母（当作预期行为）。复核指出这会把真实丢失一起掩盖，
    # 现在不再豁免：只要最终状态不是 ok，就算没落地。
    # 2026-11-17：dup_l1_skipped 是 L1 去重**主动跳过**（事实已存在），不是丢数据。
    # 但不能直接豁免——早先复核指出豁免会把真实丢失一起掩盖。
    # 折中：**回查验证**。该 ref 能解析回 L1 且 sha 一致 → 事实确实在库 → 计为已落地；
    # 解析不到或 sha 不符 → 仍算未落地（真丢失照样报红）。
    def _l2_landed(r):
        st = r.get("l2_status")
        if st == "ok":
            return True
        if st == "dup_serverside":
            # 服务端去重：l2_session_id 指向已存在同文节点，按该 sid 回查验证
            sid = r.get("l2_session_id")
            if not sid:
                return False
            try:
                from plugmem_config import session_status
                cnt, _err = session_status(sid)
                return cnt is not None and cnt >= 1
            except Exception:  # noqa: BLE001
                return False
        if st == "dup_l1_skipped":
            ref, sha = r.get("ref"), r.get("sha")
            if not ref:
                return False
            line = mo_common.resolve(ref)
            if line is None:
                return False
            return (not sha) or mo_common.line_sha(line) == sha
        return False

    # ── 2026-11-17 Brian「要」：L2 真失败固化，不随窗口滑动自动消失 ────────
    # 问题：探针只看最近 200 行 / 24h，历史 failed/missing 会滑出窗口 → 告警自己消失。
    # 实测全量 41 条 failed/missing（多数无错误说明=静默失败），窗口内只剩 9 条，
    # 报 100% 并不代表历史失败已解决。
    # 做法照 dup_guard 的 unacked 机制：全量扫描累积，只有
    #   ① 同 ref 后来出现 l2_status=ok 的行，或
    #   ② 该 ref 有更晚的 retired/removed 行（--ack-missing 人工确认）
    # 才移出集合。未确认数 >0 一律 red，优先于任何百分比。
    L2STATE = OUT_DIR / ".unacked-l2-failures.json"
    try:
        _unl2 = json.loads(L2STATE.read_text()) if L2STATE.exists() else {}
    except (OSError, ValueError):
        _unl2 = {}
    _latest_by_ref = {}
    for r in rows:
        _ref = r.get("ref")
        if not _ref:
            continue
        _prev = _latest_by_ref.get(_ref)
        if _prev is None or str(r.get("ts") or "") >= str(_prev.get("ts") or ""):
            _latest_by_ref[_ref] = r
    for _ref, r in _latest_by_ref.items():
        _note = str(r.get("note") or "")
        _retired = ("retired" in _note) or ("removed" in _note)
        if _retired or r.get("l2_status") in ("ok", "ack"):
            _unl2.pop(_ref, None)
            continue
        if r.get("l2_status") in ("failed", "missing") or (
                r.get("l2_status") == "dup_l1_skipped" and not _l2_landed(r)):
            _unl2[_ref] = {"status": r.get("l2_status"), "ts": r.get("ts", ""),
                           "note": _note[:120]}
    try:
        L2STATE.write_text(json.dumps(_unl2, ensure_ascii=False, indent=1))
    except OSError:
        pass
    if _unl2:
        _sample = sorted(_unl2.items(), key=lambda kv: str(kv[1].get("ts") or ""), reverse=True)[:3]
        _txt = "；".join(f"{k}({v.get('status')})" for k, v in _sample)
        return mo_common.check(
            "write_fidelity", "写入保真（L1 回指/L2 落地）", "red", len(_unl2), "条",
            f"未确认的 L2 真失败累计 {len(_unl2)} 条（不随窗口消失）：{_txt}"
            f"｜确认后用 --ack-missing <ref> 移出")

    l2_ok = sum(1 for r in matured if _l2_landed(r))
    # 冲突优先于任何百分比：有冲突就不能是绿（防「99% 平均掉真问题」）
    if sha_conflicts:
        return mo_common.check(
            "write_fidelity", "写入保真（L1 回指/L2 落地）", "red", len(sha_conflicts), "处",
            f"同一 ref 出现不同 sha（内容被改过，不是重复）：{sha_conflicts[:3]}")
    l2_rate = round(100 * l2_ok / len(matured), 1) if matured else None
    l1_rate = round(100 * ok / checked, 1) if checked else None

    level = "green"
    if l1_rate is not None and l1_rate < 100:
        level = "red" if l1_rate < 98 else "yellow"
    if l2_rate is not None and l2_rate < 99 and level == "green":
        level = "red" if l2_rate < 95 else "yellow"
    detail = (f"L1 回指 {l1_rate}% ({ok}/{checked})" +
              (f" · 已退役 {retired}" if retired else "") +
              (f" · L2 落地 {l2_rate}% ({l2_ok}/{len(matured)})" if l2_rate is not None
               else " · L2 落地 待满 60min 样本") +
              (f" · 失配样例 {bad}" if bad else ""))
    return mo_common.check("write_fidelity", "写入保真（L1 回指/L2 落地）", level,
                           l1_rate, "%", detail, warn_at=100, red_at=98)


def probe_cost():
    """P0-M3a：检索侧 LLM 调用数（recall_decisions.jsonl 为 P2 产物）。"""
    rows = mo_common.read_jsonl(mo_common.DECISIONS)
    if not rows:
        return mo_common.check("cost", "检索侧成本（未接入）", "green", None, "",
                               "recall_decisions.jsonl 无任何写入方 —— 该探针当前不度量任何东西", record_only=True)
    recent = rows[-200:]
    calls = sum(r.get("llm_calls", 0) for r in recent)
    per_q = round(calls / len(recent), 3)
    level = "red" if calls > 0 else "green"
    return mo_common.check("cost", "检索侧成本", level, per_q, "次LLM调用/查询",
                           f"近 {len(recent)} 次查询共 {calls} 次 LLM 调用；中位上下文 "
                           f"{int(statistics.median([r.get('ctx_tokens', 0) for r in recent]))} tokens")



def ack_missing(refs):
    """把「已确认处理过」写成账本追加行（note 含 retired），使 dup_guard 的累积红灯可清除。

    复核指出：此前清除只能靠**手工编辑账本**，而账本是 append-only 的观测产物，
    手工改它本身就不合适 → 结果是红灯一旦出现就永远清不掉，长期会让人麻木。
    这里提供一个可执行、可审计的确认入口（只追加、不修改历史行）。

    2026-12-23：确认必须带上被确认那条的 sha（及 session_id），否则同 ref 后来
    内容变了（sha 变了）也会被旧确认静默豁免。sha 从账本里该 ref 最近一条
    待确认缺失记录取。
    """
    try:
        rows = mo_common.read_jsonl(mo_common.LEDGER)
    except Exception:  # noqa: BLE001
        rows = []
    n = 0
    try:
        with open(mo_common.LEDGER, "a", encoding="utf-8") as f:
            for ref in refs:
                # 取该 ref 最近一条**非 ack、非退役**的账本行。要包含 ok（账本称 ok
                # 但运行时回查 count=0 的那类缺失，见 dup_guard runtime 路径），
                # 否则 sha 取不到 → 确认无法与那条缺失匹配。
                _cand = [r for r in rows if r.get("ref") == ref
                         and r.get("l2_status") != "ack"
                         and not any(m in (r.get("note") or "") for m in ("removed", "retired"))]
                if _cand:
                    _last = max(_cand, key=lambda r: r.get("ts") or "")
                    sha, sid = _last.get("sha") or "", _last.get("l2_session_id") or ""
                else:
                    sha, sid = "", ""
                f.write(json.dumps({
                    "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "ref": ref, "sha": sha, "l2_session_id": sid, "l2_status": "ack",
                    "note": "ack: 已人工确认（memory_health --ack-missing）",
                }, ensure_ascii=False) + "\n")
                n += 1
    except OSError as e:
        print(f"账本写入失败：{e}", file=sys.stderr)
        return 1
    print(f"已追加 {n} 条确认行（ref: {', '.join(refs)}）")
    return 0


def probe_retrieval():
    """检索层自检（2026-10-26 新增）。

    起因是一个真实缺陷：split_tokens 的中文扩展要求「中文 + 数字」同时出现，
    于是「中文 + 英文」的查询（硬编码空间ID、boss-sender）整条不展开，
    只剩整句一个 token —— 整句几乎不会逐字出现在正文，**facts 层直接为空**。
    这个故障不会让任何既有探针变红，只能靠"问一句、看有没有回来"发现。

      A. 混合中英文分词必须展开（纯本地，无 IO）
      B. 用 MEMORY.md 里真实存在的词提问 → facts 层必须非空
      C. 用 L1 里真实存在的词提问 → l1 层必须非空
    """
    try:
        import memory_recall as R
    except Exception as e:  # noqa: BLE001
        return mo_common.check("retrieval", "检索层自检", "yellow", None, "",
                               f"无法导入 memory_recall：{type(e).__name__}", record_only=True)

    bad, notes, probes = [], [], 0

    mixed = R.split_tokens("硬编码空间ID测试")
    if len(mixed) < 3 or not any(re.fullmatch(r"[A-Za-z]+", t) for t in mixed):
        bad.append(f"A分词未展开({len(mixed)}个)")

    try:
        if R.MEMORY_MD.exists():
            txt = R.MEMORY_MD.read_text(encoding="utf-8", errors="ignore")
            cands = [w for w in re.findall(r"[\u4e00-\u9fff]{4,8}", txt)
                     if w not in R.STOPWORDS]
            for w in cands[:2]:
                probes += 1
                if not R.search_fact_files(w, max_results=3):
                    bad.append(f"B facts空({w[:6]})")
    except Exception as e:  # noqa: BLE001
        notes.append(f"B异常({type(e).__name__})")

    try:
        md = sorted(R.MEMORY_DIR.glob("2026-*.md")) if hasattr(R, "MEMORY_DIR") else []
        if md:
            last = md[-1].read_text(encoding="utf-8", errors="ignore").splitlines()
            line = next((l for l in reversed(last)
                         if len(l) > 20 and re.search(r"[\u4e00-\u9fff]{4,}", l)), "")
            ws = re.findall(r"[\u4e00-\u9fff]{4,6}", line)
            if ws:
                probes += 1
                if not R.search_daily_logs(ws[0], max_results=3):
                    bad.append(f"C l1空({ws[0][:6]})")
    except Exception as e:  # noqa: BLE001
        notes.append(f"C异常({type(e).__name__})")

    tail = ("｜" + "；".join(notes)) if notes else ""
    if probes == 0 and not bad:
        return mo_common.check("retrieval", "检索层自检", "yellow", None, "",
                               "拿不到可验证样本（语料为空？）" + tail, record_only=True)
    if bad:
        return mo_common.check("retrieval", "检索层自检", "red", len(bad), "项",
                               "；".join(bad) + tail)
    return mo_common.check("retrieval", "检索层自检", "green", probes, "项",
                           f"{probes} 项提问均正常返回" + tail)


def probe_watchdog():
    """外部 watchdog（launchd 每 30min）状态接入看板（2026-12-23）。

    此前 plugmem-watchdog.sh 只写日志，没人读 → 进程挂掉/停写 6h 只能翻日志才知道。
    现在 watchdog 把状态落盘到 plugmem-watchdog.json，这里读它：
      ok                       → green
      no_recent_files          → yellow（30 天内无数据文件，需人看）
      stale/no_process/no_data → red
      状态文件缺失              → yellow（record_only）
      超过 2h 未刷新 → yellow；超过 8h → red（watchdog 自身停摆？）
    """
    try:
        st = json.loads(WD_STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return mo_common.check("watchdog", "外部 watchdog（进程/停写）", "yellow", None, "",
                               f"尚无 watchdog 状态（{WD_STATE.name}）：{type(e).__name__}")
    status = str(st.get("status") or "unknown")
    detail = str(st.get("detail") or status)
    age_s = st.get("age_seconds")
    hours = round(age_s / 3600, 1) if isinstance(age_s, (int, float)) else None
    state_age = age_h(WD_STATE)
    if state_age is not None and state_age > 8:
        return mo_common.check("watchdog", "外部 watchdog（进程/停写）", "red",
                               round(state_age, 1), "h",
                               f"watchdog 状态已 {round(state_age, 1)}h 未刷新（watchdog 自身停摆？）：{detail}")
    level = {"ok": "green", "no_recent_files": "yellow",
             "stale": "red", "no_process": "red", "no_data": "red"}.get(status, "yellow")
    if level == "green" and state_age is not None and state_age > 2:
        level = "yellow"
    return mo_common.check("watchdog", "外部 watchdog（进程/停写）", level, hours, "h", detail)


def probe_l2_recall():
    """语义层（L2）已知项召回（读 golden/reports/l2kis-*.json）。

    为什么需要：黄金集与 KIS 的锚点全在 L1，实测 semantic 层从未成为唯一证据来源，
    所以**任何改动只要动的是语义层，这两套基准都看不见**（复核 2026-10-26 指出）。
    l2_kis.py 直接拿 L2 节点出题，才测得到这一层。

    判级：与上一份比，derived 召回掉 ≥5 点 → 红；掉 2~5 点 → 黄；
    超过 max_age_warn（默认 35 天）没跑 → 黄；超过 max_age_red（默认 62 天）→ 红。

    2026-12-23：原阈值写死 8 天，而 l2-kis launchd 是**每月 1 日 05:00**
    （Day=1）→ 每月 23 天都假黄。按调度周期对齐成 35/62 天。
    """
    rep = GOLDEN_DIR / "reports"
    files = sorted(rep.glob("l2kis-*.json")) if rep.exists() else []
    if not files:
        return mo_common.check("l2_recall", "语义层召回（L2 已知项）", "yellow", None, "",
                               "尚无 l2_kis 运行结果（先跑 scripts/l2_kis.py --n 200）",
                               record_only=True)
    def load(p):
        try:
            d = json.loads(p.read_text())
        except (OSError, ValueError):
            return None
        return d
    cur = load(files[-1])
    if cur is None:
        return mo_common.check("l2_recall", "语义层召回（L2 已知项）", "yellow", None, "",
                               f"{files[-1].name} 解析失败", record_only=True)
    def recall(d, key):
        # 报告结构：{"summary": {"derived": {"n":200,"hit":184,"rate":92.0}, ...}}
        v = (d.get("summary") or {}).get(key) or {}
        if v.get("rate") is not None:
            return float(v["rate"])
        n, hit = v.get("n") or 0, v.get("hit") or 0
        return (100.0 * hit / n) if n else None
    cd = recall(cur, "derived")
    if cd is None:
        return mo_common.check("l2_recall", "语义层召回（L2 已知项）", "yellow", None, "",
                               "报告缺 derived 统计", record_only=True)
    age = (datetime.now().timestamp() - files[-1].stat().st_mtime) / 86400
    prev = load(files[-2]) if len(files) >= 2 else None
    pd_ = recall(prev, "derived") if prev else None
    cfg_cur = cur.get("config") if isinstance(cur.get("config"), dict) else None
    cfg_prev = prev.get("config") if prev and isinstance(prev.get("config"), dict) else None
    cfg_diff = []
    if cfg_cur and cfg_prev:
        cfg_diff = sorted(k for k in set(cfg_cur) | set(cfg_prev)
                          if cfg_cur.get(k) != cfg_prev.get(k))
    abs_warn = float(os.environ.get("MEM_L2_ABS_WARN", "85"))
    abs_red = float(os.environ.get("MEM_L2_ABS_RED", "75"))
    detail = f"derived {cd:.1f}%"
    if pd_ is not None and not cfg_diff:
        detail += f"（上次 {pd_:.1f}%，Δ{cd - pd_:+.1f}）"
    detail += f"｜绝对值 warn={abs_warn:g}% red={abs_red:g}%"
    if cfg_diff:
        detail += f"｜配置变化({','.join(cfg_diff)})，不做趋势判定"
    max_age_warn = float(os.environ.get("MEM_L2_REPORT_WARN_DAYS", "35"))
    max_age_red = float(os.environ.get("MEM_L2_REPORT_RED_DAYS", "62"))
    if age > max_age_red:
        detail += f"｜{age:.0f} 天未更新（>阈值 {max_age_red:g} 天）"
    elif age > max_age_warn:
        detail += f"｜{age:.0f} 天未更新"
    level = "green"
    if cd < abs_red:
        level = "red"
    elif cd < abs_warn:
        level = "yellow"
    if pd_ is not None and not cfg_diff:
        if cd - pd_ <= -5:
            level = "red"
        elif cd - pd_ <= -2 and level == "green":
            level = "yellow"
    if age > max_age_red:
        level = "red"
    elif age > max_age_warn and level == "green":
        level = "yellow"
    if cfg_diff and level == "green":
        level = "yellow"
    return mo_common.check("l2_recall", "语义层召回（L2 已知项）", level, round(cd, 1), "%",
                           detail, warn_at=(pd_ - 2 if pd_ is not None and not cfg_diff else abs_warn),
                           red_at=(pd_ - 5 if pd_ is not None and not cfg_diff else abs_red))


def probe_throughput():
    """管道吞吐量：近 24h 新增事实数（2026-11-15 审计新增）。

    为什么需要：11-13~11-15 断供 2 天，只有 l1 探针报红。
    write_fidelity / dup_guard 读的都是**账本历史行**——只验证"过去写对了"，
    管道彻底停产它们照样全绿。缺的是"单位时间产出"这个量。

    判据（关键是区分两种零产出）：
      有会话活动 + 零新增事实 → red   真断供
      无会话活动 + 零新增事实 → green 没输入，不是故障
      有新增事实              → green
    这条区分来自 11-06 的教训：当时哨兵把"56h 没人说话"报成"LLM 全通道死"。
    """
    import time as _t
    facts_f = MEMORY_DIR / "unified-facts.jsonl"
    if not facts_f.exists():
        return mo_common.check("throughput", "管道吞吐量（近24h）", "yellow", None, "",
                               f"事实池不存在（{facts_f}）", record_only=True)
    cutoff = _t.time() - 24 * 3600
    n_new = 0
    try:
        with facts_f.open(encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    ts = json.loads(line).get("timestamp")
                    if not ts:
                        continue
                    dt = datetime.fromisoformat(ts)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    if dt.timestamp() >= cutoff:
                        n_new += 1
                except (ValueError, TypeError):
                    continue
    except OSError as e:
        return mo_common.check("throughput", "管道吞吐量（近24h）", "yellow", None, "",
                               f"读事实池失败：{e}", record_only=True)

    # 同期是否有输入（pi 会话 mtime）
    sess_dir = HOME / ".pi" / "agent" / "sessions"
    n_sess = -1
    try:
        n_sess = sum(1 for f in sess_dir.glob("*/*.jsonl")
                     if f.stat().st_mtime >= cutoff)
    except OSError:
        n_sess = -1

    if n_new > 0:
        return mo_common.check("throughput", "管道吞吐量（近24h）", "green", n_new, "条",
                               f"近24h 新增 {n_new} 条事实｜同期活跃会话 {n_sess} 个")
    if n_sess == 0:
        return mo_common.check("throughput", "管道吞吐量（近24h）", "green", 0, "条",
                               "近24h 无会话活动 → 无输入，零产出属正常（非故障）")
    if n_sess < 0:
        return mo_common.check("throughput", "管道吞吐量（近24h）", "yellow", 0, "条",
                               f"零产出，但会话目录不可读（{sess_dir}），无法判定是否有输入")
    return mo_common.check("throughput", "管道吞吐量（近24h）", "red", 0, "条",
                           f"真断供：近24h 有 {n_sess} 个活跃会话却零新增事实 —— 查 capture 提取链路/LLM 通道",
                           red_at=0)


def main():
    # 先建输出目录：probe_consolidation 会写 .consolidation-count，
    # 目录不存在时会在探针内抛 FileNotFoundError（生产目录恰好存在，故此前未暴露）。
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    # 逐个跑并**隔离异常**：任何单个探针崩掉都不能拖垮整块看板。
    # 起因（复核发现）：flush 写的账本行时间戳没带时区，与 remember 写的行混在一起，
    # probe_write_fidelity 做时间相减时抛 TypeError，main() 没有保护 →
    # **15 个探针全部停止产出**，而且每 15 分钟崩一次。
    # 崩掉的探针会变成一条 red，而不是消失。
    _probes = [
        ("plugmem", probe_plugmem), ("capture", probe_capture), ("l1", probe_l1),
        ("auto", probe_auto_retired), ("buffer", probe_buffer),
        ("consolidation", probe_consolidation), ("eval", probe_eval), ("backup", probe_backup),
        ("provenance", probe_provenance), ("sot_guard", probe_sot_guard),
        ("write_fidelity", probe_write_fidelity),
        ("unresolved", probe_unresolved), ("kis", probe_kis),
        ("anchor_drift", probe_anchor_drift), ("dup_guard", probe_dup_guard),
        # 2026-11-11 审计 P2：cost 探针移除——recall_decisions.jsonl 无任何写入方，
        # 检索链路纯确定性零 LLM，探针不度量任何东西（假绿）。函数保留，
        # 将来若引入 LLM 检索再挂回。
        ("retrieval", probe_retrieval),
        ("watchdog", probe_watchdog),
        ("l2_recall", probe_l2_recall),
        ("throughput", probe_throughput),
    ]
    checks = []
    _crashed = []
    for _cid, _fn in _probes:
        try:
            checks.append(_fn())
        except Exception as _e:  # noqa: BLE001
            _crashed.append(_cid)
            checks.append({"id": _cid, "label": f"{_cid}（探针自身异常）", "level": "red",
                           "value": None, "unit": "", "warn_at": None, "red_at": None,
                           "detail": f"探针抛出 {type(_e).__name__}: {_e}"[:180]})
    reds = [c for c in checks if c["level"] == "red"]
    yellows = [c for c in checks if c["level"] == "yellow"]
    overall = "red" if reds else ("yellow" if yellows else "green")

    def fmt(c):
        v = "?" if c["value"] is None else f"{c['value']}{c['unit']}"
        return f"{c['label']}={v}"

    problems = reds or yellows
    line = ("记忆系统 " + overall.upper() + "：" +
            "；".join(fmt(c) for c in problems)) if problems else "记忆系统全部正常"

    payload = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "overall": overall,
        "line": line,
        "checks": checks,
    }
    # 2026-11-17 删除主动推送通道（Brian 批准；四模型独立复核一致判定该删）。
    #
    # 删的理由（复核原话）：单用户无值班无 SLA，推送的准入条件一条都不满足；
    # 500 条假红被忽略 10.4 天，被忽略的监控比没有监控更糟；
    # L2 是可重建投影，「你不会给一个 stale cache 发 page，你会 rebuild 它」；
    # 用跨公网第三方 IM 报告 127.0.0.1 服务状态，通道自己不受监控 ——
    # token 过期/限流时「没消息」与「一切正常」长得一样。
    #
    # 一并删掉我 11-17 早上加的 6h 去重与 MEM_HEALTH_REALERT_H：
    # 复核指出那是给该删的东西打补丁，且把已证明有害的高噪音开关留在生产路径。
    #
    # 替代不是「静默即健康」，而是 fail-closed 的成功戳 + 持久未决集合：
    #   只有**全部探针都跑完并写出结果**才写戳；崩溃/超时 → 没有新戳 → 使用点显示失活。
    #   未决问题由 probe_unresolved 扫全量账本给出具体 ref，不因窗口滑走而消失。
    alert = "no_push_channel"
    stamp = {
        "completed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "overall": overall,
        "probes_run": len(checks),
    }
    # 2026-11-17：有探针崩溃就**不写成功戳**。
    # 契约是「检查器崩溃 = 没有新戳 = 使用点判失活」，不是「崩溃也声称对账完成」。
    # 这一条是 tests/test_no_push_channel.py 的负控抓出来的：
    # 初版虽然把崩溃探针标红（overall=red，没假绿），但戳仍照写，
    # 使用点若只看戳就会误判为「最近对账成功过」。
    if _crashed:
        print(f"[health] {len(_crashed)} 个探针崩溃，不写成功戳：{_crashed}", file=sys.stderr)
    else:
        try:
            OUT_DIR.mkdir(parents=True, exist_ok=True)
            _sp = OUT_DIR / ".reconcile-stamp.json"
            _tmp = _sp.with_suffix(".tmp")
            _tmp.write_text(json.dumps(stamp, ensure_ascii=False) + "\n")
            os.replace(_tmp, _sp)
        except OSError as e:
            print(f"[health] 成功戳写盘失败：{e}", file=sys.stderr)
    payload["alert"] = alert
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    os.replace(tmp, OUT)
    print(line)
    return 2 if reds else 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--ack-missing":
        if len(sys.argv) < 3:
            print("用法：memory_health.py --ack-missing <ref> [<ref> ...]", file=sys.stderr)
            raise SystemExit(2)
        raise SystemExit(ack_missing(sys.argv[2:]))
    raise SystemExit(main())
