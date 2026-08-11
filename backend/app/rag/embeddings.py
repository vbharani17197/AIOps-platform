"""Embedding providers (Phase 7).

Abstraction so the embedding model is swappable:

- FastEmbedProvider: open-source BAAI/bge-small-en-v1.5 via fastembed
  (ONNX runtime — chosen over sentence-transformers/torch for the sandbox's
  1-vCPU, disk-constrained environment; same 384-dim space, same interface).
- HashEmbeddingProvider: deterministic, dependency-free fallback used in CI
  and when the model cannot be downloaded. Token-hash bag-of-words vectors —
  crude but stable, keeping tests hermetic and the platform degradable.
"""
import hashlib
import logging
import math
import re
from functools import lru_cache
from typing import Protocol

from app.core.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()


class EmbeddingProvider(Protocol):
    name: str
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]:  # pragma: no cover - protocol
        ...


class HashEmbeddingProvider:
    """Deterministic bag-of-hashed-tokens embedding. No external dependencies."""

    def __init__(self, dim: int | None = None):
        self.dim = dim or settings.EMBEDDING_DIM
        self.name = f"hash-embed-{self.dim}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * self.dim
            tokens = re.findall(r"[a-z0-9_]+", text.lower())
            for tok in tokens:
                h = int.from_bytes(hashlib.sha256(tok.encode()).digest()[:8], "big")
                vec[h % self.dim] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out


class FastEmbedProvider:
    """Open-source dense embeddings via fastembed (ONNX)."""

    def __init__(self, model_name: str | None = None):
        from fastembed import TextEmbedding  # local import: heavy at load time

        self.model_name = model_name or "BAAI/bge-small-en-v1.5"
        self.name = f"fastembed:{self.model_name}"
        self.dim = settings.EMBEDDING_DIM
        self._model = TextEmbedding(model_name=self.model_name)

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [vec.tolist() for vec in self._model.embed(texts)]


@lru_cache
def get_embedding_provider() -> EmbeddingProvider:
    if settings.EMBEDDING_PROVIDER == "hash":
        return HashEmbeddingProvider()
    try:
        return FastEmbedProvider()
    except Exception as exc:
        logger.error(
            "fastembed unavailable (%s: %s); falling back to hash embeddings — "
            "retrieval quality will be reduced",
            type(exc).__name__,
            exc,
        )
        return HashEmbeddingProvider()
