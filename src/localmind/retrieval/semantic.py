"""Optional semantic search with locally computed embeddings (FastEmbed, ONNX, CPU).

* Never required: keyword search works without any of this installed.
* No external embedding API. The model runs on this machine.
* The model file is downloaded once, only when ``index_embeddings(..., allow_download=True)`` is called.
  After that, every call uses ``local_files_only=True``, so retrieval never touches the network.
"""

from __future__ import annotations

import math
import os
import struct
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel

from localmind.errors import DependencyMissingError, install_command
from localmind.vault.store import Vault

DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"  # MIT licence; ~67 MB quantised ONNX
MAX_EMBED_CHARS = 2000  # the model reads ~512 tokens; longer sections are embedded from their start
_models: dict[tuple[str, str, bool], Any] = {}


class IndexReport(BaseModel):
    model: str
    dimensions: int
    embedded: int
    already_indexed: int


def semantic_available() -> tuple[bool, str]:
    try:
        import fastembed  # noqa: F401
        import numpy  # noqa: F401
    except ImportError:
        return False, f"semantic search is not installed ({install_command('semantic')})"
    return True, "ok"


def _embedder(vault: Vault, model: str, allow_download: bool) -> Any:
    ok, reason = semantic_available()
    if not ok:
        raise DependencyMissingError(reason)
    from fastembed import TextEmbedding

    try:  # fastembed logs a loud ERROR when a model is not cached; LocalMind reports that itself
        from loguru import logger

        logger.disable("fastembed")
    except ImportError:  # pragma: no cover
        pass

    # Models live in <vault>/models (not backed up) unless LOCALMIND_MODELS_DIR points elsewhere.
    cache = os.environ.get("LOCALMIND_MODELS_DIR") or str(vault.home / "models")
    key = (model, cache, allow_download)
    if key not in _models:
        try:
            _models[key] = TextEmbedding(model_name=model, cache_dir=cache, local_files_only=not allow_download)
        except Exception as exc:
            if allow_download:
                raise
            raise DependencyMissingError(
                f"the embedding model {model} has not been downloaded yet; build the embedding index once with "
                "downloads allowed (CLI: localmind index --download; API: index_embeddings(vault, "
                "allow_download=True)). That is the only step that uses the network"
            ) from exc
    return _models[key]


def model_ready(vault: Vault, model: str = DEFAULT_MODEL) -> tuple[bool, str]:
    ok, reason = semantic_available()
    if not ok:
        return False, reason
    try:
        _embedder(vault, model, allow_download=False)
    except DependencyMissingError as exc:
        return False, str(exc)
    return True, "ok"


def _pack(vec: Sequence[float]) -> bytes:
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return struct.pack(f"<{len(vec)}f", *(v / norm for v in vec))


def index_embeddings(vault: Vault, model: str = DEFAULT_MODEL, *, allow_download: bool = False,
                     batch_size: int = 64) -> IndexReport:
    """Embed every current-version section that has no embedding for ``model`` yet."""
    emb = _embedder(vault, model, allow_download)
    with vault._db() as conn:  # the work list and the count from the same state
        todo = conn.execute(
            "SELECT c.id, c.ref_label, c.text FROM chunks c JOIN versions v ON v.id = c.version_id"
            " JOIN documents d ON d.id = c.document_id AND d.current_version = v.version"
            " WHERE NOT EXISTS (SELECT 1 FROM embeddings e WHERE e.chunk_id = c.id AND e.model = ?) ORDER BY c.id",
            (model,)).fetchall()
        already = int(conn.execute("SELECT COUNT(*) FROM embeddings WHERE model=?", (model,)).fetchone()[0])
    dim = 0
    for i in range(0, len(todo), batch_size):
        rows = todo[i:i + batch_size]
        texts = [f"{r['ref_label']}\n{r['text']}"[:MAX_EMBED_CHARS] for r in rows]
        vectors = [list(map(float, v)) for v in emb.embed(texts)]
        dim = len(vectors[0]) if vectors else dim
        with vault._tx() as c:
            c.executemany("INSERT OR REPLACE INTO embeddings(chunk_id, model, dim, vector) VALUES (?, ?, ?, ?)",
                          [(r["id"], model, len(v), _pack(v)) for r, v in zip(rows, vectors, strict=True)])
    if not dim:
        with vault._db() as conn:
            row = conn.execute("SELECT dim FROM embeddings WHERE model=? LIMIT 1", (model,)).fetchone()
        dim = int(row[0]) if row else 0
    return IndexReport(model=model, dimensions=dim, embedded=len(todo), already_indexed=already)


def has_embeddings(vault: Vault, model: str) -> bool:
    with vault._db() as conn:
        return conn.execute("SELECT 1 FROM embeddings WHERE model=? LIMIT 1", (model,)).fetchone() is not None


def semantic_rank(vault: Vault, query: str, chunk_filter_sql: str, params: list[Any], model: str,
                  limit: int) -> list[tuple[int, float]]:
    """Cosine similarity between the query and stored embeddings of the filtered sections.

    ``chunk_filter_sql`` is a trusted, internally built WHERE fragment over aliases c, v, d.
    """
    import numpy as np

    emb = _embedder(vault, model, allow_download=False)
    q = np.asarray(next(iter(emb.query_embed([query]))), dtype=np.float32)
    q /= np.linalg.norm(q) or 1.0
    # chunk_filter_sql is built internally from fixed columns and "?" placeholders; values are bound.
    with vault._db() as conn:
        rows = conn.execute(
            "SELECT e.chunk_id, e.vector FROM embeddings e JOIN chunks c ON c.id = e.chunk_id"  # noqa: S608
            " JOIN versions v ON v.id = c.version_id JOIN documents d ON d.id = c.document_id"
            f" WHERE e.model = ? AND {chunk_filter_sql}", [model, *params]).fetchall()
    if not rows:
        return []
    ids = np.fromiter((r[0] for r in rows), dtype=np.int64, count=len(rows))
    mat = np.frombuffer(b"".join(r[1] for r in rows), dtype="<f4").reshape(len(rows), -1)
    scores = mat @ q
    order = np.argsort(-scores)[:limit]
    return [(int(ids[i]), float(scores[i])) for i in order]
