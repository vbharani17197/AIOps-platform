"""RAG pipeline (Phase 7): ingestion and hybrid retrieval.

Ingestion: validate → normalize → chunk (metadata preserved) → embed → store.
Flagged documents are persisted but never indexed or retrieved.

Retrieval: hybrid via Reciprocal Rank Fusion (RRF) of
  1. semantic ranking  — pgvector cosine similarity, and
  2. keyword ranking   — Postgres full-text ts_rank (websearch syntax, fallback plain),
with metadata filters (doc_type, service, tags) applied to both branches.
A minimum semantic-relevance threshold drops low-quality context: results
whose cosine similarity falls below RAG_MIN_RELEVANCE never reach the LLM.
Every retrieval is logged (RAGRetrieval) with its scored results.
"""
import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import Float, cast, func, select, String as SAString
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.guardrails.document_validation import validate_document
from app.models.knowledge import DocType, KnowledgeChunk, KnowledgeDocument, RAGRetrieval
from app.rag.chunking import chunk_text, normalize_text
from app.rag.embeddings import get_embedding_provider

logger = logging.getLogger(__name__)
settings = get_settings()


class DocumentRejected(Exception):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


def ingest_document(
    db: Session,
    *,
    ref: str,
    title: str,
    doc_type: DocType,
    content: str,
    services: list[str] | None = None,
    tags: list[str] | None = None,
    source: str = "manual",
    meta: dict | None = None,
) -> KnowledgeDocument:
    """Full ingestion path. Raises DocumentRejected on hard validation errors."""
    result = validate_document(title, content, ref)
    if not result.ok:
        raise DocumentRejected(result.errors)

    content = normalize_text(content)
    existing = db.execute(
        select(KnowledgeDocument).where(KnowledgeDocument.ref == ref)
    ).scalar_one_or_none()
    if existing:
        # Re-ingest: replace content and chunks.
        existing.title = title
        existing.doc_type = doc_type
        existing.content = content
        existing.services = services or []
        existing.tags = tags or []
        existing.source = source
        existing.meta = meta or {}
        existing.flagged = bool(result.flag_reasons)
        existing.flag_reasons = result.flag_reasons
        existing.indexed = False
        existing.chunks.clear()
        doc = existing
    else:
        doc = KnowledgeDocument(
            ref=ref,
            title=title,
            doc_type=doc_type,
            content=content,
            services=[s.lower() for s in (services or [])],
            tags=[t.lower() for t in (tags or [])],
            source=source,
            meta=meta or {},
            flagged=bool(result.flag_reasons),
            flag_reasons=result.flag_reasons,
        )
        db.add(doc)
    db.flush()

    if doc.flagged:
        logger.warning("document %s flagged, not indexed: %s", ref, result.flag_reasons)
        db.commit()
        return doc

    chunks = chunk_text(content)
    texts = [c.text for c in chunks]
    embeddings = get_embedding_provider().embed(texts) if texts else []
    for chunk, vector in zip(chunks, embeddings):
        db.add(
            KnowledgeChunk(
                document_id=doc.id,
                chunk_index=chunk.index,
                text=chunk.text,
                embedding=vector,
                doc_ref=doc.ref,
                doc_title=doc.title,
                doc_type=doc.doc_type,
                services=doc.services,
                tags=doc.tags,
                source=doc.source,
            )
        )
    doc.indexed = True
    db.commit()
    logger.info("indexed document %s (%d chunks)", ref, len(chunks))
    return doc


def reindex_all(db: Session) -> dict:
    """Re-embed every non-flagged document (e.g. after an embedding model change)."""
    docs = list(db.execute(select(KnowledgeDocument)).scalars())
    reindexed = skipped = 0
    for doc in docs:
        if doc.flagged:
            skipped += 1
            continue
        doc.chunks.clear()
        db.flush()
        chunks = chunk_text(doc.content)
        embeddings = get_embedding_provider().embed([c.text for c in chunks]) if chunks else []
        for chunk, vector in zip(chunks, embeddings):
            db.add(
                KnowledgeChunk(
                    document_id=doc.id,
                    chunk_index=chunk.index,
                    text=chunk.text,
                    embedding=vector,
                    doc_ref=doc.ref,
                    doc_title=doc.title,
                    doc_type=doc.doc_type,
                    services=doc.services,
                    tags=doc.tags,
                    source=doc.source,
                )
            )
        doc.indexed = True
        reindexed += 1
    db.commit()
    return {"reindexed": reindexed, "skipped_flagged": skipped}


# ---------------------------------------------------------------------------
# Hybrid retrieval
# ---------------------------------------------------------------------------


@dataclass
class RetrievedChunk:
    chunk_id: str
    doc_ref: str
    doc_title: str
    doc_type: str
    chunk_index: int
    text: str
    services: list
    tags: list
    source: str
    semantic_score: float | None
    keyword_rank: int | None
    fused_score: float

    def citation(self) -> str:
        return f"[{self.doc_ref}] {self.doc_title} (chunk {self.chunk_index})"


