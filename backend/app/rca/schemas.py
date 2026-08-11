"""AI output schemas (spec Modules 15–17). Pydantic-validated, bounded fields."""
from pydantic import BaseModel, Field, field_validator

from app.models.ai import RiskLevel


class IncidentSummaryOut(BaseModel):
    executive_summary: str = Field(min_length=1, max_length=2000)
    technical_summary: str = Field(min_length=1, max_length=4000)
    affected_services: list[str] = Field(default_factory=list, max_length=30)
    customer_impact: str = Field(default="", max_length=2000)
    timeline_summary: str = Field(default="", max_length=2000)
    key_evidence: list[str] = Field(default_factory=list, max_length=20)
    uncertainties: list[str] = Field(default_factory=list, max_length=20)


class RCAHypothesisOut(BaseModel):
    rank: int = Field(ge=1, le=10)
    root_cause: str = Field(min_length=1, max_length=2000)
    confidence: float = Field(ge=0.0, le=1.0)
    supporting_evidence: list[str] = Field(default_factory=list, max_length=15)
    contradicting_evidence: list[str] = Field(default_factory=list, max_length=15)
    affected_services: list[str] = Field(default_factory=list, max_length=30)
    reasoning_summary: str = Field(default="", max_length=3000)
    recommended_validation_steps: list[str] = Field(default_factory=list, max_length=15)


class RCAOut(BaseModel):
    hypotheses: list[RCAHypothesisOut] = Field(default_factory=list, max_length=5)
    insufficient_evidence: bool = False
    missing_information: list[str] = Field(default_factory=list, max_length=15)

    @field_validator("hypotheses")
    @classmethod
    def ranks_sequential(cls, v):
        ranks = [h.rank for h in v]
        if ranks != sorted(ranks):
            raise ValueError("hypotheses must be ordered by rank")
        return v


class RemediationRecommendationOut(BaseModel):
    title: str = Field(min_length=1, max_length=256)
    description: str = Field(min_length=1, max_length=3000)
    reason: str = Field(default="", max_length=2000)
    supporting_evidence: list[str] = Field(default_factory=list, max_length=15)
    risk_level: RiskLevel = RiskLevel.LOW
    requires_approval: bool = True
    validation_steps: list[str] = Field(default_factory=list, max_length=15)
    rollback_steps: list[str] = Field(default_factory=list, max_length=15)


class RemediationOut(BaseModel):
    recommendations: list[RemediationRecommendationOut] = Field(default_factory=list, max_length=5)
