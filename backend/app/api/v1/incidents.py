"""Incident, topology, and audit APIs (Phase 6).

GET  /api/v1/incidents                 — filterable listing
GET  /api/v1/incidents/{id}            — detail with linked alerts
POST /api/v1/incidents/{id}/status     — validated lifecycle transition (OPERATOR+)
GET  /api/v1/incidents/{id}/evidence   — aggregated inspectable evidence
GET  /api/v1/incidents/{id}/timeline   — chronological narrative
GET  /api/v1/topology                  — service dependency graph
GET  /api/v1/audit                     — audit event listing
"""
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import cast, func, select, String as SAString
from sqlalchemy.orm import Session, selectinload

from app.api.v1.alerts import AlertOut
from app.api.v1.auth import get_current_user, require_role
from app.audit.service import list_audit_events
from app.core.db import get_db
from app.incidents.service import InvalidTransition, get_evidence, get_timeline, transition_incident
from app.models.anomaly import Severity
from app.models.audit import AuditResult
from app.models.core import RoleName, Service, ServiceDependency, User
from app.models.incident import Incident, IncidentStatus

router = APIRouter(tags=["incidents"])


class IncidentOut(BaseModel):
    id: UUID
    title: str
    description: str
    severity: Severity
    status: IncidentStatus
    environment: str
    started_at: datetime
    detected_at: datetime
    created_at: datetime
    updated_at: datetime
    affected_services: list
    suspected_origin: str | None
    correlation_reasons: list

    model_config = {"from_attributes": True}


class IncidentDetail(IncidentOut):
    alerts: list[AlertOut]


class PagedIncidents(BaseModel):
    total: int
    items: list[IncidentOut]


class StatusChange(BaseModel):
    status: IncidentStatus


class AnomalyEvidence(BaseModel):
    id: UUID
    timestamp: datetime
    service: str
    metric_name: str
    observed_value: float
    expected_upper: float
    severity: Severity
    detector: str
    explanation: str

    model_config = {"from_attributes": True}


class LogEvidence(BaseModel):
    id: UUID
    timestamp: datetime
    service: str
    severity: str
    message: str
    trace_id: str | None

    model_config = {"from_attributes": True}


class EvidenceOut(BaseModel):
    alerts: list[AlertOut]
    anomalies: list[AnomalyEvidence]
    logs: list[LogEvidence]
    metric_evidence: dict
    dependency_context: dict


class TimelineEvent(BaseModel):
    timestamp: datetime
    type: str
    summary: str


def _get_incident(db: Session, incident_id: UUID) -> Incident:
    incident = db.execute(
        select(Incident).where(Incident.id == incident_id).options(selectinload(Incident.alerts))
    ).scalar_one_or_none()
    if not incident:
        raise HTTPException(status_code=404, detail="incident not found")
    return incident


@router.get("/incidents", response_model=PagedIncidents, dependencies=[Depends(get_current_user)])
def list_incidents(
    db: Session = Depends(get_db),
    status: IncidentStatus | None = None,
    severity: Severity | None = None,
    service: str | None = None,
    environment: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> PagedIncidents:
    stmt = select(Incident)
    if status:
        stmt = stmt.where(Incident.status == status)
    if severity:
        stmt = stmt.where(Incident.severity == severity)
    if environment:
        stmt = stmt.where(Incident.environment == environment.lower())
    if service:
        stmt = stmt.where(cast(Incident.affected_services, SAString).contains(service.lower()))
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    items = (
        db.execute(stmt.order_by(Incident.detected_at.desc()).limit(limit).offset(offset))
        .scalars()
        .all()
    )
    return PagedIncidents(total=total, items=[IncidentOut.model_validate(i) for i in items])


@router.get(
    "/incidents/{incident_id}", response_model=IncidentDetail, dependencies=[Depends(get_current_user)]
)
def get_incident(incident_id: UUID, db: Session = Depends(get_db)) -> IncidentDetail:
    return IncidentDetail.model_validate(_get_incident(db, incident_id))


@router.post("/incidents/{incident_id}/status", response_model=IncidentOut)
def change_status(
    incident_id: UUID,
    change: StatusChange,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(RoleName.OPERATOR)),
) -> IncidentOut:
    incident = _get_incident(db, incident_id)
    try:
        transition_incident(db, incident, change.status, user.username)
    except InvalidTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return IncidentOut.model_validate(incident)


@router.get(
    "/incidents/{incident_id}/evidence",
    response_model=EvidenceOut,
    dependencies=[Depends(get_current_user)],
)
def incident_evidence(incident_id: UUID, db: Session = Depends(get_db)) -> EvidenceOut:
    incident = _get_incident(db, incident_id)
    ev = get_evidence(db, incident)
    return EvidenceOut(
        alerts=[AlertOut.model_validate(a) for a in ev["alerts"]],
        anomalies=[AnomalyEvidence.model_validate(a) for a in ev["anomalies"]],
        logs=[LogEvidence.model_validate(l) for l in ev["logs"]],
        metric_evidence=ev["metric_evidence"],
        dependency_context=ev["dependency_context"],
    )


@router.get(
    "/incidents/{incident_id}/timeline",
    response_model=list[TimelineEvent],
    dependencies=[Depends(get_current_user)],
)
def incident_timeline(incident_id: UUID, db: Session = Depends(get_db)) -> list[TimelineEvent]:
    incident = _get_incident(db, incident_id)
    return [TimelineEvent(**e) for e in get_timeline(db, incident)]


# ---------------------------------------------------------------------------
# Topology
# ---------------------------------------------------------------------------


class TopologyNode(BaseModel):
    name: str
    display_name: str
    tier: str


class TopologyEdge(BaseModel):
    service: str
    depends_on: str
    kind: str


class TopologyOut(BaseModel):
    nodes: list[TopologyNode]
    edges: list[TopologyEdge]


@router.get("/topology", response_model=TopologyOut, dependencies=[Depends(get_current_user)])
def topology(db: Session = Depends(get_db)) -> TopologyOut:
    services = list(db.execute(select(Service)).scalars())
    names = {s.id: s.name for s in services}
    edges = [
        TopologyEdge(service=names[e.service_id], depends_on=names[e.depends_on_id], kind=e.kind)
        for e in db.execute(select(ServiceDependency)).scalars()
        if e.service_id in names and e.depends_on_id in names
    ]
    return TopologyOut(
        nodes=[TopologyNode(name=s.name, display_name=s.display_name, tier=s.tier) for s in services],
        edges=edges,
    )


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------


class AuditOut(BaseModel):
    id: UUID
    created_at: datetime
    username: str
    action: str
    resource_type: str
    resource_id: str | None
    result: AuditResult
    meta: dict

    model_config = {"from_attributes": True}


class PagedAudit(BaseModel):
    total: int
    items: list[AuditOut]


@router.get("/audit", response_model=PagedAudit, dependencies=[Depends(get_current_user)])
def audit_events(
    db: Session = Depends(get_db),
    resource_type: str | None = None,
    resource_id: str | None = None,
    username: str | None = None,
    action: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> PagedAudit:
    total, items = list_audit_events(
        db, resource_type=resource_type, resource_id=resource_id,
        username=username, action=action, limit=limit, offset=offset,
    )
    return PagedAudit(total=total, items=[AuditOut.model_validate(i) for i in items])