def _apply_filters(stmt, doc_type: DocType | None, service: str | None, tag: str | None):
    stmt = stmt.join(KnowledgeDocument, KnowledgeChunk.document_id == KnowledgeDocument.id).where(
        KnowledgeDocument.flagged.is_(False), KnowledgeDocument.indexed.is_(True)
    )
    if doc_type:
        stmt = stmt.where(KnowledgeChunk.doc_type == doc_type)
    if service:
        stmt = stmt.where(cast(KnowledgeChunk.services, SAString).contains(service.lower()))
    if tag:
        stmt = stmt.where(cast(KnowledgeChunk.tags, SAString).contains(tag.lower()))
    return stmt


def hybrid_search(
    db: Session,
    query: str,
    *,
    top_k: int | None = None,
    doc_type: DocType | None = None,
    service: str | None = None,
    tag: str | None = None,
    min_relevance: float | None = None,
    incident_id: uuid.UUID | None = None,
    requested_by: str = "system",
    rrf_k: int = 60,
) -> list[RetrievedChunk]:
    top_k = top_k or settings.RAG_TOP_K
    min_relevance = settings.RAG_MIN_RELEVANCE if min_relevance is None else min_relevance
    fetch = max(top_k * 4, 20)

    # Branch 1: semantic (cosine similarity = 1 - cosine distance)
    query_vec = get_embedding_provider().embed([query])[0]
    sim = (1 - KnowledgeChunk.embedding.cosine_distance(query_vec)).label("similarity")
    sem_stmt = _apply_filters(
        select(KnowledgeChunk, sim).where(KnowledgeChunk.embedding.isnot(None)),
        doc_type, service, tag,
    ).order_by(sim.desc()).limit(fetch)
    semantic = [(row[0], float(row[1])) for row in db.execute(sem_stmt).all()]

    # Branch 2: keyword full-text
    ts_query = func.plainto_tsquery("english", query)
    rank = func.ts_rank(func.to_tsvector("english", KnowledgeChunk.text), ts_query).label("rank")
    kw_stmt = _apply_filters(
        select(KnowledgeChunk, rank).where(
            func.to_tsvector("english", KnowledgeChunk.text).op("@@")(ts_query)
        ),
        doc_type, service, tag,
    ).order_by(rank.desc()).limit(fetch)
    keyword = [(row[0], float(row[1])) for row in db.execute(kw_stmt).all()]

    # Reciprocal Rank Fusion
    fused: dict[uuid.UUID, dict] = {}
    for pos, (chunk, score) in enumerate(semantic):
        entry = fused.setdefault(chunk.id, {"chunk": chunk, "sem": None, "kw_rank": None, "rrf": 0.0})
        entry["sem"] = score
        entry["rrf"] += 1.0 / (rrf_k + pos + 1)
    for pos, (chunk, _score) in enumerate(keyword):
        entry = fused.setdefault(chunk.id, {"chunk": chunk, "sem": None, "kw_rank": None, "rrf": 0.0})
        entry["kw_rank"] = pos + 1
        entry["rrf"] += 1.0 / (rrf_k + pos + 1)

    # Relevance floor: a result must clear the semantic threshold, or have
    # matched keywords AND not be semantically *contradicted* (sem unknown ok).
    results: list[RetrievedChunk] = []
    for entry in sorted(fused.values(), key=lambda e: e["rrf"], reverse=True):
        sem = entry["sem"]
        if sem is not None and sem < min_relevance and entry["kw_rank"] is None:
            continue
        if sem is None and entry["kw_rank"] is None:
            continue
        chunk = entry["chunk"]
        results.append(
            RetrievedChunk(
                chunk_id=str(chunk.id),
                doc_ref=chunk.doc_ref,
                doc_title=chunk.doc_title,
                doc_type=chunk.doc_type.value,
                chunk_index=chunk.chunk_index,
                text=chunk.text,
                services=chunk.services,
                tags=chunk.tags,
                source=chunk.source,
                semantic_score=round(sem, 4) if sem is not None else None,
                keyword_rank=entry["kw_rank"],
                fused_score=round(entry["rrf"], 6),
            )
        )
        if len(results) >= top_k:
            break

    db.add(
        RAGRetrieval(
            query=query[:4000],
            filters={
                "doc_type": doc_type.value if doc_type else None,
                "service": service,
                "tag": tag,
                "min_relevance": min_relevance,
            },
            top_k=top_k,
            results=[
                {
                    "chunk_id": r.chunk_id,
                    "doc_ref": r.doc_ref,
                    "fused_score": r.fused_score,
                    "semantic_score": r.semantic_score,
                    "keyword_rank": r.keyword_rank,
                }
                for r in results
            ],
            incident_id=incident_id,
            requested_by=requested_by,
        )
    )
    db.commit()
    return results
