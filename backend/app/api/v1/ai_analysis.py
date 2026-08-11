"""AI incident intelligence APIs (Phase 9).

POST /incidents/{id}/summarize        (OPERATOR+)
POST /incidents/{id}/rca              (OPERATOR+)
POST /incidents/{id}/recommendations  (OPERATOR+)
GET  /incidents/{id}/analysis         (any role — inspect stored AI output)

Failure contract:
  LLM unreachable      → 503 with a clear note; core pipeline unaffected.
  Invalid model output → 502 after bounded repair retries; nothing partial stored.
"""
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.v1.auth import get_current_user, require_role
from app.core.db import get_db
from app.llm.provider import LLMUnavailable
from app.llm.structured import StructuredOutputError
from app.models.ai import AIAnalysis, RecommendationStatus, RemediationRecommendation, RiskLevel
from app.models.core import RoleName, User
from app.models.incident import Incident
from app.rca.service import (
    generate_rca,
    generate_recommendations,
    generate_summary,
    latest_analyses,
)

router = APIRouter(tags=["ai-analysis"])


class AnalysisOut(BaseModel):
    id: UUID
    kind: str
    provider: str
    content: dict
    context_stats: dict
    unverified_citations: list
    created_by: str
    created_at: datetime

    model_config = {"from_attributes": True}


class RecommendationRow(BaseModel):
    id: UUID
    title: str
    description: str
    reason: str
    supporting_evidence: list
    risk_level: RiskLevel
    requires_approval: bool
    validation_steps: list
    rollback_steps: list
    status: RecommendationStatus
    status_reason: str
    decided_by: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class IncidentAnalyses(BaseModel):
    summary: AnalysisOut | None
    rca: AnalysisOut | None
    recommendation: AnalysisOut | None
    recommendations: list[RecommendationRow]


def _incident(db: Session, incident_id: UUID) -> Incident:
    incident = db.execute(
        select(Incident).where(Incident.id == incident_id).options(selectinload(Incident.alerts))
    ).scalar_one_or_none()
    if not incident:
        raise HTTPException(status_code=404, detail="incident not found")
    return incident


def _run(fn, db: Session, incident: Incident, username: str) -> AIAnalysis:
    try:
        return fn(db, incident, username)
    except LLMUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail={"error": "LLM provider unavailable", "note": str(exc),
                    "impact": "AI analysis unavailable; observability, alerting, correlation "
                              "and incident management continue to operate."},
        )
    except StructuredOutputError as exc:
        raise HTTPException(
            status_code=502,
            detail={"error": "LLM produced invalid output after retries",
                    "attempts": exc.attempts, "last_error": exc.last_error[:300]},
        )


@router.post("/incidents/{incident_id}/summarize", response_model=AnalysisOut)
def summarize(
    incident_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(RoleName.OPERATOR)),
) -> AnalysisOut:
    analysis = _run(generate_summary, db, _incident(db, incident_id), user.username)
    return AnalysisOut.model_validate(analysis)


@router.post("/incidents/{incident_id}/rca", response_model=AnalysisOut)
def rca(
    incident_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(RoleName.OPERATOR)),
) -> AnalysisOut:
    analysis = _run(generate_rca, db, _incident(db, incident_id), user.username)
    return AnalysisOut.model_validate(analysis)


@router.post("/incidents/{incident_id}/recommendations", response_model=AnalysisOut)
def recommendations(
    incident_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(RoleName.OPERATOR)),
) -> AnalysisOut:
    analysis = _run(generate_recommendations, db, _incident(db, incident_id), user.username)
    return AnalysisOut.model_validate(analysis)


@router.get("/incidents/{incident_id}/analysis", response_model=IncidentAnalyses,
            dependencies=[Depends(get_current_user)])
def get_analysis(incident_id: UUID, db: Session = Depends(get_db)) -> IncidentAnalyses:
    incident = _incident(db, incident_id)
    latest = latest_analyses(db, incident.id)
    recs = list(db.execute(
        select(RemediationRecommendation)
        .where(RemediationRecommendation.incident_id == incident.id)
        .order_by(RemediationRecommendation.created_at.desc())
    ).scalars())
    return IncidentAnalyses(
        summary=AnalysisOut.model_validate(latest["summary"]) if latest["summary"] else None,
        rca=AnalysisOut.model_validate(latest["rca"]) if latest["rca"] else None,
        recommendation=AnalysisOut.model_validate(latest["recommendation"])
        if latest["recommendation"] else None,
        recommendations=[RecommendationRow.model_validate(r) for r in recs],
    )
