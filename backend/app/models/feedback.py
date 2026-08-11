"""Feedback model (Phase 12, spec Feedback System)."""
import enum
import uuid

from sqlalchemy import Enum, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.base import TimestampMixin, UUIDPrimaryKeyMixin


class FeedbackTarget(str, enum.Enum):
    SUMMARY = "SUMMARY"
    RCA = "RCA"
    RECOMMENDATION = "RECOMMENDATION"
    RETRIEVED_DOCUMENT = "RETRIEVED_DOCUMENT"


class FeedbackRating(str, enum.Enum):
    HELPFUL = "HELPFUL"
    NOT_HELPFUL = "NOT_HELPFUL"
    INCORRECT = "INCORRECT"
    IRRELEVANT = "IRRELEVANT"


class Feedback(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "feedback"
    __table_args__ = (Index("ix_feedback_target", "target_type", "target_id"),)

    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("incidents.id", ondelete="CASCADE"), nullable=True, index=True
    )
    target_type: Mapped[FeedbackTarget] = mapped_column(
        Enum(FeedbackTarget, name="feedback_target"), nullable=False
    )
    target_id: Mapped[str] = mapped_column(String(128), nullable=False)
    rating: Mapped[FeedbackRating] = mapped_column(
        Enum(FeedbackRating, name="feedback_rating"), nullable=False
    )
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
