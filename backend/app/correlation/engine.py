"""Alert correlation and incident creation (Phase 5).

Deterministic, explainable correlation. Two alerts connect when they are
temporally close AND share at least one relationship:

- same service;
- dependency relationship in the service graph (within `max_hops`);
- shared trace IDs;
- same metric family across services (shared failure pattern).

Connected components with >= `min_group_size` alerts become an Incident. The
incident records human-readable `correlation_reasons`, the suspected origin
(the group service deepest in the dependency graph — the one the others
depend on), and the blast radius (affected services).
"""
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.alerting.engine import max_severity
from app.audit.service import record_audit
from app.models.core import Service, ServiceDependency
from app.models.incident import Alert, AlertStatus, Incident
from app.models.anomaly import Severity

logger = logging.getLogger(__name__)


@dataclass
class CorrelationConfig:
    temporal_gap_minutes: int = 10   # max gap between alert activity windows
    max_hops: int = 3                # dependency path length considered related
    min_group_size: int = 2


def load_dependency_edges(db: Session) -> dict[str, set[str]]:
    """service -> set of services it depends on (direct)."""
    edges: dict[str, set[str]] = defaultdict(set)
    stmt = select(Service.name, ServiceDependency.depends_on_id, ServiceDependency.service_id)
    rows = db.execute(
        select(ServiceDependency.service_id, ServiceDependency.depends_on_id)
    ).all()
    names = {s.id: s.name for s in db.execute(select(Service)).scalars()}
    for service_id, depends_on_id in rows:
        if service_id in names and depends_on_id in names:
            edges[names[service_id]].add(names[depends_on_id])
    return dict(edges)


def dependency_distance(edges: dict[str, set[str]], a: str, b: str, max_hops: int) -> int | None:
    """Shortest directed path a→b or b→a in the dependency graph, else None."""

    def bfs(src: str, dst: str) -> int | None:
        frontier, seen, depth = {src}, {src}, 0
        while frontier and depth < max_hops:
            depth += 1
            nxt = set()
            for node in frontier:
                for dep in edges.get(node, ()):  # follow "depends on"
                    if dep == dst:
                        return depth
                    if dep not in seen:
                        seen.add(dep)
                        nxt.add(dep)
            frontier = nxt
        return None

    return bfs(a, b) if bfs(a, b) is not None else bfs(b, a)


def _temporally_close(a: Alert, b: Alert, gap: timedelta) -> bool:
    """Activity windows [first_seen, last_seen] within `gap` of each other."""
    return a.first_seen <= b.last_seen + gap and b.first_seen <= a.last_seen + gap


def _metric_family(alert: Alert) -> str | None:
    if alert.source != "anomaly_rule":
        return None
    keys = list(alert.metric_evidence.keys())
    return keys[0] if keys else None


class _UnionFind:
    def __init__(self, items):
        self.parent = {i: i for i in items}

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb


def _suspected_origin(
    services: set[str],
    edges: dict[str, set[str]],
    alert_weight: dict[str, float] | None = None,
) -> str | None:
    """The group service most depended upon by other group services.

    Ties (e.g. two datastores each depended on by many group members) break
    toward the service with the loudest local alerts — the root cause usually
    alerts most severely at the origin itself.
    """
    weight = alert_weight or {}

    def reaches(src: str, dst: str) -> bool:
        frontier, seen = {src}, {src}
        while frontier:
            nxt = set()
            for node in frontier:
                for dep in edges.get(node, ()):
                    if dep == dst:
                        return True
                    if dep not in seen:
                        seen.add(dep)
                        nxt.add(dep)
            frontier = nxt
        return False

    best, best_key = None, (-1, -1.0)
    for candidate in sorted(services):
        reach = sum(1 for other in services if other != candidate and reaches(other, candidate))
        key = (reach, weight.get(candidate, 0.0))
        if key > best_key:
            best, best_key = candidate, key
    return best if best_key[0] > 0 else (next(iter(services)) if len(services) == 1 else best)


