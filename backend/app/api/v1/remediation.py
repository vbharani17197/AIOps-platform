"""Remediation APIs (Phase 11).

GET  /api/v1/remediation/actions                 — allowlist registry (any role)
POST /api/v1/remediation/{rec_id}/approve        — approve with action+params
POST /api/v1/remediation/{rec_id}/reject         — reject with reason
POST /api/v1/remediation/{rec_id}/execute        — execute approved action
GET  /api/v1/remediation/{rec_id}/executions     — execution history (any role)
POST /api/v1/remediation/executions/{id}/rollback — rollback where supported
"""
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.auth import get_current_user, require_role
from app.core.db import get_db
from app.models.ai import RecommendationStatus, RemediationRecommendation, RiskLevel
from app.models.core import RoleName, User
from app.models.remediation import ExecutionStatus, RemediationExecution
from app.remediation.actions import ACTION_REGISTRY
from app.remediation.service import (
    RemediationError,
    approve_recommendation,
    execute_recommendation,
    reject_recommendation,
    rollback_execution,
)

router = APIRouter(prefix="/remediation", tags=["remediation"])


class ActionInfo(BaseModel):
    action_id: str
    description: str
    risk_level: RiskLevel
    required_role: str
    parameters: dict
    timeout_seconds: int
    supports_rollback: bool
    rollback_note: str


class ApproveRequest(BaseModel):
    action_id: str = Field(min_length=1, max_length=64)
    parameters: dict = Field(default_factory=dict)


class RejectRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


class ExecuteRequest(BaseModel):
    environment: str = Field(default="production", max_length=32)


class ExecutionOut(BaseModel):
    id: UUID
    recommendation_id: UUID
    action_id: str
    parameters: dict
    environment: str
    status: ExecutionStatus
    result: dict
    verification: dict
    change_report: dict
    error: str
    duration_ms: int
    executed_by: str
    created_at: datetime
    finished_at: datetime | None

    model_config = {"from_attributes": True}


class RecommendationOut(BaseModel):
    id: UUID
    title: str
    status: RecommendationStatus
    status_reason: str
    decided_by: str | None
    approved_action: dict | None
    risk_level: RiskLevel

    model_config = {"from_attributes": True}


@router.get("/actions", response_model=list[ActionInfo], dependencies=[Depends(get_current_user)])
def list_actions() -> list[ActionInfo]:
    out = []
    for spec in ACTION_REGISTRY.values():
        schema = spec.params_model.model_json_schema()
        out.append(ActionInfo(
            action_id=spec.action_id, description=spec.description,
            risk_level=spec.risk_level,
            required_role="OPERATOR" if spec.risk_level == RiskLevel.LOW else "ADMIN",
            parameters=schema.get("properties", {}),
            timeout_seconds=spec.timeout_seconds,
            supports_rollback=spec.rollback is not None,
            rollback_note=spec.rollback_note,
        ))
    return sorted(out, key=lambda a: a.action_id)


def _rec(db: Session, rec_id: UUID) -> RemediationRecommendation:
    rec = db.get(RemediationRecommendation, rec_id)
    if not rec:
        raise HTTPException(status_code=404, detail="recommendation not found")
    return rec


def _handle(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except RemediationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.post("/{rec_id}/approve", response_model=RecommendationOut)
def approve(
    rec_id: UUID, req: ApproveRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(RoleName.OPERATOR)),
) -> RecommendationOut:
    rec = _handle(approve_recommendation, db, _rec(db, rec_id), user, req.action_id, req.parameters)
    return RecommendationOut.model_validate(rec)


@router.post("/{rec_id}/reject", response_model=RecommendationOut)
def reject(
    rec_id: UUID, req: RejectRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(RoleName.OPERATOR)),
) -> RecommendationOut:
    rec = _handle(reject_recommendation, db, _rec(db, rec_id), user, req.reason)
    return RecommendationOut.model_validate(rec)


@router.post("/{rec_id}/execute", response_model=ExecutionOut)
def execute(
    rec_id: UUID, req: ExecuteRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(RoleName.OPERATOR)),
) -> ExecutionOut:
    execution = _handle(execute_recommendation, db, _rec(db, rec_id), user, req.environment)
    return ExecutionOut.model_validate(execution)


@router.get("/{rec_id}/executions", response_model=list[ExecutionOut],
            dependencies=[Depends(get_current_user)])
def executions(rec_id: UUID, db: Session = Depends(get_db)) -> list[ExecutionOut]:
    rows = db.execute(
        select(RemediationExecution)
        .where(RemediationExecution.recommendation_id == rec_id)
        .order_by(RemediationExecution.created_at.desc())
    ).scalars().all()
    return [ExecutionOut.model_validate(r) for r in rows]


@router.post("/executions/{execution_id}/rollback", response_model=ExecutionOut)
def rollback(
    execution_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(RoleName.OPERATOR)),
) -> ExecutionOut:
    execution = db.get(RemediationExecution, execution_id)
    if not execution:
        raise HTTPException(status_code=404, detail="execution not found")
    execution = _handle(rollback_execution, db, execution, user)
    return ExecutionOut.model_validate(execution)
