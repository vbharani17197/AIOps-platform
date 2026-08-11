"""Incident domain logic (Phase 6): lifecycle, evidence aggregation, timeline."""
import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import record_audit
from app.models.anomaly import Anomaly
from app.models.audit import AuditEvent
from app.models.core import Service, ServiceDependency
from app.models.incident import Alert, AlertStatus, Incident, IncidentStatus
from app.models.telemetry import LogEvent, LogSeverity

# Valid lifecycle transitions. CLOSED is terminal.
VALID_TRANSITIONS: dict[IncidentStatus, set[IncidentStatus]] = {
    IncidentStatus.OPEN: {IncidentStatus.INVESTIGATING, IncidentStatus.CLOSED},
    IncidentStatus.INVESTIGATING: {
        IncidentStatus.MITIGATING,
        IncidentStatus.RESOLVED,
        IncidentStatus.OPEN,
    },
    IncidentStatus.MITIGATING: {IncidentStatus.RESOLVED, IncidentStatus.INVESTIGATING},
    IncidentStatus.RESOLVED: {IncidentStatus.CLOSED, IncidentStatus.INVESTIGATING},
    IncidentStatus.CLOSED: set(),
}


class InvalidTransition(Exception):
    pass


def transition_incident(
    db: Session, incident: Incident, new_status: IncidentStatus, username: str
) -> Incident:
    if new_status not in VALID_TRANSITIONS[incident.status]:
        record_audit(
            db,
            username=username,
            action="incident.status_change",
            resource_type="incident",
            resource_id=str(incident.id),
            result="FAILURE",  # type: ignore[arg-type]
            meta={"from": incident.status.value, "to": new_status.value, "reason": "invalid transition"},
            commit=True,
        )
        raise InvalidTransition(
            f"cannot transition {incident.status.value} -> {new_status.value}; "
            f"valid: {sorted(s.value for s in VALID_TRANSITIONS[incident.status])}"
        )
    old = incident.status
    incident.status = new_status
    # Resolving or closing an incident resolves its still-active alerts.
    if new_status in (IncidentStatus.RESOLVED, IncidentStatus.CLOSED):
        for alert in incident.alerts:
            if alert.status in (AlertStatus.OPEN, AlertStatus.CORRELATED):
                alert.status = AlertStatus.RESOLVED
    record_audit(
        db,
        username=username,
        action="incident.status_change",
        resource_type="incident",
        resource_id=str(incident.id),
        meta={"from": old.value, "to": new_status.value},
    )
    db.commit()
    return incident


def get_evidence(db: Session, incident: Incident, cap: int = 200) -> dict:
    """Aggregate the inspectable evidence backing an incident."""
    alerts = incident.alerts

    anomaly_ids: list[uuid.UUID] = []
    log_ids: list[uuid.UUID] = []
    for a in alerts:
        anomaly_ids += [uuid.UUID(x) for x in a.anomaly_ids[:cap]]
        # Per-alert cap: no single noisy alert may crowd out the others'
        # referenced logs in the combined evidence set.
        log_ids += [uuid.UUID(x) for x in a.log_ids[:40]]

    anomalies = []
    if anomaly_ids:
        anomalies = list(
            db.execute(
                select(Anomaly)
                .where(Anomaly.id.in_(anomaly_ids[:cap]))
                .order_by(Anomaly.timestamp.asc())
            ).scalars()
        )

    logs = []
    if log_ids:
        logs = list(
            db.execute(
                select(LogEvent).where(LogEvent.id.in_(log_ids[:cap])).order_by(LogEvent.timestamp.asc())
            ).scalars()
        )
    # Supplement with high-severity logs from affected services in the window
    # (alerts cap stored log ids; the incident window can hold more context).
    window_logs = list(
        db.execute(
            select(LogEvent)
            .where(
                LogEvent.service.in_(incident.affected_services),
                LogEvent.environment == incident.environment,
                LogEvent.timestamp >= incident.started_at - timedelta(minutes=5),
                LogEvent.timestamp <= incident.detected_at + timedelta(minutes=5),
                LogEvent.severity.in_([LogSeverity.ERROR, LogSeverity.CRITICAL]),
            )
            .order_by(LogEvent.timestamp.desc())
            .limit(cap)
        ).scalars()
    )
    seen = {l.id for l in logs}
    logs += [l for l in window_logs if l.id not in seen]
    # Newest-first before capping: the freshest signals are the most valuable
    # evidence and must never be crowded out by older alert-referenced logs.
    logs.sort(key=lambda l: l.timestamp, reverse=True)

    metric_evidence: dict = {}
    for a in alerts:
        for metric, ev in a.metric_evidence.items():
            metric_evidence.setdefault(a.service, {})[metric] = ev

    # Dependency context: the subgraph induced by affected services.
    names = {s.id: s.name for s in db.execute(select(Service)).scalars()}
    affected = set(incident.affected_services)
    dep_edges = [
        {"service": names[e.service_id], "depends_on": names[e.depends_on_id]}
        for e in db.execute(select(ServiceDependency)).scalars()
        if names.get(e.service_id) in affected and names.get(e.depends_on_id) in affected
    ]

    return {
        "alerts": alerts,
        "anomalies": anomalies[:cap],
        "logs": logs[:cap],
        "metric_evidence": metric_evidence,
        "dependency_context": {
            "affected_services": sorted(affected),
            "suspected_origin": incident.suspected_origin,
            "edges": dep_edges,
        },
    }


def get_timeline(db: Session, incident: Incident) -> list[dict]:
    """Chronological narrative of the incident from real recorded data."""
    events: list[dict] = [
        {
            "timestamp": incident.started_at,
            "type": "signal",
            "summary": "first correlated signal observed",
        },
        {
            "timestamp": incident.detected_at,
            "type": "incident",
            "summary": f"incident created ({incident.severity.value}) — {incident.title}",
        },
    ]
    for alert in incident.alerts:
        events.append(
            {
                "timestamp": alert.first_seen,
                "type": "alert",
                "summary": f"[{alert.severity.value}] {alert.title} (evidence count: {alert.count})",
            }
        )
    audit_events = db.execute(
        select(AuditEvent).where(
            AuditEvent.resource_type == "incident",
            AuditEvent.resource_id == str(incident.id),
        )
    ).scalars()
    for ev in audit_events:
        detail = ""
        if ev.action == "incident.status_change" and "to" in ev.meta:
            detail = f": {ev.meta.get('from')} → {ev.meta.get('to')}"
        events.append(
            {
                "timestamp": ev.created_at,
                "type": "audit",
                "summary": f"{ev.action}{detail} by {ev.username} ({ev.result.value})",
            }
        )
    events.sort(key=lambda e: e["timestamp"])
    return events
