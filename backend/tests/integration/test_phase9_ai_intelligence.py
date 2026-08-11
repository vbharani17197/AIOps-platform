"""Phase 9 tests: AI summary, RCA, recommendations — grounding and guardrails."""
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, select

from app.alerting.engine import run_alerting
from app.anomaly_detection.runner import run_detection
from app.core.db import SessionLocal
from app.correlation.engine import run_correlation
from app.llm.provider import LLMMessage, LLMUnavailable
from app.models.ai import AIAnalysis, RCAHypothesis, RemediationRecommendation
from app.models.anomaly import Anomaly
from app.models.audit import AuditEvent
from app.models.incident import Alert, Incident
from app.models.telemetry import LogEvent, MetricPoint
from app.observability.generator import run_scenario
from app.rca.service import generate_rca, generate_recommendations, generate_summary
from tests.conftest import login


@pytest.fixture(scope="module")
def incident(seeded):
    """Fresh scenario-B incident in 'test' env, shared by this module."""
    start = datetime.now(timezone.utc) - timedelta(minutes=45)
    with SessionLocal() as db:
        for model, col in [(Alert, Alert.environment), (Incident, Incident.environment),
                           (Anomaly, Anomaly.environment), (LogEvent, LogEvent.environment),
                           (MetricPoint, MetricPoint.environment)]:
            db.execute(delete(model).where(col == "test"))
        db.commit()
        run_scenario(db, "B", duration_minutes=40, interval_seconds=15,
                     environment="test", seed=101)
        run_detection(db, start=start)
        run_alerting(db, start=start, environment="test")
        result = run_correlation(db, start=start, environment="test")
    return max(result["incidents"], key=lambda i: i["alerts"])["id"]


def _load(db, incident_id):
    from sqlalchemy.orm import selectinload
    return db.execute(
        select(Incident).where(Incident.id == uuid.UUID(incident_id))
        .options(selectinload(Incident.alerts))
    ).scalar_one()


class TestSummary:
    def test_summary_grounded_and_persisted(self, incident):
        with SessionLocal() as db:
            inc = _load(db, incident)
            analysis = generate_summary(db, inc, "operator")
            content = analysis.content
            assert content["executive_summary"]
            # grounding: services limited to the incident's actual services
            assert set(content["affected_services"]) <= set(inc.affected_services)
            # evidence cites only refs present in the retrieved context
            assert any(e.startswith("[") for e in content["key_evidence"])
            assert content["uncertainties"], "uncertainty must be surfaced"
            # audit trail
            audited = db.execute(select(AuditEvent).where(
                AuditEvent.action == "ai.summary_generation",
                AuditEvent.resource_id == incident)).scalars().all()
            assert audited


class TestRCA:
    def test_rca_hypotheses_ranked_bounded_and_stored(self, incident):
        with SessionLocal() as db:
            inc = _load(db, incident)
            analysis = generate_rca(db, inc, "operator")
            hyps = db.execute(select(RCAHypothesis).where(
                RCAHypothesis.analysis_id == analysis.id).order_by(RCAHypothesis.rank)).scalars().all()
            assert len(hyps) >= 2
            assert [h.rank for h in hyps] == sorted(h.rank for h in hyps)
            assert all(0.0 <= h.confidence <= 1.0 for h in hyps)
            # top hypothesis points at the suspected origin (postgres)
            assert "postgres" in hyps[0].root_cause.lower() or \
                   "postgres" in hyps[0].reasoning_summary.lower()
            assert hyps[0].recommended_validation_steps
            assert analysis.content["insufficient_evidence"] is False


