"""Remediation workflow orchestration (Phase 11).

Workflow (spec Module 18):
  AI recommends → backend validates → human reviews → explicit approval
  (risk-tiered: OPERATOR may approve LOW risk; MEDIUM/HIGH require ADMIN)
  → allowlist re-check → parameter validation → sandbox execution →
  result capture → post-action verification → audit event.

Every decision and execution is audited. Nothing executes without a stored,
validated approval; nothing executes twice.
"""
import logging
import time
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.audit.service import record_audit
from app.models.ai import RecommendationStatus, RemediationRecommendation, RiskLevel
from app.models.core import RoleName, User
from app.models.remediation import ExecutionStatus, RemediationExecution
from app.remediation.actions import ACTION_REGISTRY, validate_action_request

logger = logging.getLogger(__name__)

_ROLE_RANK = {RoleName.VIEWER: 0, RoleName.OPERATOR: 1, RoleName.ADMIN: 2}


class RemediationError(Exception):
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


def _required_role(risk: RiskLevel) -> RoleName:
    return RoleName.OPERATOR if risk == RiskLevel.LOW else RoleName.ADMIN


def approve_recommendation(
    db: Session,
    rec: RemediationRecommendation,
    user: User,
    action_id: str,
    parameters: dict,
) -> RemediationRecommendation:
    if rec.status != RecommendationStatus.PROPOSED:
        raise RemediationError(409, f"recommendation is {rec.status.value}, not PROPOSED")
    try:
        spec, params = validate_action_request(action_id, parameters)
    except ValueError as exc:
        record_audit(db, username=user.username, action="remediation.approval_rejected_invalid",
                     resource_type="recommendation", resource_id=str(rec.id),
                     result="FAILURE",  # type: ignore[arg-type]
                     meta={"action_id": action_id, "error": str(exc)}, commit=True)
        raise RemediationError(422, str(exc))

    # Risk-tiered authorization: the ACTION's registry risk governs (never the
    # AI-claimed risk on the recommendation).
    needed = _required_role(spec.risk_level)
    if _ROLE_RANK[user.role] < _ROLE_RANK[needed]:
        record_audit(db, username=user.username, action="remediation.approval_denied",
                     resource_type="recommendation", resource_id=str(rec.id),
                     result="DENIED",  # type: ignore[arg-type]
                     meta={"action_id": action_id, "action_risk": spec.risk_level.value,
                           "required_role": needed.value}, commit=True)
        raise RemediationError(
            403, f"{spec.risk_level.value}-risk action '{action_id}' requires {needed.value}"
        )

    rec.status = RecommendationStatus.APPROVED
    rec.decided_by = user.username
    rec.status_reason = f"approved action {action_id}"
    rec.approved_action = {"action_id": action_id, "parameters": params.model_dump()}
    record_audit(db, username=user.username, action="remediation.approved",
                 resource_type="recommendation", resource_id=str(rec.id),
                 meta={"action_id": action_id, "parameters": params.model_dump(),
                       "action_risk": spec.risk_level.value})
    db.commit()
    return rec


def reject_recommendation(
    db: Session, rec: RemediationRecommendation, user: User, reason: str
) -> RemediationRecommendation:
    if rec.status not in (RecommendationStatus.PROPOSED, RecommendationStatus.APPROVED):
        raise RemediationError(409, f"recommendation is {rec.status.value}")
    rec.status = RecommendationStatus.REJECTED
    rec.decided_by = user.username
    rec.status_reason = reason[:1000]
    rec.approved_action = None
    record_audit(db, username=user.username, action="remediation.rejected",
                 resource_type="recommendation", resource_id=str(rec.id),
                 meta={"reason": reason[:500]})
    db.commit()
    return rec


