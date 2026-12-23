#!/usr/bin/env python3
"""ack 只能豁免它确认的那一条：同 (ref, sha) 且确认晚于缺失。

同 ref 若 sha 变了（内容改过）或确认之后又有新缺失，旧 ack 不能静默掩盖。
"""
import json
import os
import sys
import tempfile
from pathlib import Path

with tempfile.TemporaryDirectory(prefix="coremem-ackscope-") as d:
    root = Path(d)
    home, data, health = root / "home", root / "data", root / "health"
    for p in (home, data, health):
        p.mkdir()
    os.environ.update(HOME=str(home), MEM_DATA_DIR=str(data),
                      MEM_CHECKUP_HEALTH_DIR=str(health),
                      MEM_DAILY_NOTES_DIR=str(root / "memory"))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    import memory_health as mh  # noqa: E402
    import plugmem_config  # noqa: E402

    rows = [
        # 1) 被正确确认的同 sha 缺失 → 应被豁免
        ("2026-01-01T00:00:00+00:00", "2026-01-01.md:1", "missing", "sid-1", "sha1", ""),
        ("2026-01-01T01:00:00+00:00", "2026-01-01.md:1", "ack", "", "sha1", "ack"),
        # 2) 同 ref 但 sha 变了的新缺失 → 旧确认不能豁免
        ("2026-01-01T00:00:00+00:00", "2026-01-01.md:2", "missing", "sid-2", "sha2-old", ""),
        ("2026-01-01T01:00:00+00:00", "2026-01-01.md:2", "ack", "", "sha2-old", "ack"),
        ("2026-01-01T02:00:00+00:00", "2026-01-01.md:2", "missing", "sid-2b", "sha2-new", ""),
        # 3) 旧版 --ack-missing（无 sha、note retired）应兼容清除其后的同 ref 缺失
        ("2026-01-01T00:00:00+00:00", "2026-01-01.md:3", "missing", "sid-3", "sha3", ""),
        ("2026-01-01T01:00:00+00:00", "2026-01-01.md:3", "ack", "", "", "retired: 已人工确认（legacy）"),
    ]
    ledger = data / "write_ledger.jsonl"
    with ledger.open("w") as f:
        for ts, ref, st, sid, sha, note in rows:
            f.write(json.dumps(dict(ts=ts, ref=ref, sha=sha, l2_status=st,
                                    l2_session_id=sid, note=note)) + "\n")

    plugmem_config.session_status = lambda sid: (0, None)
    c = mh.probe_dup_guard()
    state = json.loads((health / ".unacked-missing.json").read_text())
    assert set(state) == {"2026-01-01.md:2"}, (state, c)
    assert c["level"] in ("red", "yellow"), c
print("PASS: ack 按 (ref,sha)+时间 豁免；同 ref 新 sha 的缺失仍告警")
