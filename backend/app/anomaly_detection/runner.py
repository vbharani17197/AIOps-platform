"""Anomaly detection runner: metrics → detectors → persisted anomalies.

Idempotent by fingerprint (detector|service|metric|env|timestamp): re-running
over an already-analysed window inserts nothing new.
"""
import hashlib
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.anomaly_detection.detectors import AnomalyDetector, Point, default_detectors
from app.models.anomaly import Anomaly
from app.models.telemetry import MetricPoint

logger = logging.getLogger(__name__)


def _series_keys(db: Session, start: datetime, end: datetime) -> list[tuple[str, str, str]]:
    stmt = (
        select(MetricPoint.service, MetricPoint.name, MetricPoint.environment)
        .where(MetricPoint.timestamp >= start, MetricPoint.timestamp <= end)
        .distinct()
    )
    return [tuple(row) for row in db.execute(stmt).all()]


def _load_series(
    db: Session, service: str, name: str, environment: str, start: datetime, end: datetime
) -> list[Point]:
    stmt = (
        select(MetricPoint.timestamp, MetricPoint.value)
        .where(
            MetricPoint.service == service,
            MetricPoint.name == name,
            MetricPoint.environment == environment,
            MetricPoint.timestamp >= start,
            MetricPoint.timestamp <= end,
        )
        .order_by(MetricPoint.timestamp.asc())
    )
    return [Point(ts, val) for ts, val in db.execute(stmt).all()]


def run_detection(
    db: Session,
    start: datetime | None = None,
    end: datetime | None = None,
    detectors: list[AnomalyDetector] | None = None,
    context_minutes: int = 30,
) -> dict:
    """Detect anomalies for all metric series active in [start, end].

    `context_minutes` of leading data is loaded before `start` so rolling
    baselines are warm at the window edge.
    """
    end = end or datetime.now(timezone.utc)
    start = start or (end - timedelta(hours=1))
    detectors = detectors or default_detectors()

    rows: list[dict] = []
    series_count = 0
    for service, name, environment in _series_keys(db, start, end):
        series = _load_series(
            db, service, name, environment, start - timedelta(minutes=context_minutes), end
        )
        if len(series) < 3:
            continue
        series_count += 1
        for detector in detectors:
            # Saturation detector is metric-aware: specialise it per series and
            # skip metrics without configured limits.
            active = detector
            if hasattr(detector, "for_metric"):
                active = detector.for_metric(name)
                if active is None:
                    continue
            for f in active.detect(series):
                if f.timestamp < start:  # findings in the warmup context are out of scope
                    continue
                identity = f"{f.detector}|{service}|{name}|{environment}|{f.timestamp.isoformat()}"
                rows.append(
                    {
                        "timestamp": f.timestamp,
                        "service": service,
                        "metric_name": name,
                        "environment": environment,
                        "observed_value": f.observed,
                        "baseline_value": f.baseline,
                        "expected_lower": f.expected_lower,
                        "expected_upper": f.expected_upper,
                        "score": f.score,
                        "detector": f.detector,
                        "severity": f.severity,
                        "explanation": f.explanation,
                        "fingerprint": hashlib.sha256(identity.encode()).hexdigest(),
                    }
                )

    inserted = 0
    if rows:
        stmt = pg_insert(Anomaly).values(rows).on_conflict_do_nothing(index_elements=["fingerprint"])
        inserted = db.execute(stmt).rowcount or 0
        db.commit()

    result = {
        "series_analysed": series_count,
        "findings": len(rows),
        "new_anomalies": inserted,
        "duplicates": len(rows) - inserted,
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "detectors": [d.name for d in detectors],
    }
    logger.info("anomaly detection run: %s", result)
    return result
