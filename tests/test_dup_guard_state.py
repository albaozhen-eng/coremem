#!/usr/bin/env python3
"""A later verified ok clears stale missing state; older ack cannot hide a newer failure."""
import json
import os
from pathlib import Path
import sys
import tempfile

with tempfile.TemporaryDirectory(prefix='coremem-dup-') as d:
    root = Path(d)
    home, data, health = root / 'home', root / 'data', root / 'health'
    for p in (home, data, health):
        p.mkdir()
    os.environ.update(HOME=str(home), MEM_DATA_DIR=str(data),
                      MEM_CHECKUP_HEALTH_DIR=str(health), MEM_DAILY_NOTES_DIR=str(root / 'memory'))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
    import memory_health as mh
    import plugmem_config
    rows = [
        ('2026-01-01T00:00:00+00:00', '2026-01-01.md:1', 'missing', 'sid-a'),
        ('2026-01-01T01:00:00+00:00', '2026-01-01.md:1', 'ok', 'sid-a'),
        ('2026-01-01T00:00:00+00:00', '2026-01-01.md:2', 'missing', 'sid-b'),
        ('2026-01-01T02:00:00+00:00', '2026-01-01.md:2', 'ack', ''),
        ('2026-01-01T00:00:00+00:00', '2026-01-01.md:3', 'ok', 'sid-c'),
        ('2026-01-01T02:00:00+00:00', '2026-01-01.md:3', 'missing', 'sid-c'),
        ('2025-12-31T00:00:00+00:00', '2026-01-01.md:4', 'ack', ''),
        ('2026-01-01T01:00:00+00:00', '2026-01-01.md:4', 'missing', 'sid-d'),
    ]
    ledger = data / 'write_ledger.jsonl'
    with ledger.open('w') as f:
        for ts, ref, st, sid in rows:
            note = 'retired' if st == 'ack' else ''
            f.write(json.dumps(dict(ts=ts, ref=ref, sha='x', l2_status=st,
                                    l2_session_id=sid, note=note)) + '\n')
    plugmem_config.session_status = lambda sid: (0, None)
    c = mh.probe_dup_guard()
    state = json.loads((health / '.unacked-missing.json').read_text())
    assert c['level'] == 'red', c
    assert set(state) == {'2026-01-01.md:3', '2026-01-01.md:4'}, (state, c)
print('PASS: later ok clears stale missing; old ack does not clear newer missing')
