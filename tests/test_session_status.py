#!/usr/bin/env python3
"""The session API must prove absence; malformed success is unknown."""
import io
import json
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import plugmem_config as p

cfg = {'base_url': 'http://127.0.0.1:9', 'graph_id': 'fixture', 'api_key': ''}
valid = dict(session_id='sid', graph_id='fixture', count=0)
with patch.object(p, 'plugmem_cfg', return_value=cfg):
    for body, expected in [(valid, 0), ({**valid, 'count': 1}, 1),
                           ({'session_id': 'sid', 'graph_id': 'fixture'}, None),
                           ({**valid, 'count': False}, None), ({**valid, 'count': -1}, None),
                           ({**valid, 'graph_id': 'wrong'}, None),
                           ({**valid, 'session_id': 'wrong'}, None), ([], None)]:
        with patch('urllib.request.urlopen', return_value=io.BytesIO(json.dumps(body).encode())):
            count, error = p.session_status('sid')
            assert count == expected and bool(error) == (expected is None), (body, count, error)
print('PASS: explicit zero only, malformed and mismatched session responses stay unknown')
