"""Evaluation APIs (Phase 13).

POST /api/v1/evaluation/run       — run the golden dataset (ADMIN)
GET  /api/v1/evaluation/results   — latest run results (any role)
"""
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.v1.auth import get_current_user, require_role
from app.audit.service import record_audit
from app.core.db import get_db
from app.evaluation.runner import run_evaluation
from app.models.core import RoleName, User
from app.models.evaluation import EvaluationRun

router = APIRouter(prefix="/evaluation", tags=["evaluation"])


class RunSummary(BaseModel):
    run_id: UUID
    status: str
    summary: dict
    created_at: datetime
    finished_at: datetime | None
    results: list[dict]


@router.post("/run")
def run(db: Session = Depends(get_db), user: User = Depends(require_role(RoleName.ADMIN))) -> dict:
    result = run_evaluation(db, requested_by=user.username)
    record_audit(db, username=user.username, action="evaluation.run",
                 resource_type="evaluation", resource_id=result["run_id"],
                 meta=result["summary"], commit=True)
    return result


@router.get("/results", response_model=RunSummary, dependencies=[Depends(get_current_user)])
def latest_results(db: Session = Depends(get_db)) -> RunSummary:
    run = db.execute(
        select(EvaluationRun).order_by(EvaluationRun.created_at.desc()).limit(1)
        .options(selectinload(EvaluationRun.results))
    ).scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="no evaluation runs yet")
    return RunSummary(
        run_id=run.id, status=run.status, summary=run.summary,
        created_at=run.created_at, finished_at=run.finished_at,
        results=[r.detail for r in run.results],
    )


if __name__ == "__main__":
    import json

    from app.core.db import SessionLocal
    from app.core.logging import configure_logging

    configure_logging("WARNING")
    with SessionLocal() as session:
        outcome = run_evaluation(session, requested_by="cli")
    print(json.dumps(outcome["summary"], indent=2))
    for r in outcome["results"]:
        status = "PASS" if r["passed"] else "FAIL"
        print(f"  [{status}] {r['scenario']}: {r.get('description', '')}")
