"""Evaluation configuration snapshot: make reports comparable across runs."""
from __future__ import annotations
import json
import os
from pathlib import Path


def _index_version() -> str | None:
    data = Path(os.environ.get("MEM_DATA_DIR", Path.home() / ".coremem/data"))
    parts = []
    for name in ("facts.db", "l1_prefix_index.json"):
        p = data / name
        try:
            st = p.stat()
            parts.append(f"{name}:{st.st_size}:{st.st_mtime_ns}")
        except OSError:
            pass
    return "|".join(parts) if parts else None


def _graph_id() -> str | None:
    if os.environ.get("MEM_SEMANTIC_GRAPH_ID"):
        return os.environ["MEM_SEMANTIC_GRAPH_ID"]
    p = Path.home() / ".coremem/plugmem/config.json"
    try:
        return json.loads(p.read_text()).get("defaultGraphId") or None
    except (OSError, ValueError):
        return None


def snapshot(*, top_k: int, reranker: str = "none", graph_id: str | None = None) -> dict:
    return {
        "embedding_model": os.environ.get("MEM_EMBED_MODEL", "Qwen3-Embedding-0.6B"),
        "embedding_dim": int(os.environ.get("MEM_EMBED_DIM", "1024")),
        "reranker": os.environ.get("MEM_RERANKER", reranker),
        "top_k": int(os.environ.get("MEM_EVAL_TOPK", str(top_k))),
        "graph_id": graph_id or _graph_id(),
        "index_version": _index_version(),
        "commit": os.environ.get("MEM_EVAL_COMMIT") or None,
    }


def diff(a: dict | None, b: dict | None) -> list[str]:
    """Return differing keys between two config snapshots (empty for legacy reports)."""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return []
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
