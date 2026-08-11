"""Telemetry query APIs (authenticated: any role can inspect data).

GET /api/v1/logs     — filter by service/environment/severity/trace, search, time range
GET /api/v1/metrics  — filter by name/service/environment, time range
"""
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.v1.auth import get_current_user
from app.core.db import get_db
from app.models.telemetry import LogEvent, LogSeverity, MetricPoint

router = APIRouter(tags=["telemetry"], dependencies=[Depends(get_current_user)])


class LogEventOut(BaseModel):
    id: UUID
    timestamp: datetime
    service: str
    environment: str
    severity: LogSeverity
    host: str | None
    trace_id: str | None
    correlation_id: str | None
    message: str
    meta: dict

    model_config = {"from_attributes": True}


class MetricPointOut(BaseModel):
    id: UUID
    timestamp: datetime
    name: str
    service: str
    environment: str
    value: float
    labels: dict

    model_config = {"from_attributes": True}


class PagedLogs(BaseModel):
    total: int
    items: list[LogEventOut]


class PagedMetrics(BaseModel):
    total: int
    items: list[MetricPointOut]


@router.get("/logs", response_model=PagedLogs)
def list_logs(
    db: Session = Depends(get_db),
    service: str | None = None,
    environment: str | None = None,
    severity: LogSeverity | None = None,
    trace_id: str | None = None,
    q: str | None = Query(default=None, max_length=256, description="message substring search"),
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    order: str = Query(default="desc", pattern="^(asc|desc)$"),
) -> PagedLogs:
    stmt = select(LogEvent)
    if service:
        stmt = stmt.where(LogEvent.service == service.lower())
    if environment:
        stmt = stmt.where(LogEvent.environment == environment.lower())
    if severity:
        stmt = stmt.where(LogEvent.severity == severity)
    if trace_id:
        stmt = stmt.where(LogEvent.trace_id == trace_id)
    if q:
        stmt = stmt.where(LogEvent.message.ilike(f"%{q}%"))
    if start:
        stmt = stmt.where(LogEvent.timestamp >= start)
    if end:
        stmt = stmt.where(LogEvent.timestamp <= end)

    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    order_col = LogEvent.timestamp.asc() if order == "asc" else LogEvent.timestamp.desc()
    items = db.execute(stmt.order_by(order_col).limit(limit).offset(offset)).scalars().all()
    return PagedLogs(total=total, items=[LogEventOut.model_validate(i) for i in items])


@router.get("/metrics", response_model=PagedMetrics)
def list_metrics(
    db: Session = Depends(get_db),
    name: str | None = None,
    service: str | None = None,
    environment: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = Query(default=500, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
    order: str = Query(default="asc", pattern="^(asc|desc)$"),
) -> PagedMetrics:
    stmt = select(MetricPoint)
    if name:
        stmt = stmt.where(MetricPoint.name == name.lower())
    if service:
        stmt = stmt.where(MetricPoint.service == service.lower())
    if environment:
        stmt = stmt.where(MetricPoint.environment == environment.lower())
    if start:
        stmt = stmt.where(MetricPoint.timestamp >= start)
    if end:
        stmt = stmt.where(MetricPoint.timestamp <= end)

    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    order_col = MetricPoint.timestamp.asc() if order == "asc" else MetricPoint.timestamp.desc()
    items = db.execute(stmt.order_by(order_col).limit(limit).offset(offset)).scalars().all()
    return PagedMetrics(total=total, items=[MetricPointOut.model_validate(i) for i in items])
