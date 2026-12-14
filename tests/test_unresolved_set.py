#!/usr/bin/env python3
"""Exercise real health probes without reading or restoring a production ledger."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

SRC = Path(__file__).resolve().parents[1] / 'src'

with tempfile.TemporaryDirectory(prefix='coremem-unresolved-') as tmp:
    root = Path(tmp).resolve()
    home, memory, data, health = (root / name for name in ('home', 'memory', 'data', 'health'))
    for path in (home, memory, data, health):
        path.mkdir()
    os.environ.update(HOME=str(home), MEMORY_HOME=str(root), MEM_DAILY_NOTES_DIR=str(memory),
                      MEM_DATA_DIR=str(data), MEM_CHECKUP_HEALTH_DIR=str(health))
    sys.path.insert(0, str(SRC))
    import memory_health as mh
    m = mh.mo_common
    ledger = data / 'write_ledger.jsonl'
    if (m.LEDGER.resolve(), m.MEMORY_DIR.resolve(), mh.OUT_DIR.resolve()) != (ledger, memory, health):
        raise RuntimeError('refusing to exercise probes outside temporary fixture')

    def append(line, status, sha, ts='2026-01-01T00:00:00+00:00'):
        with ledger.open('a') as f:
            f.write(json.dumps(dict(ts=ts, ref=f'2026-01-01.md:{line}', sha=sha, l2_status=status)) + '\n')

    body = 'Synthetic evidence'
    sha = hashlib.sha256(body.encode()).hexdigest()[:16]
    (memory / '2026-01-01.md').write_text((body + '\n') * 42)
    append(1, 'failed', sha)
    append(999, 'failed', 'deadbeef')
    for i in range(2, 17):
        append(i, 'failed', sha)
    for i in range(17, 42):
        append(i, 'ok', sha)
    result = mh.probe_unresolved()
    assert result['level'] == 'red', result
    assert result['source_verification_failed'] == {'count': 1, 'sample_refs': ['2026-01-01.md:999']}, result
    assert result['index_pending']['count'] == 16 and len(result['index_pending']['sample_refs']) == 3, result
    append(42, 'ok', sha, datetime.now(timezone.utc).isoformat())
    mh.probe_write_fidelity()  # may persist evidence, but only inside the fixture
    assert '2026-01-01.md:999' in (health / '.unacked-l2-failures.json').read_text()
    append(1, 'ok', sha, '2026-01-02T00:00:00+00:00')
    result = mh.probe_unresolved()
    assert result['index_pending']['count'] == 15, result
    assert '2026-01-01.md:1' not in result['index_pending']['sample_refs'], result
print('PASS: isolated health state, old failure, count vs sample, positive resolution')
