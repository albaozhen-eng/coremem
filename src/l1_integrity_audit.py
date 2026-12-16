#!/usr/bin/env python3
"""Read-only check of ledger evidence, including records marked L2 ok.

Optional --approved-changes JSON records intentional rewrites:
[{"ref":"...","old_sha":"...","new_sha":"...","reason":"..."}]
"""
import argparse
from collections import Counter
import json
from pathlib import Path

from mo_common import line_sha, parse_ref


def audit(ledger, memory, approved=None):
    latest, files, issues = {}, {}, []
    all_rows = []
    counts = Counter()
    for number, line in enumerate(ledger.read_text(encoding='utf-8').splitlines(), 1):
        try:
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError
            all_rows.append((number, row))
            ref = row.get('ref')
            if not ref or row.get('l2_status') == 'ack':
                continue  # An index acknowledgement is not a revision of the source.
            key = (row.get('ts') or '', number)
            if ref not in latest or key > latest[ref][0]:
                latest[ref] = key, row
        except (ValueError, TypeError, AttributeError):
            issues.append({'ledger_line': number, 'reason': 'malformed_ledger_row'})

    # Latest row including ack/retire rows, used only for classification.
    latest_any = {}
    for number, row in all_rows:
        ref = row.get('ref')
        if ref:
            key = (row.get('ts') or '', number)
            if ref not in latest_any or key > latest_any[ref][0]:
                latest_any[ref] = key, row

    for ref, (_, row) in sorted(latest.items()):
        parsed = parse_ref(ref)
        old_sha = row.get('sha')
        if not parsed or Path(parsed[0]).name != parsed[0]:
            reason = 'invalid_ref'
            current_sha = None
        else:
            name, number = parsed
            path = memory / (name if name.endswith('.md') else name + '.md')
            if path not in files:
                files[path] = path.read_text(encoding='utf-8').splitlines() if path.is_file() else []
            lines = files[path]
            if not 1 <= number <= len(lines):
                reason = 'missing_line'
                current_sha = None
            elif not old_sha:
                reason = 'missing_sha'
                current_sha = line_sha(lines[number - 1])
            elif line_sha(lines[number - 1]) != old_sha:
                reason = 'sha_mismatch'
                current_sha = line_sha(lines[number - 1])
            else:
                counts['verified'] += 1
                continue
        issues.append({'ref': ref, 'reason': reason, 'status': row.get('l2_status'),
                       'old_sha': old_sha, 'current_sha': current_sha})

    approved_map = {(x.get('ref'), x.get('old_sha'), x.get('new_sha'))
                    for x in (approved or [])}
    classification = Counter()
    for issue in issues:
        ref = issue.get('ref')
        if not ref:
            category = 'malformed'
        else:
            cur = latest_any.get(ref, (None, None))[1] or {}
            if (cur.get('l2_status') == 'ack'
                    or any(w in (cur.get('note') or '') for w in ('retired', 'removed'))):
                category = 'retired_or_acked'
            elif (ref, issue.get('old_sha'), issue.get('current_sha')) in approved_map:
                category = 'approved_change'
            else:
                category = 'unexplained'
        issue['category'] = category
        classification[category] += 1
    counts.update(issue['reason'] for issue in issues)
    return {'counts': dict(counts), 'classification': dict(classification), 'issues': issues}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ledger', required=True, type=Path)
    parser.add_argument('--memory-dir', required=True, type=Path)
    parser.add_argument('--approved-changes', type=Path)
    args = parser.parse_args()
    approved = json.loads(args.approved_changes.read_text(encoding='utf-8')) if args.approved_changes else None
    result = audit(args.ledger, args.memory_dir, approved)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 2 if result['classification'].get('unexplained', 0) else 0


if __name__ == '__main__':
    raise SystemExit(main())
