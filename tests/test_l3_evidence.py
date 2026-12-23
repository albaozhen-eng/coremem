#!/usr/bin/env python3
"""L3 evidence gate requires SHA and rejects retired evidence."""
import os
from pathlib import Path
import sys
import tempfile

with tempfile.TemporaryDirectory(prefix='coremem-l3-') as d:
    root = Path(d)
    mem = root / 'memory'
    mem.mkdir()
    (mem / '2026-01-01.md').write_text('- 2026-01-01T10:00:00+08:00 用户倾向于先取证再决策。\n')
    (mem / '2026-01-02.md').write_text('- 2026-01-02T10:00:00+08:00 用户倾向于先取证再决策。\n')
    os.environ.update(HOME=str(root), MEM_DAILY_NOTES_DIR=str(mem),
                      MEM_MEMORY_MD=str(root / 'MEMORY.md'))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
    import l3_schema_induct as L
    facts = L.load_facts(400)
    by = {f.ref: f for f in facts}
    a, b = facts[0], facts[1]
    ok, why = L.gate('behavior_pattern', '用户倾向于先取证再决策', '用户',
                     [a.ref, b.ref], by)
    assert not ok and why.startswith('G2_missing_sha'), why
    ok, why = L.gate('behavior_pattern', '用户倾向于先取证再决策', '用户',
                     [f'{a.ref}#{a.sha}', f'{b.ref}#deadbeef'], by)
    assert not ok and why.startswith('G2_sha_mismatch'), why
    ok, why = L.gate('behavior_pattern', '用户倾向于先取证再决策', '用户',
                     [f'{a.ref}#{a.sha}', f'{b.ref}#{b.sha}'], by)
    assert ok, why
    # retired evidence must fail even with matching SHA
    by_ret = dict(by)
    by_ret[a.ref] = L.Fact(a.ref, a.sha, a.text, a.day, retired=True)
    ok, why = L.gate('behavior_pattern', '用户倾向于先取证再决策', '用户',
                     [f'{a.ref}#{a.sha}', f'{b.ref}#{b.sha}'], by_ret)
    assert not ok and why.startswith('G2_retired_evidence'), why
    # revalidate must report missing sha and retired evidence
    L.L3.write_text('<!-- DERIVED:BEGIN 自动生成，勿手改 -->\n'
                    f'- **用户倾向于先取证再决策**\n  - 主体：用户｜证据：{a.ref}#{a.sha}, {b.ref}#{b.sha}\n'
                    '<!-- DERIVED:END -->\n')
    assert L.revalidate() == 0
    by_ret_ref = a.ref
    # replace source line with retired marker, revalidate needs fresh facts with retired
    (mem / '2026-01-01.md').write_text('- 2026-01-01T10:00:00+08:00 [已撤销] 用户倾向于先取证再决策。\n')
    fresh = {f.ref: f for f in L.load_facts(400)}
    rf = fresh[a.ref]
    L.L3.write_text('<!-- DERIVED:BEGIN 自动生成，勿手改 -->\n'
                    f'- **用户倾向于先取证再决策**\n  - 主体：用户｜证据：{rf.ref}#{rf.sha}, {b.ref}#{b.sha}\n'
                    '<!-- DERIVED:END -->\n')
    assert L.revalidate() == 1
print('PASS: L3 requires SHA and rejects retired evidence')