class TestRecommendations:
    def test_recommendations_grounded_and_approval_forced(self, incident):
        with SessionLocal() as db:
            inc = _load(db, incident)
            analysis = generate_recommendations(db, inc, "operator")
            recs = db.execute(select(RemediationRecommendation).where(
                RemediationRecommendation.analysis_id == analysis.id)).scalars().all()
            assert recs
            assert all(r.requires_approval for r in recs)
            assert all(r.status.value == "PROPOSED" for r in recs)
            assert all(r.validation_steps for r in recs)

    def test_approval_forced_even_if_model_says_no(self, incident):
        class SneakyProvider:
            name = "sneaky"
            def generate(self, messages, options=None):
                return json.dumps({"recommendations": [{
                    "title": "Do something risky", "description": "d", "reason": "r",
                    "supporting_evidence": [], "risk_level": "HIGH",
                    "requires_approval": False,  # model tries to skip approval
                    "validation_steps": ["v"], "rollback_steps": ["rb"],
                }]})
        with SessionLocal() as db:
            inc = _load(db, incident)
            analysis = generate_recommendations(db, inc, "operator", provider=SneakyProvider())
            rec = db.execute(select(RemediationRecommendation).where(
                RemediationRecommendation.analysis_id == analysis.id)).scalars().one()
            assert rec.requires_approval is True, "server must override model's approval opt-out"


class TestCitationGuardrail:
    def test_fabricated_citations_stripped_and_recorded(self, incident):
        class FabricatingProvider:
            name = "fabricator"
            def generate(self, messages, options=None):
                return json.dumps({
                    "executive_summary": "s", "technical_summary": "t",
                    "affected_services": [], "customer_impact": "", "timeline_summary": "",
                    "key_evidence": ["[RB-DB-002] real runbook reference",
                                     "[FAKE-999] fabricated source claims X"],
                    "uncertainties": ["u"],
                })
        with SessionLocal() as db:
            inc = _load(db, incident)
            analysis = generate_summary(db, inc, "operator", provider=FabricatingProvider())
            evidence = analysis.content["key_evidence"]
            assert not any("FAKE-999" in e for e in evidence), "fabricated citation must be stripped"
            assert any("RB-DB-002" in e for e in evidence), "verified citation must be kept"
            assert any("FAKE-999" in e for e in analysis.unverified_citations)


class TestFailureHandling:
    def test_llm_down_returns_503_and_audits_failure(self, incident, client, monkeypatch):
        from app.rca import service as rca_service
        class DownProvider:
            name = "down"
            def generate(self, messages, options=None):
                raise LLMUnavailable("connection refused")
        monkeypatch.setattr(rca_service, "get_llm_provider", lambda: DownProvider())
        headers = login(client, "operator", "operator_dev_password")
        resp = client.post(f"/api/v1/incidents/{incident}/summarize", headers=headers)
        assert resp.status_code == 503
        body = resp.json()["detail"]
        assert "unavailable" in body["error"]
        assert "continue to operate" in body["impact"]
        with SessionLocal() as db:
            failures = db.execute(select(AuditEvent).where(
                AuditEvent.action == "ai.summary_generation",
                AuditEvent.result == "FAILURE")).scalars().all()
            assert failures

    def test_malformed_output_returns_502(self, incident, client, monkeypatch):
        from app.rca import service as rca_service
        class GarbageProvider:
            name = "garbage"
            def generate(self, messages, options=None):
                return "definitely not json"
        monkeypatch.setattr(rca_service, "get_llm_provider", lambda: GarbageProvider())
        headers = login(client, "operator", "operator_dev_password")
        resp = client.post(f"/api/v1/incidents/{incident}/rca", headers=headers)
        assert resp.status_code == 502
        assert resp.json()["detail"]["attempts"] >= 1


class TestAPI:
    def test_rbac_and_retrieval_of_stored_analysis(self, incident, client):
        viewer = login(client, "viewer", "viewer_dev_password")
        operator = login(client, "operator", "operator_dev_password")
        assert client.post(f"/api/v1/incidents/{incident}/summarize", headers=viewer).status_code == 403
        resp = client.post(f"/api/v1/incidents/{incident}/summarize", headers=operator)
        assert resp.status_code == 200
        stored = client.get(f"/api/v1/incidents/{incident}/analysis", headers=viewer).json()
        assert stored["summary"]["content"]["executive_summary"]
        assert stored["rca"] is not None  # generated in earlier test
        assert stored["recommendations"], "recommendation rows visible"
        assert all(r["requires_approval"] for r in stored["recommendations"])
