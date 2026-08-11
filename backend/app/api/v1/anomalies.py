"""Anomaly APIs.

GET  /api/v1/anomalies         — filterable, paginated listing (any role)
POST /api/v1/anomalies/detect  — run detection over a window (OPERATOR+)
"""
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.anomaly_detection.runner import run_detection
from app.api.v1.auth import get_current_user, require_role
from app.core.db import get_db
from app.models.anomaly import Anomaly, Severity
from app.models.core import RoleName

router = APIRouter(prefix="/anomalies", tags=["anomalies"])


class AnomalyOut(BaseModel):
    id: UUID
    timestamp: datetime
    service: str
    metric_name: str
    environment: str
    observed_value: float
    baseline_value: float
    expected_lower: float
    expected_upper: float
    score: float
    detector: str
    severity: Severity
    explanation: str

    model_config = {"from_attributes": True}


class PagedAnomalies(BaseModel):
    total: int
    items: list[AnomalyOut]


class DetectRequest(BaseModel):
    start: datetime | None = None
    end: datetime | None = None
    context_minutes: int = Field(default=30, ge=0, le=720)


@router.get("", response_model=PagedAnomalies, dependencies=[Depends(get_current_user)])
def list_anomalies(
    db: Session = Depends(get_db),
    service: str | None = None,
    metric: str | None = None,
    severity: Severity | None = None,
    detector: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    min_score: float | None = Query(default=None, ge=0),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> PagedAnomalies:
    stmt = select(Anomaly)
    if service:
        stmt = stmt.where(Anomaly.service == service.lower())
    if metric:
        stmt = stmt.where(Anomaly.metric_name == metric.lower())
    if severity:
        stmt = stmt.where(Anomaly.severity == severity)
    if detector:
        stmt = stmt.where(Anomaly.detector.ilike(f"{detector}%"))
    if start:
        stmt = stmt.where(Anomaly.timestamp >= start)
    if end:
        stmt = stmt.where(Anomaly.timestamp <= end)
    if min_score is not None:
        stmt = stmt.where(Anomaly.score >= min_score)

    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    items = (
        db.execute(stmt.order_by(Anomaly.timestamp.desc()).limit(limit).offset(offset))
        .scalars()
        .all()
    )
    return PagedAnomalies(total=total, items=[AnomalyOut.model_validate(i) for i in items])


@router.post("/detect", dependencies=[Depends(require_role(RoleName.OPERATOR))])
def detect(req: DetectRequest, db: Session = Depends(get_db)) -> dict:
    return run_detection(db, start=req.start, end=req.end, context_minutes=req.context_minutes)
