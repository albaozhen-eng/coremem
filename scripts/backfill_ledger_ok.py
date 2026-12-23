#!/usr/bin/env python3
"""全量回查账本里未确认的写入，确认已落地的追加 ok 补记行（只追加，不改历史）。

背景（2026-12-23）：:8089 服务因 venv shebang 失效挂了两周，期间 277 条写入
降级进 buffer，账本标 failed_unverified；服务恢复并 flush 后这些事实实际已落库，
但账本状态没有回写。本脚本按 session_id 全量回查 L2（权威端点 /sessions/<sid>）：

  count == 1 → append l2_status=ok（note 标明补记）
  count == 0 → 查 L2 是否有完全同文节点：有 → append dup_serverside（指向已有节点 sid）；
                无 → 缺失，不补记（留给 dup_guard 告警）
  count  > 1 → 重复，不补记
  count None → 回查失败，不补记

幂等：同 (ref, sha) 已存在 ok 行则跳过。只追加，不修改任何历史行。

用法：
  python3 scripts/backfill_ledger_ok.py --dry-run
  MEM_DATA_DIR=~/.plugmem/data python3 scripts/backfill_ledger_ok.py
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import mo_common  # noqa: E402
import plugmem_config  # noqa: E402

PENDING = {"failed_unverified", "failed", "missing", "ok_unverified"}


def _already_ok(rows, ref, sha):
    return any(r.get("ref") == ref and (r.get("sha") or "") == (sha or "")
               and r.get("l2_status") in ("ok", "dup_serverside") for r in rows)


def _l1_content(ref):
    try:
        line = mo_common.resolve(ref)
        return mo_common.content_of(line) if line else ""
    except Exception:  # noqa: BLE001
        return ""


def main(argv):
    dry = "--dry-run" in argv
    rows = mo_common.read_jsonl(mo_common.LEDGER)
    todo = [r for r in rows
            if r.get("l2_status") in PENDING and r.get("l2_session_id")
            and not _already_ok(rows, r.get("ref"), r.get("sha"))]
    # 同 (ref, sha, sid) 去重（账本里可能有重复的待确认行）
    seen, targets = set(), []
    for r in todo:
        key = (r.get("ref"), r.get("sha") or "", r.get("l2_session_id"))
        if key in seen:
            continue
        seen.add(key)
        targets.append(r)

    print(f"账本共 {len(rows)} 行；待回查 {len(targets)} 条"
          f"{'（dry-run，不写入）' if dry else ''}")
    ok = missing = dup = unknown = dup_srv = 0
    bad = []
    out = []
    import remember  # noqa: E402  （find_same_in_l2）
    for r in targets:
        cnt, err = plugmem_config.session_status(r["l2_session_id"])
        if cnt is None:
            unknown += 1
            bad.append(f"{r.get('ref')}@回查失败({err})")
            continue
        if cnt == 1:
            ok += 1
            out.append(json.dumps({
                "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
                "ref": r.get("ref"), "sha": r.get("sha") or "",
                "l2_status": "ok",
                "l2_session_id": r["l2_session_id"],
                "note": "backfill: 全量回查 count=1 补记（backfill_ledger_ok.py）",
            }, ensure_ascii=False) + "\n")
        elif cnt == 0:
            same = remember.find_same_in_l2(_l1_content(r.get("ref")))
            if same:
                dup_srv += 1
                out.append(json.dumps({
                    "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "ref": r.get("ref"), "sha": r.get("sha") or "",
                    "l2_status": "dup_serverside",
                    "l2_session_id": same["session_id"],
                    "note": "backfill: 服务端去重，L2 已有完全同文节点（证据 sid）",
                }, ensure_ascii=False) + "\n")
            else:
                missing += 1
                bad.append(f"{r.get('ref')}@缺失")
        else:
            dup += 1
            bad.append(f"{r.get('ref')}@重复x{cnt}")

    if out and not dry:
        with open(mo_common.LEDGER, "a", encoding="utf-8") as f:
            f.writelines(out)
    print(f"回查完成：落地 count=1 → 补记 ok {ok} 条；服务端去重 → dup_serverside {dup_srv} 条；"
          f"缺失 {missing}；重复 {dup}；回查失败 {unknown}")
    if bad:
        print("未补记（前 20）：" + "，".join(bad[:20]))
    if dry:
        print("dry-run：未写入账本")
    return 0 if not (missing or dup or unknown) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
