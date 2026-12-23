"""Evaluation configuration snapshot: make reports comparable across runs."""
from __future__ import annotations
import json
import os
from pathlib import Path


def _index_version() -> str | None:
    data = Path(os.environ.get("MEM_DATA_DIR", Path.home() / ".coremem/data"))
    mem = Path(os.environ.get("MEM_DAILY_NOTES_DIR", Path.home() / ".coremem/memory"))
    parts = []
    # facts.db 在 memory 目录，l1_prefix_index.json 在 data 目录
    for p in (mem / "facts.db", data / "l1_prefix_index.json"):
        try:
            st = p.stat()
            parts.append(f"{p.name}:{st.st_size}:{st.st_mtime_ns}")
        except OSError:
            pass
    return "|".join(parts) if parts else None


def _graph_id() -> str | None:
    if os.environ.get("MEM_SEMANTIC_GRAPH_ID"):
        return os.environ["MEM_SEMANTIC_GRAPH_ID"]
    # 统一解析链（~/.coremem/plugmem/config.json → ~/.plugmem/config/plugmem.json）
    try:
        import plugmem_config
        return plugmem_config.plugmem_cfg().get("graph_id") or None
    except Exception:  # noqa: BLE001
        pass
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
