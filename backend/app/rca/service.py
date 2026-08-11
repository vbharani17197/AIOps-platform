"""AI incident intelligence (Phase 9): summary, RCA, remediation recommendations.

Common flow for all three:
  build budgeted context → construct boundary-safe prompt → structured
  generation with repair/retry → citation verification (fake-citation
  guardrail) → server-side safety overrides → persist with provenance →
  audit.

Citation verification: any [REF] token in the model's evidence that does not
appear in the supplied context is stripped and recorded in
`unverified_citations` — a fabricated citation can never be presented to a
user as evidence.

Failure contract: LLMUnavailable and StructuredOutputError propagate to the
API layer, which converts them into controlled 503/502 responses. The core
pipeline never depends on these calls.
"""
import logging
import re
from typing import TypeVar

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import record_audit
from app.guardrails.output_scrubber import scrub_output
from app.llm.context import IncidentContextBuilder
from app.llm.prompts import SYSTEM_PROMPT, build_task_prompt
from app.llm.provider import LLMMessage, LLMProvider, get_llm_provider
from app.llm.structured import generate_structured
from app.models.ai import (
    AIAnalysis,
    AnalysisKind,
    RCAHypothesis,
    RecommendationStatus,
    RemediationRecommendation,
)
from app.models.incident import Incident
from app.rca.schemas import IncidentSummaryOut, RCAOut, RemediationOut

logger = logging.getLogger(__name__)

_REF_RE = re.compile(r"\[([A-Z]+-[A-Z0-9-]+)\]")
# The literal placeholder used in instructions ("cite [DOC-REF] identifiers")
# is not a real citation and must not be treated as one.
_PLACEHOLDER_REFS = {"DOC-REF"}

T = TypeVar("T", bound=BaseModel)

SUMMARY_INSTRUCTION = """Produce a structured incident summary strictly from the supplied evidence.
Distinguish facts (observed telemetry) from interpretation. List genuine uncertainties.
Cite evidence with the [DOC-REF] identifiers present in the context where applicable."""

RCA_INSTRUCTION = """Produce ranked root-cause hypotheses strictly from the supplied evidence.
Rules:
- A hypothesis is a hypothesis, never a confirmed root cause.
- confidence must be between 0 and 1 and must reflect evidence strength; do not
  fabricate precision. Explain the basis for confidence in reasoning_summary.
- List supporting AND contradicting evidence separately, citing [DOC-REF]
  identifiers from the context where applicable.
- If the evidence cannot support a reliable hypothesis, set insufficient_evidence
  to true and enumerate missing_information instead of guessing."""

REMEDIATION_INSTRUCTION = """Recommend remediation actions strictly grounded in the supplied evidence,
retrieved runbooks, and historical incidents. Rules:
- Recommend, never claim to execute. Every action requires human approval.
- Prefer the least-risky action that plausibly restores service.
- Include concrete validation_steps and rollback_steps.
- Cite the [DOC-REF] runbook or incident that supports each recommendation."""


def _allowed_refs(blocks: list[str]) -> set[str]:
    return set(_REF_RE.findall("\n".join(blocks)))


def _verify_citations(items: list[str], allowed: set[str]) -> tuple[list[str], list[str]]:
    """Split evidence strings into (kept, stripped-unverified)."""
    kept, stripped = [], []
    for item in items:
        refs = [r for r in _REF_RE.findall(item) if r not in _PLACEHOLDER_REFS]
        if refs and not all(r in allowed for r in refs):
            stripped.append(item)
        else:
            kept.append(item)
    return kept, stripped


def _generate(
    db: Session,
    incident: Incident,
    kind: AnalysisKind,
    instruction: str,
    schema_name: str,
    schema: type[T],
    username: str,
    provider: LLMProvider | None = None,
) -> tuple[T, AIAnalysis, list[str], set[str]]:
    provider = provider or get_llm_provider()
    ctx = IncidentContextBuilder(db, incident).build()
    prompt = build_task_prompt(instruction, schema_name, ctx["blocks"])
    messages = [LLMMessage("system", SYSTEM_PROMPT), LLMMessage("user", prompt)]
    try:
        output = generate_structured(provider, messages, schema)
    except Exception:
        record_audit(
            db, username=username, action=f"ai.{kind.value.lower()}_generation",
            resource_type="incident", resource_id=str(incident.id),
            result="FAILURE",  # type: ignore[arg-type]
            meta={"provider": provider.name}, commit=True,
        )
        raise
    allowed = _allowed_refs(ctx["blocks"])
    analysis = AIAnalysis(
        incident_id=incident.id, kind=kind, provider=provider.name,
        content={}, context_stats=ctx["stats"], created_by=username,
    )
    return output, analysis, [], allowed


