"""AI analysis persistence models (Phase 9).

Every AI generation is stored with full provenance: provider, model, the
validated content, the context statistics it was grounded on, and any
citations that failed verification (stripped before storage, recorded here
for transparency). RemediationRecommendation rows carry the status used by
the Phase 11 approval workflow.
"""
import enum
import uuid

from sqlalchemy import Boolean, Enum, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.models.base import TimestampMixin, UUIDPrimaryKeyMixin


class AnalysisKind(str, enum.Enum):
    SUMMARY = "SUMMARY"
    RCA = "RCA"
    RECOMMENDATION = "RECOMMENDATION"


class RiskLevel(str, enum.Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class RecommendationStatus(str, enum.Enum):
    PROPOSED = "PROPOSED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXECUTED = "EXECUTED"
    FAILED = "FAILED"


class AIAnalysis(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "ai_analyses"
    __table_args__ = (Index("ix_ai_analyses_incident_kind", "incident_id", "kind"),)

    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[AnalysisKind] = mapped_column(Enum(AnalysisKind, name="analysis_kind"), nullable=False)
    provider: Mapped[str] = mapped_column(String(128), nullable=False)
    content: Mapped[dict] = mapped_column(JSONB, nullable=False)
    context_stats: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    unverified_citations: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)

    hypotheses: Mapped[list["RCAHypothesis"]] = relationship(
        "RCAHypothesis", back_populates="analysis", cascade="all, delete-orphan",
        order_by="RCAHypothesis.rank",
    )
    recommendations: Mapped[list["RemediationRecommendation"]] = relationship(
        "RemediationRecommendation", back_populates="analysis", cascade="all, delete-orphan"
    )


class RCAHypothesis(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "rca_hypotheses"

    analysis_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_analyses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    root_cause: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    supporting_evidence: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    contradicting_evidence: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    affected_services: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    reasoning_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    recommended_validation_steps: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)

    analysis: Mapped[AIAnalysis] = relationship("AIAnalysis", back_populates="hypotheses")


class RemediationRecommendation(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "remediation_recommendations"
    __table_args__ = (Index("ix_recommendations_incident_status", "incident_id", "status"),)

    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False
    )
    analysis_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_analyses.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    supporting_evidence: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    risk_level: Mapped[RiskLevel] = mapped_column(Enum(RiskLevel, name="risk_level"), nullable=False)
    # Server-enforced: every AI recommendation requires human approval,
    # regardless of what the model claimed.
    requires_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    validation_steps: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    rollback_steps: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[RecommendationStatus] = mapped_column(
        Enum(RecommendationStatus, name="recommendation_status"),
        nullable=False, default=RecommendationStatus.PROPOSED,
    )
    status_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    decided_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Set at approval: the validated allowlisted action + parameters to execute.
    approved_action: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    analysis: Mapped[AIAnalysis] = relationship("AIAnalysis", back_populates="recommendations")
