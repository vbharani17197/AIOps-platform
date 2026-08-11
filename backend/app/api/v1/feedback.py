"""Feedback API (Phase 12).

POST /api/v1/feedback         — submit feedback (any authenticated user)
GET  /api/v1/feedback         — list/filter feedback
"""
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.v1.auth import get_current_user
from app.audit.service import record_audit
from app.core.db import get_db
from app.models.core import User
from app.models.feedback import Feedback, FeedbackRating, FeedbackTarget

router = APIRouter(tags=["feedback"])


class FeedbackIn(BaseModel):
    incident_id: UUID | None = None
    target_type: FeedbackTarget
    target_id: str = Field(min_length=1, max_length=128)
    rating: FeedbackRating
    comment: str = Field(default="", max_length=2000)


class FeedbackOut(BaseModel):
    id: UUID
    incident_id: UUID | None
    target_type: FeedbackTarget
    target_id: str
    rating: FeedbackRating
    comment: str
    created_by: str
    created_at: datetime

    model_config = {"from_attributes": True}


class PagedFeedback(BaseModel):
    total: int
    items: list[FeedbackOut]


@router.post("/feedback", response_model=FeedbackOut, status_code=201)
def submit_feedback(
    fb: FeedbackIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> FeedbackOut:
    row = Feedback(
        incident_id=fb.incident_id, target_type=fb.target_type, target_id=fb.target_id,
        rating=fb.rating, comment=fb.comment, created_by=user.username,
    )
    db.add(row)
    record_audit(db, username=user.username, action="feedback.submitted",
                 resource_type=fb.target_type.value.lower(), resource_id=fb.target_id,
                 meta={"rating": fb.rating.value})
    db.commit()
    return FeedbackOut.model_validate(row)


@router.get("/feedback", response_model=PagedFeedback, dependencies=[Depends(get_current_user)])
def list_feedback(
    db: Session = Depends(get_db),
    incident_id: UUID | None = None,
    target_type: FeedbackTarget | None = None,
    rating: FeedbackRating | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> PagedFeedback:
    stmt = select(Feedback)
    if incident_id:
        stmt = stmt.where(Feedback.incident_id == incident_id)
    if target_type:
        stmt = stmt.where(Feedback.target_type == target_type)
    if rating:
        stmt = stmt.where(Feedback.rating == rating)
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    items = db.execute(
        stmt.order_by(Feedback.created_at.desc()).limit(limit).offset(offset)
    ).scalars().all()
    return PagedFeedback(total=total, items=[FeedbackOut.model_validate(i) for i in items])
