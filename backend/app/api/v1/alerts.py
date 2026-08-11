"""Alert APIs and the staged pipeline runner.

GET  /api/v1/alerts            — filterable listing (any role)
POST /api/v1/alerts/generate   — run alert rules over a window (OPERATOR+)
POST /api/v1/correlate         — run correlation over a window (OPERATOR+)
POST /api/v1/pipeline/run      — detect → alert → correlate in one call (OPERATOR+)
"""
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.alerting.engine import run_alerting
from app.anomaly_detection.runner import run_detection
from app.api.v1.auth import get_current_user, require_role
from app.core.db import get_db
from app.correlation.engine import run_correlation
from app.models.anomaly import Severity
from app.models.core import RoleName
from app.models.incident import Alert, AlertStatus

router = APIRouter(tags=["alerts"])


class AlertOut(BaseModel):
    id: UUID
    title: str
    description: str
    source: str
    rule: str
    service: str
    environment: str
    severity: Severity
    status: AlertStatus
    first_seen: datetime
    last_seen: datetime
    count: int
    trace_ids: list
    anomaly_ids: list
    metric_evidence: dict
    incident_id: UUID | None

    model_config = {"from_attributes": True}


class PagedAlerts(BaseModel):
    total: int
    items: list[AlertOut]


class WindowRequest(BaseModel):
    start: datetime | None = None
    end: datetime | None = None
    environment: str | None = Field(default=None, max_length=32)


@router.get("/alerts", response_model=PagedAlerts, dependencies=[Depends(get_current_user)])
def list_alerts(
    db: Session = Depends(get_db),
    service: str | None = None,
    environment: str | None = None,
    severity: Severity | None = None,
    status: AlertStatus | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> PagedAlerts:
    stmt = select(Alert)
    if service:
        stmt = stmt.where(Alert.service == service.lower())
    if environment:
        stmt = stmt.where(Alert.environment == environment.lower())
    if severity:
        stmt = stmt.where(Alert.severity == severity)
    if status:
        stmt = stmt.where(Alert.status == status)
    if start:
        stmt = stmt.where(Alert.last_seen >= start)
    if end:
        stmt = stmt.where(Alert.first_seen <= end)
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    items = (
        db.execute(stmt.order_by(Alert.last_seen.desc()).limit(limit).offset(offset))
        .scalars()
        .all()
    )
    return PagedAlerts(total=total, items=[AlertOut.model_validate(i) for i in items])


@router.post("/alerts/generate", dependencies=[Depends(require_role(RoleName.OPERATOR))])
def generate_alerts(req: WindowRequest, db: Session = Depends(get_db)) -> dict:
    return run_alerting(db, start=req.start, end=req.end, environment=req.environment)


@router.post("/correlate", dependencies=[Depends(require_role(RoleName.OPERATOR))])
def correlate(req: WindowRequest, db: Session = Depends(get_db)) -> dict:
    return run_correlation(db, start=req.start, end=req.end, environment=req.environment)


@router.post("/pipeline/run", dependencies=[Depends(require_role(RoleName.OPERATOR))])
def run_pipeline(req: WindowRequest, db: Session = Depends(get_db)) -> dict:
    """Detection → alerting → correlation over one window."""
    detection = run_detection(db, start=req.start, end=req.end)
    alerting = run_alerting(db, start=req.start, end=req.end, environment=req.environment)
    correlation = run_correlation(db, start=req.start, end=req.end, environment=req.environment)
    return {"detection": detection, "alerting": alerting, "correlation": correlation}
