"""Knowledge base models (Phase 7).

Design note (deviation from the spec's entity list, documented): historical
incidents, runbooks, postmortems, and troubleshooting guides share one
KnowledgeDocument table discriminated by `doc_type`, with type-specific
structure in `meta`. A single table keeps validation, chunking, embedding,
retrieval, and citations on one code path — separate HistoricalIncident and
Runbook tables would duplicate the entire RAG pipeline for no gain.

KnowledgeChunk carries a pgvector embedding plus the full metadata each chunk
must preserve (document ID, title, type, service, tags, source, chunk ID).

RAGRetrieval logs every retrieval (query, filters, scored results) for audit
and offline evaluation.
"""
import enum
import uuid

from pgvector.sqlalchemy import Vector
from sqlalchemy import Boolean, Enum, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.config import get_settings
from app.core.db import Base
from app.models.base import TimestampMixin, UUIDPrimaryKeyMixin

settings = get_settings()


class DocType(str, enum.Enum):
    HISTORICAL_INCIDENT = "HISTORICAL_INCIDENT"
    RUNBOOK = "RUNBOOK"
    POSTMORTEM = "POSTMORTEM"
    TROUBLESHOOTING = "TROUBLESHOOTING"


class KnowledgeDocument(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "knowledge_documents"
    __table_args__ = (Index("ix_kdocs_type", "doc_type"),)

    ref: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)  # e.g. RB-DB-002
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    doc_type: Mapped[DocType] = mapped_column(Enum(DocType, name="doc_type"), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    services: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    tags: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    source: Mapped[str] = mapped_column(String(256), nullable=False, default="manual")
    meta: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    # RAG-poisoning defense: documents failing validation are flagged with
    # reasons and excluded from retrieval.
    flagged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    flag_reasons: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    indexed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    chunks: Mapped[list["KnowledgeChunk"]] = relationship(
        "KnowledgeChunk", back_populates="document", cascade="all, delete-orphan"
    )


class KnowledgeChunk(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        Index("ix_kchunks_document", "document_id"),
        Index(
            "ix_kchunks_text_trgm",
            "text",
            postgresql_using="gin",
            postgresql_ops={"text": "gin_trgm_ops"},
        ),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_documents.id", ondelete="CASCADE"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(settings.EMBEDDING_DIM), nullable=True
    )
    # Denormalised metadata each chunk must preserve for filtering + citations.
    doc_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    doc_title: Mapped[str] = mapped_column(String(256), nullable=False)
    doc_type: Mapped[DocType] = mapped_column(
        Enum(DocType, name="doc_type", create_type=False), nullable=False
    )
    services: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    tags: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    source: Mapped[str] = mapped_column(String(256), nullable=False, default="manual")

    document: Mapped[KnowledgeDocument] = relationship("KnowledgeDocument", back_populates="chunks")


class RAGRetrieval(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "rag_retrievals"

    query: Mapped[str] = mapped_column(Text, nullable=False)
    filters: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    top_k: Mapped[int] = mapped_column(Integer, nullable=False)
    results: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("incidents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    requested_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
