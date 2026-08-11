"""Document normalization and chunking (Phase 7).

Paragraph-aware chunking: paragraphs are packed into chunks up to
`chunk_size` characters with `overlap` characters of trailing context carried
into the next chunk. Every chunk preserves full document metadata.
"""
import re
from dataclasses import dataclass

from app.core.config import get_settings

settings = get_settings()


def normalize_text(text: str) -> str:
    """Normalize whitespace and line endings; strip control characters."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


@dataclass
class Chunk:
    index: int
    text: str


def chunk_text(
    text: str,
    chunk_size: int | None = None,
    overlap: int | None = None,
) -> list[Chunk]:
    chunk_size = chunk_size or settings.RAG_CHUNK_SIZE
    overlap = overlap if overlap is not None else settings.RAG_CHUNK_OVERLAP
    text = normalize_text(text)
    if not text:
        return []

    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[Chunk] = []
    current = ""

    def flush():
        nonlocal current
        if current.strip():
            chunks.append(Chunk(index=len(chunks), text=current.strip()))
            current = current[-overlap:] if overlap else ""

    for para in paragraphs:
        # A paragraph larger than the chunk size is split on sentence-ish
        # boundaries so no chunk explodes past the budget.
        if len(para) > chunk_size:
            pieces = re.split(r"(?<=[.!?])\s+", para)
        else:
            pieces = [para]
        for piece in pieces:
            if current and len(current) + len(piece) + 2 > chunk_size:
                flush()
            current = f"{current}\n\n{piece}" if current else piece
            while len(current) > chunk_size * 1.5:  # pathological unbroken text
                head, current = current[:chunk_size], current[chunk_size - overlap:]
                chunks.append(Chunk(index=len(chunks), text=head.strip()))
    if current.strip():
        chunks.append(Chunk(index=len(chunks), text=current.strip()))
    return chunks
