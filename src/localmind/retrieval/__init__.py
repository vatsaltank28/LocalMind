"""Retrieval and output modes: what does the vault already know about a topic?"""

from localmind.retrieval.engine import ask, compare, render_markdown, search
from localmind.retrieval.models import MODES, RetrievalOptions, RetrievalResult
from localmind.retrieval.semantic import DEFAULT_MODEL, IndexReport, index_embeddings, semantic_available

__all__ = [
    "DEFAULT_MODEL",
    "MODES",
    "IndexReport",
    "RetrievalOptions",
    "RetrievalResult",
    "ask",
    "compare",
    "index_embeddings",
    "render_markdown",
    "search",
    "semantic_available",
]