def execute_recommendation(
    db: Session, rec: RemediationRecommendation, user: User, environment: str = "production"
) -> RemediationExecution:
    if rec.status != RecommendationStatus.APPROVED:
        raise RemediationError(409, f"recommendation is {rec.status.value}, not APPROVED")
    approved = rec.approved_action or {}
    action_id = approved.get("action_id", "")
    # Allowlist + parameters re-validated at execution time — approval-time
    # state cannot bypass the registry.
    try:
        spec, params = validate_action_request(action_id, approved.get("parameters", {}))
    except ValueError as exc:
        raise RemediationError(422, f"stored approval failed re-validation: {exc}")

    needed = _required_role(spec.risk_level)
    if _ROLE_RANK[user.role] < _ROLE_RANK[needed]:
        record_audit(db, username=user.username, action="remediation.execution_denied",
                     resource_type="recommendation", resource_id=str(rec.id),
                     result="DENIED",  # type: ignore[arg-type]
                     meta={"action_id": action_id}, commit=True)
        raise RemediationError(403, f"executing '{action_id}' requires {needed.value}")

    execution = RemediationExecution(
        recommendation_id=rec.id, action_id=action_id,
        parameters=params.model_dump(), environment=environment,
        status=ExecutionStatus.RUNNING, executed_by=user.username,
    )
    db.add(execution)
    db.flush()

    start = time.monotonic()
    try:
        result = spec.execute(db, params, environment)
        duration_ms = int((time.monotonic() - start) * 1000)
        if duration_ms > spec.timeout_seconds * 1000:
            raise TimeoutError(f"action exceeded {spec.timeout_seconds}s timeout")
        verification = spec.verify(db, params, environment, result)
        execution.result = result
        execution.verification = verification
        execution.duration_ms = duration_ms
        execution.status = (
            ExecutionStatus.SUCCEEDED if verification.get("passed") else ExecutionStatus.FAILED
        )
        if not verification.get("passed"):
            execution.error = "post-action verification failed"
        rec.status = (
            RecommendationStatus.EXECUTED if verification.get("passed")
            else RecommendationStatus.FAILED
        )
        from app.remediation.change_report import build_change_report
        execution.change_report = build_change_report(execution, rec)
    except Exception as exc:
        execution.status = ExecutionStatus.FAILED
        execution.error = f"{type(exc).__name__}: {exc}"[:1000]
        execution.duration_ms = int((time.monotonic() - start) * 1000)
        rec.status = RecommendationStatus.FAILED
        logger.error("remediation execution failed: %s", exc)
    finally:
        execution.finished_at = datetime.now(timezone.utc)
        record_audit(db, username=user.username, action="remediation.executed",
                     resource_type="recommendation", resource_id=str(rec.id),
                     result="SUCCESS" if execution.status == ExecutionStatus.SUCCEEDED else "FAILURE",  # type: ignore[arg-type]
                     meta={"action_id": action_id, "execution_id": str(execution.id),
                           "status": execution.status.value,
                           "verification": execution.verification,
                           "duration_ms": execution.duration_ms})
        db.commit()

    # Post-commit, fail-soft: notify + analytics.
    try:
        from app.notifications.service import notify_remediation_executed
        from app.analytics.service import track_remediation

        notify_remediation_executed(execution, str(rec.incident_id),
                                    change_report=execution.change_report)
        track_remediation(execution, str(rec.incident_id))
    except Exception as exc:  # defensive
        logger.error("post-remediation hooks failed: %s", exc)

    return execution


def rollback_execution(
    db: Session, execution: RemediationExecution, user: User, environment: str | None = None
) -> RemediationExecution:
    spec = ACTION_REGISTRY.get(execution.action_id)
    if spec is None:
        raise RemediationError(422, "execution references an unknown action")
    if spec.rollback is None:
        raise RemediationError(409, f"action '{execution.action_id}' has no rollback: {spec.rollback_note}")
    if execution.status not in (ExecutionStatus.SUCCEEDED, ExecutionStatus.FAILED):
        raise RemediationError(409, f"execution is {execution.status.value}")
    needed = _required_role(spec.risk_level)
    if _ROLE_RANK[user.role] < _ROLE_RANK[needed]:
        raise RemediationError(403, f"rollback of '{execution.action_id}' requires {needed.value}")

    params = spec.params_model.model_validate(execution.parameters)
    env = environment or execution.environment
    result = spec.rollback(db, params, env, execution.result)
    execution.status = ExecutionStatus.ROLLED_BACK
    execution.result = {**execution.result, "rollback": result}
    record_audit(db, username=user.username, action="remediation.rolled_back",
                 resource_type="recommendation", resource_id=str(execution.recommendation_id),
                 meta={"execution_id": str(execution.id), "rollback_result": result})
    db.commit()
    return execution
