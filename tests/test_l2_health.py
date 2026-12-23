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
    # 月度调度（每月 1 日 05:00）→ 新鲜度阈值按 35/62 天，而非旧的 8 天
    import time as _t
    put('l2kis-20260107.json', 90.0, cfg)
    _p = reports / 'l2kis-20260107.json'
    for _days, _want in ((40, 'yellow'), (70, 'red')):
        _ts = _t.time() - _days * 86400
        os.utime(_p, (_ts, _ts))
        c = mh.probe_l2_recall()
        assert c['level'] == _want, (_days, c)
print('PASS: L2 absolute threshold and config drift')
