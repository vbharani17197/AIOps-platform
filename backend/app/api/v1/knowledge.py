"""Knowledge base + RAG APIs (Phase 7).

POST /api/v1/knowledge/documents      — ingest a document (ADMIN)
GET  /api/v1/knowledge/documents      — list (any role)
GET  /api/v1/knowledge/documents/{id} — detail (any role)
POST /api/v1/knowledge/search         — hybrid retrieval test (any role)
POST /api/v1/knowledge/reindex        — re-embed corpus (ADMIN)
POST /api/v1/incidents/{id}/retrieve  — retrieve similar incidents + runbooks (OPERATOR+)
"""
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api.v1.auth import get_current_user, require_role
from app.audit.service import record_audit
from app.core.db import get_db
from app.models.core import RoleName, User
from app.models.incident import Incident
from app.models.knowledge import DocType, KnowledgeDocument
from app.rag.incident_retrieval import retrieve_for_incident
from app.rag.service import DocumentRejected, hybrid_search, ingest_document, reindex_all

router = APIRouter(tags=["knowledge"])


class DocumentIn(BaseModel):
    ref: str = Field(min_length=2, max_length=64)
    title: str = Field(min_length=1, max_length=256)
    doc_type: DocType
    content: str = Field(min_length=1)
    services: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    source: str = "api"
    meta: dict = Field(default_factory=dict)


class DocumentOut(BaseModel):
    id: UUID
    ref: str
    title: str
    doc_type: DocType
    services: list
    tags: list
    source: str
    flagged: bool
    flag_reasons: list
    indexed: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class DocumentDetail(DocumentOut):
    content: str
    meta: dict
    chunk_count: int = 0


class PagedDocuments(BaseModel):
    total: int
    items: list[DocumentOut]


class SearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=20)
    doc_type: DocType | None = None
    service: str | None = None
    tag: str | None = None
    min_relevance: float | None = Field(default=None, ge=0, le=1)


class RetrievedChunkOut(BaseModel):
    chunk_id: str
    doc_ref: str
    doc_title: str
    doc_type: str
    chunk_index: int
    text: str
    services: list
    tags: list
    semantic_score: float | None
    keyword_rank: int | None
    fused_score: float
    citation: str


def _chunk_out(r) -> RetrievedChunkOut:
    return RetrievedChunkOut(
        chunk_id=r.chunk_id, doc_ref=r.doc_ref, doc_title=r.doc_title, doc_type=r.doc_type,
        chunk_index=r.chunk_index, text=r.text, services=r.services, tags=r.tags,
        semantic_score=r.semantic_score, keyword_rank=r.keyword_rank,
        fused_score=r.fused_score, citation=r.citation(),
    )


@router.post("/knowledge/documents", response_model=DocumentOut, status_code=201)
def create_document(
    doc: DocumentIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(RoleName.ADMIN)),
) -> DocumentOut:
    try:
        created = ingest_document(
            db,
            ref=doc.ref, title=doc.title, doc_type=doc.doc_type, content=doc.content,
            services=doc.services, tags=doc.tags, source=doc.source, meta=doc.meta,
        )
    except DocumentRejected as exc:
        record_audit(db, username=user.username, action="knowledge.document_rejected",
                     resource_type="knowledge_document", resource_id=doc.ref,
                     result="FAILURE", meta={"errors": exc.errors}, commit=True)  # type: ignore[arg-type]
        raise HTTPException(status_code=422, detail={"errors": exc.errors})
    record_audit(db, username=user.username, action="knowledge.document_ingested",
                 resource_type="knowledge_document", resource_id=created.ref,
                 meta={"flagged": created.flagged, "reasons": created.flag_reasons}, commit=True)
    return DocumentOut.model_validate(created)


@router.get("/knowledge/documents", response_model=PagedDocuments,
            dependencies=[Depends(get_current_user)])
def list_documents(
    db: Session = Depends(get_db),
    doc_type: DocType | None = None,
    flagged: bool | None = None,
    q: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> PagedDocuments:
    stmt = select(KnowledgeDocument)
    if doc_type:
        stmt = stmt.where(KnowledgeDocument.doc_type == doc_type)
    if flagged is not None:
        stmt = stmt.where(KnowledgeDocument.flagged.is_(flagged))
    if q:
        stmt = stmt.where(KnowledgeDocument.title.ilike(f"%{q}%"))
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    items = db.execute(
        stmt.order_by(KnowledgeDocument.ref).limit(limit).offset(offset)
    ).scalars().all()
    return PagedDocuments(total=total, items=[DocumentOut.model_validate(d) for d in items])


@router.get("/knowledge/documents/{document_id}", response_model=DocumentDetail,
            dependencies=[Depends(get_current_user)])
def get_document(document_id: UUID, db: Session = Depends(get_db)) -> DocumentDetail:
    doc = db.execute(
        select(KnowledgeDocument)
        .where(KnowledgeDocument.id == document_id)
        .options(selectinload(KnowledgeDocument.chunks))
    ).scalar_one_or_none()
    if not doc:
        raise HTTPException(status_code=404, detail="document not found")
    out = DocumentDetail.model_validate(doc)
    out.chunk_count = len(doc.chunks)
    return out


@router.post("/knowledge/search", response_model=list[RetrievedChunkOut])
def search(
    req: SearchRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[RetrievedChunkOut]:
    results = hybrid_search(
        db, req.query, top_k=req.top_k, doc_type=req.doc_type,
        service=req.service, tag=req.tag, min_relevance=req.min_relevance,
        requested_by=user.username,
    )
    return [_chunk_out(r) for r in results]


@router.post("/knowledge/reindex")
def reindex(
    db: Session = Depends(get_db),
    user: User = Depends(require_role(RoleName.ADMIN)),
) -> dict:
    result = reindex_all(db)
    record_audit(db, username=user.username, action="knowledge.reindex",
                 resource_type="knowledge_base", meta=result, commit=True)
    return result


class IncidentRetrievalOut(BaseModel):
    query: str
    similar_incidents: list[RetrievedChunkOut]
    runbooks: list[RetrievedChunkOut]


@router.post("/incidents/{incident_id}/retrieve", response_model=IncidentRetrievalOut)
def incident_retrieve(
    incident_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(RoleName.OPERATOR)),
) -> IncidentRetrievalOut:
    incident = db.execute(
        select(Incident).where(Incident.id == incident_id).options(selectinload(Incident.alerts))
    ).scalar_one_or_none()
    if not incident:
        raise HTTPException(status_code=404, detail="incident not found")
    result = retrieve_for_incident(db, incident, requested_by=user.username)
    record_audit(db, username=user.username, action="rag.incident_retrieval",
                 resource_type="incident", resource_id=str(incident.id),
                 meta={"similar": [r.doc_ref for r in result["similar_incidents"]],
                       "runbooks": [r.doc_ref for r in result["runbooks"]]}, commit=True)
    return IncidentRetrievalOut(
        query=result["query"],
        similar_incidents=[_chunk_out(r) for r in result["similar_incidents"]],
        runbooks=[_chunk_out(r) for r in result["runbooks"]],
    )
