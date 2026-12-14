#!/usr/bin/env python3
"""L2 success and an acknowledgement cannot conceal changed L1 evidence."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from l1_integrity_audit import audit

with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    ledger = root / 'ledger.jsonl'
    (root / '2026-01-01.md').write_text('original\nchanged\nno checksum\n')
    sha = hashlib.sha256(b'original').hexdigest()[:16]
    def row(n, status, checksum, ts='2026-01-01'):
        return json.dumps(dict(ref=f'2026-01-01.md:{n}', l2_status=status, sha=checksum, ts=ts))
    ledger.write_text('\n'.join([row(1, 'ok', sha), row(2, 'ok', sha),
                                 row(2, 'ack', '', '2026-01-02'), row(3, 'ok', ''),
                                 row(4, 'ok', sha), '{malformed']) + '\n')
    result = audit(ledger, root)
    assert result['counts'] == dict(verified=1, malformed_ledger_row=1, sha_mismatch=1,
                                    missing_sha=1, missing_line=1), result
print('PASS: read-only L1 audit independently catches changed, missing and unchecked evidence')
