"""Notification dispatch (Phase 16).

Builds domain notifications from platform events and routes them to the
configured channels, honouring per-event toggles. Every send is fail-soft:
exceptions are logged and swallowed so notification problems can never break
the AIOps pipeline (same contract as the LLM layer).
"""
from __future__ import annotations

import logging
from functools import lru_cache

from app.core.config import get_settings
from app.notifications.channels import (
    ConsoleChannel,
    Notification,
    NotificationChannel,
    TeamsChannel,
)

logger = logging.getLogger(__name__)
settings = get_settings()


@lru_cache
def _channels() -> list[NotificationChannel]:
    """Resolve active channels once. Console is always present as a fallback."""
    channels: list[NotificationChannel] = [ConsoleChannel()]
    if settings.NOTIFICATIONS_ENABLED and settings.TEAMS_WEBHOOK_URL:
        channels.append(TeamsChannel())
    return channels


def _dispatch(notification: Notification) -> dict:
    """Send to every channel; return per-channel result. Never raises."""
    results: dict[str, bool] = {}
    for channel in _channels():
        try:
            results[channel.name] = channel.send(notification)
        except Exception as exc:  # defensive: fail soft no matter what
            logger.error("notification channel %s raised: %s", channel.name, exc)
            results[channel.name] = False
    return results


def _incident_link(incident_id: str) -> str:
    return f"{settings.DASHBOARD_BASE_URL.rstrip('/')}/incidents/{incident_id}"


def notify_incident_created(incident) -> dict:
    if not settings.NOTIFY_ON_INCIDENT_CREATED:
        return {}
    n = Notification(
        title=f"New incident: {incident.title}",
        summary=(f"Correlated degradation across "
                 f"{len(incident.affected_services)} service(s). "
                 f"Suspected origin: {incident.suspected_origin or 'unknown'}."),
        severity=incident.severity.value if hasattr(incident.severity, "value") else str(incident.severity),
        facts={
            "Severity": incident.severity.value if hasattr(incident.severity, "value") else str(incident.severity),
            "Origin": incident.suspected_origin or "unknown",
            "Services": ", ".join(incident.affected_services[:6]),
            "Environment": incident.environment,
        },
        link_text="Open incident",
        link_url=_incident_link(str(incident.id)),
        event_type="incident_created",
    )
    return _dispatch(n)


def notify_critical_alert(alert) -> dict:
    if not settings.NOTIFY_ON_CRITICAL_ALERT:
        return {}
    sev = alert.severity.value if hasattr(alert.severity, "value") else str(alert.severity)
    if sev != "CRITICAL":
        return {}
    n = Notification(
        title=f"Critical alert: {alert.title}",
        summary=alert.description[:400],
        severity="CRITICAL",
        facts={
            "Service": alert.service,
            "Events": str(alert.count),
            "Environment": alert.environment,
        },
        event_type="critical_alert",
    )
    return _dispatch(n)


def notify_remediation_executed(execution, incident_id: str, change_report: dict | None = None) -> dict:
    if not settings.NOTIFY_ON_REMEDIATION_EXECUTED:
        return {}
    ok = execution.status.value == "SUCCEEDED" if hasattr(execution.status, "value") \
        else str(execution.status) == "SUCCEEDED"
    facts = {
        "Action": execution.action_id,
        "Result": execution.status.value if hasattr(execution.status, "value") else str(execution.status),
        "Duration": f"{execution.duration_ms} ms",
        "By": execution.executed_by,
    }
    if change_report and change_report.get("changes"):
        # Surface the headline metric change, e.g. "db_connections: 100 → 40"
        # or just the measured value when no before-value was captured.
        for ch in change_report["changes"][:3]:
            if ch.get("before") is not None:
                facts[ch["metric"]] = f"{ch['before']} → {ch['after']}"
            else:
                facts[ch["metric"]] = f"{ch['after']}"
    n = Notification(
        title=f"Remediation {'succeeded' if ok else 'failed'}: {execution.action_id}",
        summary=("Post-action verification passed." if ok
                 else "Post-action verification did not pass — review required."),
        severity="SUCCESS" if ok else "HIGH",
        facts=facts,
        link_text="Open incident",
        link_url=_incident_link(incident_id),
        event_type="remediation_executed",
    )
    return _dispatch(n)


def reset_channels_cache() -> None:
    """Test hook: re-resolve channels after settings change."""
    _channels.cache_clear()