def generate_summary(
    db: Session, incident: Incident, username: str, provider: LLMProvider | None = None
) -> AIAnalysis:
    out, analysis, _, allowed = _generate(
        db, incident, AnalysisKind.SUMMARY, SUMMARY_INSTRUCTION,
        "incident_summary", IncidentSummaryOut, username, provider,
    )
    kept, stripped = _verify_citations(out.key_evidence, allowed)
    out.key_evidence = kept
    # Grounding: affected_services may only name services the incident actually has.
    out.affected_services = [s for s in out.affected_services if s in incident.affected_services]
    analysis.content = scrub_output(out.model_dump())
    analysis.unverified_citations = stripped
    db.add(analysis)
    record_audit(db, username=username, action="ai.summary_generation",
                 resource_type="incident", resource_id=str(incident.id),
                 meta={"provider": analysis.provider, "stripped_citations": len(stripped)})
    db.commit()
    return analysis


def generate_rca(
    db: Session, incident: Incident, username: str, provider: LLMProvider | None = None
) -> AIAnalysis:
    out, analysis, _, allowed = _generate(
        db, incident, AnalysisKind.RCA, RCA_INSTRUCTION, "rca", RCAOut, username, provider,
    )
    stripped_all: list[str] = []
    db.add(analysis)
    db.flush()
    for h in out.hypotheses:
        kept_sup, stripped = _verify_citations(h.supporting_evidence, allowed)
        stripped_all += stripped
        kept_con, stripped = _verify_citations(h.contradicting_evidence, allowed)
        stripped_all += stripped
        db.add(RCAHypothesis(
            analysis_id=analysis.id, rank=h.rank, root_cause=h.root_cause,
            confidence=h.confidence, supporting_evidence=kept_sup,
            contradicting_evidence=kept_con,
            affected_services=[s for s in h.affected_services if s in incident.affected_services],
            reasoning_summary=h.reasoning_summary,
            recommended_validation_steps=h.recommended_validation_steps,
        ))
        h.supporting_evidence, h.contradicting_evidence = kept_sup, kept_con
    analysis.content = scrub_output(out.model_dump())
    analysis.unverified_citations = stripped_all
    record_audit(db, username=username, action="ai.rca_generation",
                 resource_type="incident", resource_id=str(incident.id),
                 meta={"provider": analysis.provider, "hypotheses": len(out.hypotheses),
                       "insufficient_evidence": out.insufficient_evidence,
                       "stripped_citations": len(stripped_all)})
    db.commit()
    return analysis


def generate_recommendations(
    db: Session, incident: Incident, username: str, provider: LLMProvider | None = None
) -> AIAnalysis:
    out, analysis, _, allowed = _generate(
        db, incident, AnalysisKind.RECOMMENDATION, REMEDIATION_INSTRUCTION,
        "remediation", RemediationOut, username, provider,
    )
    stripped_all: list[str] = []
    db.add(analysis)
    db.flush()
    for rec in out.recommendations:
        kept, stripped = _verify_citations(rec.supporting_evidence, allowed)
        stripped_all += stripped
        rec.supporting_evidence = kept
        # SERVER-SIDE OVERRIDE: approval is mandatory no matter what the model said.
        rec.requires_approval = True
        db.add(RemediationRecommendation(
            incident_id=incident.id, analysis_id=analysis.id,
            title=rec.title, description=rec.description, reason=rec.reason,
            supporting_evidence=kept, risk_level=rec.risk_level,
            requires_approval=True, validation_steps=rec.validation_steps,
            rollback_steps=rec.rollback_steps, status=RecommendationStatus.PROPOSED,
        ))
    analysis.content = scrub_output(out.model_dump())
    analysis.unverified_citations = stripped_all
    record_audit(db, username=username, action="ai.recommendation_generation",
                 resource_type="incident", resource_id=str(incident.id),
                 meta={"provider": analysis.provider, "recommendations": len(out.recommendations),
                       "stripped_citations": len(stripped_all)})
    db.commit()
    return analysis


def latest_analyses(db: Session, incident_id) -> dict[str, AIAnalysis | None]:
    result: dict[str, AIAnalysis | None] = {}
    for kind in AnalysisKind:
        result[kind.value.lower()] = db.execute(
            select(AIAnalysis)
            .where(AIAnalysis.incident_id == incident_id, AIAnalysis.kind == kind)
            .order_by(AIAnalysis.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()
    return result
