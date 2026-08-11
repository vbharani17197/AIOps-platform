"""Alert generation (Phase 5).

Two configurable rule families convert raw signals into alerts:

- AnomalyClusterRule: N+ anomalies on the same (service, metric) inside the
  window become one alert. Repeated firing while an alert is OPEN merges into
  it (evidence, count, last_seen, severity escalation) — this is the
  duplicate-storm control.
- ErrorLogRule: N+ ERROR/CRITICAL logs for a service inside the window become
  one alert carrying the trace IDs seen, which later feeds correlation.
"""
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.anomaly import Anomaly, Severity
from app.models.incident import Alert, AlertStatus
from app.models.telemetry import LogEvent, LogSeverity

logger = logging.getLogger(__name__)

_SEV_RANK = {Severity.LOW: 0, Severity.MEDIUM: 1, Severity.HIGH: 2, Severity.CRITICAL: 3}


def max_severity(a: Severity, b: Severity) -> Severity:
    return a if _SEV_RANK[a] >= _SEV_RANK[b] else b


@dataclass
class AlertRuleConfig:
    anomaly_min_count: int = 3          # anomalies per (service, metric) to alert
    error_log_min_count: int = 5        # ERROR/CRITICAL logs per service to alert
    merge_window_minutes: int = 30      # merge into an OPEN alert seen this recently


def _find_open_alert(db: Session, dedupe_key: str, since: datetime) -> Alert | None:
    stmt = (
        select(Alert)
        .where(
            Alert.dedupe_key == dedupe_key,
            Alert.status == AlertStatus.OPEN,
            Alert.last_seen >= since,
        )
        .order_by(Alert.last_seen.desc())
        .limit(1)
    )
    return db.execute(stmt).scalar_one_or_none()


def _upsert_alert(
    db: Session,
    *,
    dedupe_key: str,
    merge_since: datetime,
    title: str,
    description: str,
    source: str,
    rule: str,
    service: str,
    environment: str,
    severity: Severity,
    first_seen: datetime,
    last_seen: datetime,
    count: int,
    anomaly_ids: list[str] | None = None,
    log_ids: list[str] | None = None,
    trace_ids: list[str] | None = None,
    metric_evidence: dict | None = None,
) -> tuple[Alert, bool]:
    """Create a new alert or merge evidence into a live one. Returns (alert, created)."""
    existing = _find_open_alert(db, dedupe_key, merge_since)
    if existing:
        existing.last_seen = max(existing.last_seen, last_seen)
        existing.first_seen = min(existing.first_seen, first_seen)
        existing.count += count
        existing.severity = max_severity(existing.severity, severity)
        existing.anomaly_ids = sorted(set(existing.anomaly_ids) | set(anomaly_ids or []))
        existing.log_ids = sorted(set(existing.log_ids) | set(log_ids or []))
        existing.trace_ids = sorted(set(existing.trace_ids) | set(trace_ids or []))
        if metric_evidence:
            existing.metric_evidence = {**existing.metric_evidence, **metric_evidence}
        return existing, False

    alert = Alert(
        title=title,
        description=description,
        source=source,
        rule=rule,
        service=service,
        environment=environment,
        severity=severity,
        first_seen=first_seen,
        last_seen=last_seen,
        count=count,
        dedupe_key=dedupe_key,
        anomaly_ids=anomaly_ids or [],
        log_ids=log_ids or [],
        trace_ids=trace_ids or [],
        metric_evidence=metric_evidence or {},
    )
    db.add(alert)
    return alert, True


