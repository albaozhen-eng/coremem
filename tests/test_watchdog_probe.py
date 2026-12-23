#!/usr/bin/env python3
"""watchdog 状态接入健康看板：各状态映射 + 过期检测 + 缺失不静默。"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

with tempfile.TemporaryDirectory(prefix="coremem-wd-") as d:
    root = Path(d)
    (root / "data").mkdir()
    (root / "health").mkdir()
    (root / "memory").mkdir()
    (root / "logs").mkdir()
    os.environ.update(HOME=str(root), MEM_DATA_DIR=str(root / "data"),
                      MEM_CHECKUP_HEALTH_DIR=str(root / "health"),
                      MEM_DAILY_NOTES_DIR=str(root / "memory"))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    import memory_health as mh

    st = mh.WD_STATE
    assert str(st).startswith(str(root)), st

    # 缺失 → yellow（watchdog 没跑，不能静默绿）
    c = mh.probe_watchdog()
    assert c["level"] == "yellow", c

    def put(status, age_seconds=60):
        st.parent.mkdir(parents=True, exist_ok=True)
        st.write_text(json.dumps({"ts": "2026-01-01T00:00:00Z", "status": status,
                                  "age_seconds": age_seconds, "detail": f"d-{status}"}))

    put("ok")
    c = mh.probe_watchdog()
    assert c["level"] == "green", c

    put("no_recent_files", None)
    assert mh.probe_watchdog()["level"] == "yellow"

    for bad in ("no_process", "no_data", "stale"):
        put(bad, 30000)
        assert mh.probe_watchdog()["level"] == "red", bad

    # 状态文件 3h 未刷新 → yellow；9h → red
    put("ok")
    old = time.time() - 3 * 3600
    os.utime(st, (old, old))
    assert mh.probe_watchdog()["level"] == "yellow"
    old = time.time() - 9 * 3600
    os.utime(st, (old, old))
    assert mh.probe_watchdog()["level"] == "red"

print("PASS: watchdog 状态映射 + 过期检测")
