#!/usr/bin/env python3
"""Capture health must inspect structured success/failure, not just fresh log mtime."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import tempfile

with tempfile.TemporaryDirectory(prefix='coremem-capture-health-') as d:
    root = Path(d)
    home, data, logs = root / 'home', root / 'data', root / 'logs'
    for p in (home, data, logs):
        p.mkdir()
    os.environ.update(HOME=str(home), MEM_DATA_DIR=str(data),
                      MEM_CHECKUP_HEALTH_DIR=str(root / 'health'),
                      MEM_DAILY_NOTES_DIR=str(root / 'memory'))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
    import memory_health as mh
    log = logs / 'memory_capture_30m.log'
    log.write_text('fresh mtime\n')
    mh.CAPTURE_LOG = log
    state = data / 'memory_capture_state.json'
    now = datetime.now(timezone.utc)
    state.write_text(json.dumps({'capture_last': {
        'attempt_at': now.isoformat(),
        'success_at': (now - timedelta(hours=10)).isoformat(),
        'processed': 1, 'facts': 3, 'failure_streak': 0,
        'stopped_on_failure': False}}))
    c = mh.probe_capture()
    assert c['level'] == 'red', c
    state.write_text(json.dumps({'capture_last': {
        'attempt_at': now.isoformat(), 'success_at': now.isoformat(),
        'processed': 1, 'facts': 0, 'failure_streak': 3,
        'stopped_on_failure': True}}))
    c = mh.probe_capture()
    assert c['level'] == 'red' and '连续失败' in c['detail'], c
    state.write_text(json.dumps({'capture_last': {
        'attempt_at': now.isoformat(), 'success_at': now.isoformat(),
        'processed': 1, 'facts': 2, 'failure_streak': 0,
        'stopped_on_failure': False}}))
    c = mh.probe_capture()
    assert c['level'] == 'green', c
print('PASS: fresh log cannot hide old-success/failure; structured success turns green')
