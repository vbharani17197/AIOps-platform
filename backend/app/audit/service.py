"""Audit recording service.

Every security-relevant platform action calls `record_audit`. Metadata is
recursively secret-redacted before persistence — audit logs must never store
credentials (requirement: never store secrets in audit logs).
"""
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import redact_secrets
from app.models.audit import AuditEvent, AuditResult

logger = logging.getLogger(__name__)

_MAX_META_STR = 2000


def _redact(value: Any) -> Any:
    if isinstance(value, str):
        return redact_secrets(value)[:_MAX_META_STR]
    if isinstance(value, dict):
        return {k: _redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v) for v in value[:50]]
    return value


def record_audit(
    db: Session,
    *,
    username: str,
    action: str,
    resource_type: str,
    resource_id: str | None = None,
    result: AuditResult = AuditResult.SUCCESS,
    meta: dict | None = None,
    commit: bool = False,
) -> AuditEvent:
    event = AuditEvent(
        username=username,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id) if resource_id is not None else None,
        result=result,
        meta=_redact(meta or {}),
    )
    db.add(event)
    if commit:
        db.commit()
    logger.info(
        "audit", extra={"user": username, "action": action, "resource": f"{resource_type}:{resource_id}"}
    )
    return event


def list_audit_events(
    db: Session,
    resource_type: str | None = None,
    resource_id: str | None = None,
    username: str | None = None,
    action: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[int, list[AuditEvent]]:
    from sqlalchemy import func

    stmt = select(AuditEvent)
    if resource_type:
        stmt = stmt.where(AuditEvent.resource_type == resource_type)
    if resource_id:
        stmt = stmt.where(AuditEvent.resource_id == str(resource_id))
    if username:
        stmt = stmt.where(AuditEvent.username == username)
    if action:
        stmt = stmt.where(AuditEvent.action == action)
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    items = list(
        db.execute(stmt.order_by(AuditEvent.created_at.desc()).limit(limit).offset(offset)).scalars()
    )
    return total, items