def run_alerting(
    db: Session,
    start: datetime | None = None,
    end: datetime | None = None,
    environment: str | None = None,
    config: AlertRuleConfig | None = None,
) -> dict:
    cfg = config or AlertRuleConfig()
    end = end or datetime.now(timezone.utc)
    start = start or (end - timedelta(hours=1))
    merge_since = end - timedelta(minutes=cfg.merge_window_minutes)
    created = merged = 0

    # ---- Rule 1: anomaly clusters per (service, metric, environment) ----
    stmt = select(Anomaly).where(Anomaly.timestamp >= start, Anomaly.timestamp <= end)
    if environment:
        stmt = stmt.where(Anomaly.environment == environment)
    groups: dict[tuple[str, str, str], list[Anomaly]] = {}
    for anomaly in db.execute(stmt).scalars():
        groups.setdefault((anomaly.service, anomaly.metric_name, anomaly.environment), []).append(anomaly)

    for (service, metric, env), anomalies in groups.items():
        if len(anomalies) < cfg.anomaly_min_count:
            continue
        anomalies.sort(key=lambda a: a.timestamp)
        severity = anomalies[0].severity
        for a in anomalies[1:]:
            severity = max_severity(severity, a.severity)
        worst = max(anomalies, key=lambda a: a.score)
        _, was_created = _upsert_alert(
            db,
            dedupe_key=f"anomaly|{env}|{service}|{metric}",
            merge_since=merge_since,
            title=f"Anomalous {metric} on {service}",
            description=(
                f"{len(anomalies)} anomalies detected on {service}/{metric} between "
                f"{anomalies[0].timestamp:%H:%M:%S} and {anomalies[-1].timestamp:%H:%M:%S} UTC. "
                f"Worst finding: {worst.explanation}"
            ),
            source="anomaly_rule",
            rule=f"anomaly_cluster(min={cfg.anomaly_min_count})",
            service=service,
            environment=env,
            severity=severity,
            first_seen=anomalies[0].timestamp,
            last_seen=anomalies[-1].timestamp,
            count=len(anomalies),
            anomaly_ids=[str(a.id) for a in anomalies],
            metric_evidence={
                metric: {
                    "observed_max": max(a.observed_value for a in anomalies),
                    "baseline": worst.baseline_value,
                    "expected_upper": worst.expected_upper,
                    "detectors": sorted({a.detector for a in anomalies}),
                }
            },
        )
        created += was_created
        merged += not was_created

    # ---- Rule 2: elevated error logs per (service, environment) ----
    stmt = select(LogEvent).where(
        LogEvent.timestamp >= start,
        LogEvent.timestamp <= end,
        LogEvent.severity.in_([LogSeverity.ERROR, LogSeverity.CRITICAL]),
    )
    if environment:
        stmt = stmt.where(LogEvent.environment == environment)
    log_groups: dict[tuple[str, str], list[LogEvent]] = {}
    for log in db.execute(stmt).scalars():
        log_groups.setdefault((log.service, log.environment), []).append(log)

    for (service, env), logs in log_groups.items():
        if len(logs) < cfg.error_log_min_count:
            continue
        logs.sort(key=lambda l: l.timestamp)
        has_critical = any(l.severity == LogSeverity.CRITICAL for l in logs)
        sample = logs[-1].message[:160]
        traces = sorted({l.trace_id for l in logs if l.trace_id})
        _, was_created = _upsert_alert(
            db,
            dedupe_key=f"errorlogs|{env}|{service}",
            merge_since=merge_since,
            title=f"Elevated error logs on {service}",
            description=(
                f"{len(logs)} ERROR/CRITICAL log events on {service} between "
                f"{logs[0].timestamp:%H:%M:%S} and {logs[-1].timestamp:%H:%M:%S} UTC. "
                f"Most recent: \"{sample}\""
            ),
            source="log_pattern",
            rule=f"error_log_burst(min={cfg.error_log_min_count})",
            service=service,
            environment=env,
            severity=Severity.CRITICAL if has_critical else Severity.HIGH,
            first_seen=logs[0].timestamp,
            last_seen=logs[-1].timestamp,
            count=len(logs),
            log_ids=[str(l.id) for l in logs[:200]],
            trace_ids=traces,
        )
        created += was_created
        merged += not was_created

    db.commit()
    result = {
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "alerts_created": created,
        "alerts_merged": merged,
    }
    logger.info("alerting run: %s", result)
    return result
