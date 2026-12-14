#!/usr/bin/env python3
"""Read-only check of ledger evidence, including records marked L2 ok."""
import argparse
from collections import Counter
import json
from pathlib import Path

from mo_common import line_sha, parse_ref


def audit(ledger, memory):
    latest, files, issues = {}, {}, []
    counts = Counter()
    for number, line in enumerate(ledger.read_text(encoding='utf-8').splitlines(), 1):
        try:
            row = json.loads(line)
            ref = row.get('ref')
            if not ref or row.get('l2_status') == 'ack':
                continue  # An index acknowledgement is not a revision of the source.
            key = (row.get('ts') or '', number)
            if ref not in latest or key > latest[ref][0]:
                latest[ref] = key, row
        except (ValueError, TypeError, AttributeError):
            issues.append({'ledger_line': number, 'reason': 'malformed_ledger_row'})
    for ref, (_, row) in sorted(latest.items()):
        parsed = parse_ref(ref)
        if not parsed or Path(parsed[0]).name != parsed[0]:
            reason = 'invalid_ref'
        else:
            name, number = parsed
            path = memory / (name if name.endswith('.md') else name + '.md')
            if path not in files:
                files[path] = path.read_text(encoding='utf-8').splitlines() if path.is_file() else []
            lines = files[path]
            if not 1 <= number <= len(lines):
                reason = 'missing_line'
            elif not row.get('sha'):
                reason = 'missing_sha'
            elif line_sha(lines[number - 1]) != row['sha']:
                reason = 'sha_mismatch'
            else:
                counts['verified'] += 1
                continue
        issues.append({'ref': ref, 'reason': reason, 'status': row.get('l2_status')})
    counts.update(issue['reason'] for issue in issues)
    return {'counts': dict(counts), 'issues': issues}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ledger', required=True, type=Path)
    parser.add_argument('--memory-dir', required=True, type=Path)
    args = parser.parse_args()
    result = audit(args.ledger, args.memory_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 2 if result['issues'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