def run_correlation(
    db: Session,
    start: datetime | None = None,
    end: datetime | None = None,
    environment: str | None = None,
    config: CorrelationConfig | None = None,
) -> dict:
    cfg = config or CorrelationConfig()
    end = end or datetime.now(timezone.utc)
    start = start or (end - timedelta(hours=1))
    gap = timedelta(minutes=cfg.temporal_gap_minutes)

    stmt = select(Alert).where(
        Alert.status == AlertStatus.OPEN,
        Alert.last_seen >= start,
        Alert.first_seen <= end,
    )
    if environment:
        stmt = stmt.where(Alert.environment == environment)
    alerts = list(db.execute(stmt).scalars())
    if not alerts:
        return {"alerts_considered": 0, "incidents_created": 0, "incidents": []}

    edges = load_dependency_edges(db)
    uf = _UnionFind([a.id for a in alerts])
    pair_reasons: dict[tuple, list[str]] = {}

    for i, a in enumerate(alerts):
        for b in alerts[i + 1:]:
            if a.environment != b.environment or not _temporally_close(a, b, gap):
                continue
            reasons: list[str] = []
            if a.service == b.service:
                reasons.append(f"both alerts affect {a.service}")
            dist = dependency_distance(edges, a.service, b.service, cfg.max_hops)
            if a.service != b.service and dist is not None:
                lo, hi = sorted([a.service, b.service])
                reasons.append(
                    f"{lo} and {hi} are dependency-related ({dist} hop{'s' if dist > 1 else ''} apart)"
                )
            shared_traces = set(a.trace_ids) & set(b.trace_ids)
            if shared_traces:
                reasons.append(f"shared trace IDs detected ({', '.join(sorted(shared_traces)[:3])})")
            fam_a, fam_b = _metric_family(a), _metric_family(b)
            if fam_a and fam_a == fam_b and a.service != b.service:
                reasons.append(f"both services show anomalous {fam_a}")
            if reasons:
                uf.union(a.id, b.id)
                pair_reasons[(a.id, b.id)] = reasons

    groups: dict = defaultdict(list)
    for alert in alerts:
        groups[uf.find(alert.id)].append(alert)

    incidents_out = []
    created = 0
    created_incidents: list = []
    for members in groups.values():
        if len(members) < cfg.min_group_size:
            continue
        members.sort(key=lambda a: a.first_seen)
        services = {m.service for m in members}
        severity = members[0].severity
        for m in members[1:]:
            severity = max_severity(severity, m.severity)
        sev_rank = {Severity.LOW: 1, Severity.MEDIUM: 2, Severity.HIGH: 3, Severity.CRITICAL: 4}
        alert_weight: dict[str, float] = defaultdict(float)
        for m in members:
            alert_weight[m.service] += sev_rank[m.severity] * 10 + min(m.count, 50)
        origin = _suspected_origin(services, edges, dict(alert_weight))

        # Aggregate group-level reasons (deduplicated, ordered, capped).
        reasons: list[str] = []
        span = max(m.last_seen for m in members) - min(m.first_seen for m in members)
        reasons.append(
            f"{len(members)} alerts across {len(services)} service(s) occurred within "
            f"{max(1, int(span.total_seconds() // 60))} minutes"
        )
        seen = set()
        for (ida, idb), rs in pair_reasons.items():
            member_ids = {m.id for m in members}
            if ida in member_ids and idb in member_ids:
                for r in rs:
                    if r not in seen:
                        seen.add(r)
                        reasons.append(r)
        reasons = reasons[:12]
        if origin:
            reasons.append(f"suspected origin: {origin} (most depended-upon service in the group)")

        incident = Incident(
            title=f"{severity.value}: degradation around {origin or sorted(services)[0]} "
            f"({len(services)} services affected)",
            description=(
                "Automatically created from correlated alerts: "
                + "; ".join(m.title for m in members[:6])
                + ("…" if len(members) > 6 else "")
            ),
            severity=severity,
            environment=members[0].environment,
            started_at=min(m.first_seen for m in members),
            detected_at=datetime.now(timezone.utc),
            affected_services=sorted(services),
            suspected_origin=origin,
            correlation_reasons=reasons,
        )
        db.add(incident)
        db.flush()
        record_audit(
            db,
            username="system",
            action="incident.created",
            resource_type="incident",
            resource_id=str(incident.id),
            meta={"severity": incident.severity.value, "alerts": len(members),
                  "affected_services": incident.affected_services},
        )
        for m in members:
            m.status = AlertStatus.CORRELATED
            m.incident_id = incident.id
        created += 1
        created_incidents.append(incident)
        incidents_out.append(
            {
                "id": str(incident.id),
                "title": incident.title,
                "severity": incident.severity.value,
                "affected_services": incident.affected_services,
                "suspected_origin": incident.suspected_origin,
                "alerts": len(members),
                "correlation_reasons": reasons,
            }
        )

    db.commit()

    # Post-commit side effects: notify humans and record analytics. Both are
    # fail-soft — a webhook or analytics problem must never fail correlation.
    for incident in created_incidents:
        try:
            from app.notifications.service import notify_incident_created
            from app.analytics.service import track_incident_created

            notify_incident_created(incident)
            track_incident_created(incident)
        except Exception as exc:  # defensive
            logger.error("post-incident hooks failed for %s: %s", incident.id, exc)

    result = {
        "alerts_considered": len(alerts),
        "incidents_created": created,
        "incidents": incidents_out,
    }
    logger.info("correlation run: %d alerts -> %d incidents", len(alerts), created)
    return result
