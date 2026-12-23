#!/usr/bin/env python3
"""Evaluation config snapshots expose key control fields and differences."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import eval_config
c = eval_config.snapshot(top_k=20)
for k in ('embedding_model', 'embedding_dim', 'reranker', 'top_k', 'graph_id', 'index_version', 'commit'):
    assert k in c
assert eval_config.diff(c, {**c, 'reranker': 'x'}) == ['reranker']
assert eval_config.diff(None, c) == []
print('PASS: eval config snapshot and drift diff')
