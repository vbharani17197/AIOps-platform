"""Product/operational analytics via PostHog (Phase 16).

Host-agnostic: works against PostHog Cloud (US/EU) or a self-hosted instance
by setting POSTHOG_HOST. Off by default; when disabled every call is a no-op.
All capture calls are fail-soft — analytics must never affect the pipeline.

Beyond raw event capture this module also derives the *incident-pattern*
signal you actually want from analytics: which services are recurring
offenders (crossing a configurable incident-count threshold), so operators can
decide "this recurring problem deserves an enhancement, not another restart."
The pattern query runs against the platform's own database (authoritative);
PostHog receives the events so the same trends are visible on dashboards.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()


@lru_cache
def _client():
    """Lazily construct a PostHog client, or None if disabled/misconfigured."""
    if not settings.ANALYTICS_ENABLED or not settings.POSTHOG_PROJECT_KEY:
        return None
    try:
        from posthog import Posthog

        return Posthog(
            project_api_key=settings.POSTHOG_PROJECT_KEY,
            host=settings.POSTHOG_HOST,
        )
    except Exception as exc:  # import or init failure must not break anything
        logger.error("failed to initialise PostHog client: %s", exc)
        return None


def capture(event: str, distinct_id: str = "aiops-platform", **properties) -> None:
    """Send one analytics event. No-op when disabled; never raises."""
    client = _client()
    if client is None:
        return
    try:
        client.capture(event, distinct_id=distinct_id, properties=properties)
    except Exception as exc:  # fail soft
        logger.error("analytics capture failed for %s: %s", event, exc)


# --- Convenience wrappers for the platform's key events ---------------------


def track_incident_created(incident) -> None:
    capture(
        "incident_created",
        distinct_id=str(incident.id),
        severity=getattr(incident.severity, "value", str(incident.severity)),
        suspected_origin=incident.suspected_origin,
        affected_service_count=len(incident.affected_services),
        affected_services=incident.affected_services,
        environment=incident.environment,
    )


def track_alert(alert) -> None:
    capture(
        "alert_generated",
        distinct_id=alert.service,
        severity=getattr(alert.severity, "value", str(alert.severity)),
        service=alert.service,
        event_count=alert.count,
        environment=alert.environment,
    )


def track_rca(incident_id: str, hypotheses: int, insufficient: bool, provider: str) -> None:
    capture(
        "rca_generated",
        distinct_id=str(incident_id),
        hypothesis_count=hypotheses,
        insufficient_evidence=insufficient,
        provider=provider,
    )


def track_remediation(execution, incident_id: str) -> None:
    capture(
        "remediation_executed",
        distinct_id=str(incident_id),
        action_id=execution.action_id,
        status=getattr(execution.status, "value", str(execution.status)),
        duration_ms=execution.duration_ms,
        executed_by=execution.executed_by,
    )


# --- Incident-pattern analysis (the "suggest an enhancement" signal) --------


def recurring_offenders(db: Session, days: int = 30, threshold: int | None = None) -> list[dict]:
    """Services whose suspected-origin incident count crosses the threshold.

    A recurring offender is a strong hint that the right response is a *code
    fix / enhancement*, not another one-off remediation. The result feeds both
    the analytics dashboard and (optionally) an operator's decision to file an
    enhancement rather than repeatedly remediate.
    """
    from app.models.incident import Incident  # local import avoids cycles

    threshold = threshold or settings.RECURRING_INCIDENT_THRESHOLD
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = db.execute(
        select(Incident.suspected_origin, func.count().label("n"))
        .where(Incident.detected_at >= since, Incident.suspected_origin.is_not(None))
        .group_by(Incident.suspected_origin)
        .having(func.count() >= threshold)
        .order_by(func.count().desc())
    ).all()

    offenders = []
    for origin, count in rows:
        suggestion = (
            "enhancement" if count >= threshold * 2 else "bug"
        )
        offenders.append({
            "service": origin,
            "incident_count": count,
            "window_days": days,
            "suggested_classification": suggestion,
            "rationale": (
                f"{origin} was the suspected origin of {count} incidents in the last "
                f"{days} days — recurring at this rate typically warrants a "
                f"{'design enhancement' if suggestion == 'enhancement' else 'targeted bug fix'} "
                "rather than repeated remediation."
            ),
        })
        capture("recurring_offender_detected", distinct_id=origin,
                incident_count=count, suggested_classification=suggestion)
    return offenders


def reset_client_cache() -> None:
    """Test hook: re-resolve the client after settings change."""
    _client.cache_clear()
