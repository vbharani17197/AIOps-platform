"""Analytics + notifications API (Phase 16).

GET  /api/v1/analytics/recurring-offenders   — services crossing the incident
                                                threshold, with a bug/enhancement
                                                suggestion (any authenticated role)
POST /api/v1/analytics/notifications/test     — send a test notification to the
                                                configured channels (ADMIN)
GET  /api/v1/analytics/status                 — whether analytics + notifications
                                                are configured (any role)
"""
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.v1.auth import get_current_user, require_role
from app.core.config import get_settings
from app.core.db import get_db
from app.models.core import RoleName, User

router = APIRouter(prefix="/analytics", tags=["analytics"])
settings = get_settings()


class Offender(BaseModel):
    service: str
    incident_count: int
    window_days: int
    suggested_classification: str
    rationale: str


class IntegrationStatus(BaseModel):
    analytics_enabled: bool
    analytics_configured: bool
    posthog_host: str
    notifications_enabled: bool
    teams_configured: bool


@router.get("/recurring-offenders", response_model=list[Offender],
            dependencies=[Depends(get_current_user)])
def recurring_offenders(
    db: Session = Depends(get_db),
    days: int = Query(default=30, ge=1, le=365),
) -> list[Offender]:
    from app.analytics.service import recurring_offenders as _offenders

    return [Offender(**o) for o in _offenders(db, days=days)]


@router.get("/status", response_model=IntegrationStatus,
            dependencies=[Depends(get_current_user)])
def integration_status() -> IntegrationStatus:
    return IntegrationStatus(
        analytics_enabled=settings.ANALYTICS_ENABLED,
        analytics_configured=bool(settings.ANALYTICS_ENABLED and settings.POSTHOG_PROJECT_KEY),
        posthog_host=settings.POSTHOG_HOST,
        notifications_enabled=settings.NOTIFICATIONS_ENABLED,
        teams_configured=bool(settings.NOTIFICATIONS_ENABLED and settings.TEAMS_WEBHOOK_URL),
    )


@router.post("/notifications/test")
def test_notification(user: User = Depends(require_role(RoleName.ADMIN))) -> dict:
    from app.notifications.channels import Notification
    from app.notifications.service import _dispatch

    result = _dispatch(Notification(
        title="AIOps test notification",
        summary=f"Test message triggered by {user.username}. If you see this in "
                "Teams, your Workflows webhook is configured correctly.",
        severity="INFO",
        facts={"Triggered by": user.username, "Channel test": "ok"},
        event_type="test",
    ))
    return {"dispatched": result}
