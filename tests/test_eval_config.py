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
# graph_id 走统一配置解析链（含 ~/.plugmem/config/plugmem.json 回退）
import os, types
os.environ.pop("MEM_SEMANTIC_GRAPH_ID", None)
fake = types.ModuleType("plugmem_config")
fake.plugmem_cfg = lambda: {"graph_id": "g-test"}
sys.modules["plugmem_config"] = fake
try:
    assert eval_config.snapshot(top_k=20)["graph_id"] == "g-test"
finally:
    sys.modules.pop("plugmem_config", None)
# index_version 必须同时覆盖 memory 目录的 facts.db 与 data 目录的 l1_prefix_index.json
import tempfile
with tempfile.TemporaryDirectory() as td:
    d, m = Path(td) / "data", Path(td) / "memory"
    d.mkdir(); m.mkdir()
    (d / "l1_prefix_index.json").write_text("{}")
    (m / "facts.db").write_bytes(b"x")
    old = {k: os.environ.get(k) for k in ("MEM_DATA_DIR", "MEM_DAILY_NOTES_DIR")}
    os.environ["MEM_DATA_DIR"], os.environ["MEM_DAILY_NOTES_DIR"] = str(d), str(m)
    try:
        iv = eval_config.snapshot(top_k=15)["index_version"] or ""
        assert "facts.db" in iv and "l1_prefix_index.json" in iv, iv
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
print('PASS: eval config snapshot and drift diff')
