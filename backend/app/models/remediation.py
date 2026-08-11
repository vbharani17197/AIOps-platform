"""Remediation execution model (Phase 11)."""
import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Index, Integer, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.models.base import TimestampMixin, UUIDPrimaryKeyMixin


class ExecutionStatus(str, enum.Enum):
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    ROLLED_BACK = "ROLLED_BACK"


class RemediationExecution(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "remediation_executions"
    __table_args__ = (Index("ix_executions_recommendation", "recommendation_id"),)

    recommendation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("remediation_recommendations.id", ondelete="CASCADE"),
        nullable=False,
    )
    action_id: Mapped[str] = mapped_column(String(64), nullable=False)
    parameters: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    environment: Mapped[str] = mapped_column(String(32), nullable=False, default="production")
    status: Mapped[ExecutionStatus] = mapped_column(
        Enum(ExecutionStatus, name="execution_status"), nullable=False,
        default=ExecutionStatus.RUNNING,
    )
    result: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    verification: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    change_report: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    error: Mapped[str] = mapped_column(String(1024), nullable=False, default="")
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    executed_by: Mapped[str] = mapped_column(String(64), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    recommendation = relationship("RemediationRecommendation")
