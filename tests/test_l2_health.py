#!/usr/bin/env python3
"""L2 recall health uses absolute thresholds and detects config drift."""
import json
import os
from pathlib import Path
import sys
import tempfile

with tempfile.TemporaryDirectory(prefix='coremem-l2-health-') as d:
    root = Path(d)
    home, data, health = root / 'home', root / 'data', root / 'health'
    reports = root / 'golden' / 'reports'
    for p in (home, data, health, reports):
        p.mkdir(parents=True)
    os.environ.update(HOME=str(home), MEM_DATA_DIR=str(data),
                      MEM_CHECKUP_HEALTH_DIR=str(health),
                      MEM_DAILY_NOTES_DIR=str(root / 'memory'))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
    import memory_health as mh
    mh.GOLDEN_DIR = root / 'golden'
    def put(name, rate, cfg):
        (reports / name).write_text(json.dumps({'summary': {'derived': {'n': 200, 'hit': 0, 'rate': rate}},
                                                'config': cfg}))
    cfg = {'embedding_model': 'Qwen3-Embedding-0.6B', 'embedding_dim': 1024,
           'reranker': 'none', 'top_k': 20, 'graph_id': 'g', 'index_version': 'x'}
    put('l2kis-20260101.json', 79.5, cfg)
    put('l2kis-20260102.json', 79.5, cfg)
    c = mh.probe_l2_recall()
    assert c['level'] == 'yellow', c
    put('l2kis-20260103.json', 73.0, cfg)
    c = mh.probe_l2_recall()
    assert c['level'] == 'red', c
    put('l2kis-20260104.json', 90.0, cfg)
    c = mh.probe_l2_recall()
    assert c['level'] == 'green', c
    put('l2kis-20260105.json', 90.0, {**cfg, 'reranker': 'other'})
    c = mh.probe_l2_recall()
    assert c['level'] == 'yellow' and '配置变化' in c['detail'], c
print('PASS: L2 absolute threshold and config drift')
