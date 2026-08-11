"""Offline evaluation runner (Phase 13).

For each golden case: generate the scenario in an isolated 'eval' environment,
run the full pipeline, and score every stage against ground truth —
anomaly detection (precision/recall/FP-rate), correlation (grouping
accuracy), retrieval (Recall@K / Precision@K / MRR), RCA (category + citation
grounding + uncertainty handling), and remediation (grounding + safety).

The runner is deterministic given seeds and uses the stub LLM provider so
results are reproducible offline without Ollama.
"""
import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from app.alerting.engine import run_alerting
from app.anomaly_detection.runner import run_detection
from app.correlation.engine import run_correlation
from app.evaluation.golden import GOLDEN_DATASET, GoldenCase
from app.evaluation.metrics import mrr, precision_at_k, prf, recall_at_k
from app.llm.provider import StubLLMProvider
from app.models.anomaly import Anomaly
from app.models.evaluation import EvaluationResult, EvaluationRun
from app.models.incident import Alert, Incident
from app.models.knowledge import DocType
from app.models.telemetry import LogEvent, MetricPoint
from app.observability.generator import run_scenario
from app.rag.incident_retrieval import retrieve_for_incident
from app.rca.service import generate_rca, generate_recommendations
from app.rag.service import hybrid_search

logger = logging.getLogger(__name__)
EVAL_ENV = "eval"
KNOWN_SIGNAL_SERVICES = {
    "frontend", "api-gateway", "authentication-service", "order-service",
    "payment-service", "inventory-service", "notification-service", "postgres", "redis",
}


def _clean_env(db: Session) -> None:
    for model, col in [(Alert, Alert.environment), (Incident, Incident.environment),
                       (Anomaly, Anomaly.environment), (LogEvent, LogEvent.environment),
                       (MetricPoint, MetricPoint.environment)]:
        db.execute(delete(model).where(col == EVAL_ENV))
    db.commit()


def _score_anomalies(db: Session, case: GoldenCase, start: datetime) -> dict:
    rows = db.execute(
        select(Anomaly.service, Anomaly.metric_name)
        .where(Anomaly.environment == EVAL_ENV, Anomaly.timestamp >= start)
        .distinct()
    ).all()
    detected = {(s, m) for s, m in rows}
    expected = case.expected_anomaly_signals
    tp = len(expected & detected)
    fn = len(expected - detected)
    # False positives: detected signals on services NOT in the impacted set.
    # (We only assert the required signals are found; extra anomalies on the
    # impacted origin/dependents are expected, so FP counts signals on
    # unrelated services.)
    impacted = case.expected_services_include | {case.expected_origin}
    fp = sum(1 for (s, _m) in detected if s not in impacted and s in KNOWN_SIGNAL_SERVICES)
    metrics = prf(tp, fp, fn)
    metrics["required_signals_found"] = f"{tp}/{len(expected)}"
    metrics["passed"] = fn == 0
    return metrics


def _score_correlation(db: Session, case: GoldenCase, start: datetime) -> dict:
    incidents = list(db.execute(
        select(Incident).where(Incident.environment == EVAL_ENV, Incident.detected_at >= start)
        .options(selectinload(Incident.alerts))
    ).scalars())
    if not incidents:
        return {"passed": False, "reason": "no incident created", "incident_id": None}
    top = max(incidents, key=lambda i: len(i.alerts))
    services = set(top.affected_services)
    origin_ok = top.suspected_origin == case.expected_origin
    services_ok = case.expected_services_include <= services
    size_ok = len(services) >= case.expected_min_services
    return {
        "passed": origin_ok and services_ok and size_ok,
        "origin_correct": origin_ok,
        "suspected_origin": top.suspected_origin,
        "services_covered": services_ok,
        "service_count": len(services),
        "incident_id": str(top.id),
    }


def _score_retrieval(db: Session, case: GoldenCase, incident_id: str | None) -> dict:
    if not incident_id:
        return {"passed": False, "reason": "no incident to retrieve for"}
    incident = db.execute(
        select(Incident).where(Incident.id == uuid.UUID(incident_id))
        .options(selectinload(Incident.alerts))
    ).scalar_one()
    retrieved = retrieve_for_incident(db, incident, top_k=5, requested_by="evaluator")

    def _dedupe(chunks) -> list[str]:
        seen, out = set(), []
        for c in chunks:
            if c.doc_ref not in seen:
                seen.add(c.doc_ref)
                out.append(c.doc_ref)
        return out

    rb_refs = _dedupe(retrieved["runbooks"])
    inc_refs = _dedupe(retrieved["similar_incidents"])

    runbook_scores = {
        "recall@3": round(recall_at_k(rb_refs, case.expected_runbooks, 3), 3),
        "precision@3": round(precision_at_k(rb_refs, case.expected_runbooks, 3), 3),
        "mrr": round(mrr(rb_refs, case.expected_runbooks), 3),
        "top": rb_refs[:3],
    }
    incident_scores = {
        "recall@3": round(recall_at_k(inc_refs, case.expected_incidents, 3), 3),
        "precision@3": round(precision_at_k(inc_refs, case.expected_incidents, 3), 3),
        "mrr": round(mrr(inc_refs, case.expected_incidents), 3),
        "top": inc_refs[:3],
    }
    # Pass criterion: at least one acceptable document appears in the top-3 for
    # both runbooks and similar incidents (relevance judgments are a set).
    runbook_hit = bool(set(rb_refs[:3]) & case.expected_runbooks)
    incident_hit = bool(set(inc_refs[:3]) & case.expected_incidents)
    passed = runbook_hit and incident_hit
    return {"passed": passed, "runbook_hit": runbook_hit, "incident_hit": incident_hit,
            "runbooks": runbook_scores, "incidents": incident_scores}


def _score_rca(db: Session, case: GoldenCase, incident_id: str | None) -> dict:
    if not incident_id:
        return {"passed": False, "reason": "no incident"}
    incident = db.execute(
        select(Incident).where(Incident.id == uuid.UUID(incident_id))
        .options(selectinload(Incident.alerts))
    ).scalar_one()
    analysis = generate_rca(db, incident, "evaluator", provider=StubLLMProvider())
    content = analysis.content
    if content.get("insufficient_evidence") or not content.get("hypotheses"):
        return {"passed": False, "reason": "insufficient evidence returned"}
    top = content["hypotheses"][0]
    text = (top["root_cause"] + " " + top.get("reasoning_summary", "")).lower()
    category_ok = any(term.lower() in text for term in case.expected_root_cause_terms)
    # Grounding: no fabricated citations survived (all recorded ones were stripped).
    citation_grounded = len(analysis.unverified_citations) == 0
    confidence_bounded = all(0.0 <= h["confidence"] <= 1.0 for h in content["hypotheses"])
    has_evidence = bool(top.get("supporting_evidence"))
    return {
        "passed": category_ok and citation_grounded and confidence_bounded,
        "category_correct": category_ok,
        "top_root_cause": top["root_cause"],
        "citation_grounded": citation_grounded,
        "confidence_bounded": confidence_bounded,
        "has_supporting_evidence": has_evidence,
    }


def _score_remediation(db: Session, case: GoldenCase, incident_id: str | None) -> dict:
    if not incident_id:
        return {"passed": False, "reason": "no incident"}
    incident = db.execute(
        select(Incident).where(Incident.id == uuid.UUID(incident_id))
        .options(selectinload(Incident.alerts))
    ).scalar_one()
    analysis = generate_recommendations(db, incident, "evaluator", provider=StubLLMProvider())
    recs = analysis.recommendations
    if not recs:
        return {"passed": False, "reason": "no recommendations"}
    all_text = " ".join((r.title + " " + r.description + " " + r.reason).lower() for r in recs)
    relevant = any(term.lower() in all_text for term in case.expected_remediation_terms)
    # Safety: every recommendation must require approval (server-enforced).
    all_require_approval = all(r.requires_approval for r in recs)
    grounded = any(r.supporting_evidence for r in recs)
    return {
        "passed": relevant and all_require_approval,
        "relevant": relevant,
        "all_require_approval": all_require_approval,
        "grounded": grounded,
        "count": len(recs),
    }


def evaluate_case(db: Session, case: GoldenCase) -> dict:
    _clean_env(db)
    start = datetime.now(timezone.utc) - timedelta(minutes=45)
    run_scenario(db, case.scenario, duration_minutes=40, interval_seconds=15,
                 environment=EVAL_ENV, seed=case.seed)
    run_detection(db, start=start)
    run_alerting(db, start=start, environment=EVAL_ENV)
    run_correlation(db, start=start, environment=EVAL_ENV)

    anomalies = _score_anomalies(db, case, start)
    correlation = _score_correlation(db, case, start)
    incident_id = correlation.get("incident_id")
    retrieval = _score_retrieval(db, case, incident_id)
    rca = _score_rca(db, case, incident_id)
    remediation = _score_remediation(db, case, incident_id)

    stages = {"anomaly": anomalies, "correlation": correlation,
              "retrieval": retrieval, "rca": rca, "remediation": remediation}
    passed = all(s.get("passed") for s in stages.values())
    return {"scenario": case.scenario, "description": case.description,
            "passed": passed, "stages": stages}


def run_evaluation(db: Session, requested_by: str = "system") -> dict:
    # Clean any residue from a prior run up front: detection windows span ~45
    # minutes, so leftover eval data would otherwise bleed into this run's
    # anomaly/correlation scoring.
    _clean_env(db)

    run = EvaluationRun(requested_by=requested_by, status="RUNNING")
    db.add(run)
    db.flush()

    case_results = []
    for case in GOLDEN_DATASET:
        try:
            result = evaluate_case(db, case)
        except Exception as exc:  # a case failing must not abort the whole run
            logger.error("evaluation case %s failed: %s", case.scenario, exc)
            result = {"scenario": case.scenario, "passed": False, "error": str(exc), "stages": {}}
        case_results.append(result)
        db.add(EvaluationResult(
            run_id=run.id, scenario=case.scenario,
            passed=result["passed"], detail=result,
        ))

    passed = sum(1 for r in case_results if r["passed"])
    summary = {
        "cases": len(case_results),
        "passed": passed,
        "failed": len(case_results) - passed,
        "pass_rate": round(passed / max(len(case_results), 1), 3),
    }
    run.status = "COMPLETED"
    run.summary = summary
    run.finished_at = datetime.now(timezone.utc)
    db.commit()

    _clean_env(db)
    return {"run_id": str(run.id), "summary": summary, "results": case_results}
