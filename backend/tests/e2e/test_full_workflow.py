"""Phase 14 end-to-end test.

Proves the complete platform workflow over the real HTTP API, exactly as the
spec's verification rules require:

  synthetic incident → ingest → detect → alert → correlate → incident →
  retrieve similar incidents + runbooks (cited) → summarize → RCA (evidence +
  uncertainty) → recommend → human approval → sandboxed execution →
  post-action verification → audit trail → dashboard-visible history.

Everything runs against Postgres + Redis + the stub LLM provider (so it is
deterministic and needs no Ollama). This is the single test that ties every
phase together.
"""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, select

from app.core.db import SessionLocal
from app.models.anomaly import Anomaly
from app.models.audit import AuditEvent
from app.models.incident import Alert, Incident
from app.models.telemetry import LogEvent, MetricPoint
from tests.conftest import login


@pytest.fixture(scope="module")
def e2e_env(seeded):
    """Clean the e2e-dedicated 'test' slice before the walkthrough."""
    with SessionLocal() as db:
        for model, col in [(Alert, Alert.environment), (Incident, Incident.environment),
                           (Anomaly, Anomaly.environment), (LogEvent, LogEvent.environment),
                           (MetricPoint, MetricPoint.environment)]:
            db.execute(delete(model).where(col == "test"))
        db.commit()
    return True


def test_full_incident_lifecycle_over_api(e2e_env, client):
    operator = login(client, "operator", "operator_dev_password")
    admin = login(client, "admin", "admin_dev_password")
    viewer = login(client, "viewer", "viewer_dev_password")

    # 1. Generate a synthetic database-exhaustion incident (Scenario B).
    sim = client.post("/api/v1/simulate",
                      json={"scenario": "B", "duration_minutes": 40, "seed": 7777,
                            "environment": "test"}, headers=operator)
    assert sim.status_code == 200, sim.text
    assert sim.json()["metrics"]["accepted"] > 0
    assert sim.json()["logs"]["accepted"] > 0

    # 2. Run the pipeline: detect → alert → correlate.
    start = (datetime.now(timezone.utc) - timedelta(minutes=45)).isoformat()
    pipe = client.post("/api/v1/pipeline/run",
                       json={"start": start, "environment": "test"}, headers=operator)
    assert pipe.status_code == 200, pipe.text
    body = pipe.json()
    assert body["detection"]["new_anomalies"] > 0
    assert body["alerting"]["alerts_created"] > 0
    assert body["correlation"]["incidents_created"] >= 1

    # 3. Locate the incident; confirm origin + blast radius.
    incidents = client.get("/api/v1/incidents?environment=test&limit=20", headers=viewer).json()
    assert incidents["items"], "no incident created"
    incident = max(incidents["items"], key=lambda i: len(i["affected_services"]))
    inc_id = incident["id"]
    assert incident["suspected_origin"] == "postgres"
    assert "postgres" in incident["affected_services"]
    assert incident["correlation_reasons"], "correlation must be explained"

    # 4. Evidence is inspectable (no hidden-evidence AI).
    evidence = client.get(f"/api/v1/incidents/{inc_id}/evidence", headers=viewer).json()
    assert evidence["anomalies"] and evidence["logs"]
    assert evidence["dependency_context"]["suspected_origin"] == "postgres"

    # 5. RAG retrieval returns cited runbooks + similar incidents.
    retrieval = client.post(f"/api/v1/incidents/{inc_id}/retrieve", headers=operator).json()
    all_refs = {c["doc_ref"] for c in retrieval["runbooks"]} | \
               {c["doc_ref"] for c in retrieval["similar_incidents"]}
    assert "RB-DB-002" in all_refs
    assert all(c["citation"] for c in retrieval["runbooks"]), "citations required"

    # 6. AI incident summary — labelled, with surfaced uncertainty.
    summary = client.post(f"/api/v1/incidents/{inc_id}/summarize", headers=operator)
    assert summary.status_code == 200, summary.text
    scontent = summary.json()["content"]
    assert scontent["executive_summary"]
    assert set(scontent["affected_services"]) <= set(incident["affected_services"])
    assert scontent["uncertainties"], "uncertainty must be surfaced"

    # 7. RCA — ranked hypotheses, evidence, bounded confidence, no fabricated cites.
    rca = client.post(f"/api/v1/incidents/{inc_id}/rca", headers=operator)
    assert rca.status_code == 200, rca.text
    rcontent = rca.json()["content"]
    assert not rcontent["insufficient_evidence"]
    top = rcontent["hypotheses"][0]
    assert "postgres" in (top["root_cause"] + top["reasoning_summary"]).lower()
    assert 0.0 <= top["confidence"] <= 1.0
    assert top["supporting_evidence"]
    assert rca.json()["unverified_citations"] == []

    # 8. Remediation recommendation — grounded, approval forced.
    recs = client.post(f"/api/v1/incidents/{inc_id}/recommendations", headers=operator)
    assert recs.status_code == 200, recs.text
    analysis = client.get(f"/api/v1/incidents/{inc_id}/analysis", headers=viewer).json()
    assert analysis["recommendations"], "recommendation rows must exist"
    rec = analysis["recommendations"][0]
    assert rec["requires_approval"] is True
    rec_id = rec["id"]

    # 9. A viewer cannot approve (backend authorization, not just UI).
    denied = client.post(f"/api/v1/remediation/{rec_id}/approve",
                         json={"action_id": "reset_demo_connection_pool",
                               "parameters": {"service": "postgres"}}, headers=viewer)
    assert denied.status_code == 403

    # 10. Operator approves a LOW-risk allowlisted action.
    approve = client.post(f"/api/v1/remediation/{rec_id}/approve",
                          json={"action_id": "reset_demo_connection_pool",
                                "parameters": {"service": "postgres"}}, headers=operator)
    assert approve.status_code == 200, approve.text
    assert approve.json()["status"] == "APPROVED"

    # 11. Execute in the sandbox; post-action verification must pass.
    execute = client.post(f"/api/v1/remediation/{rec_id}/execute",
                          json={"environment": "test"}, headers=operator)
    assert execute.status_code == 200, execute.text
    ex = execute.json()
    assert ex["status"] == "SUCCEEDED"
    assert ex["verification"]["passed"] is True
    assert ex["verification"]["checks"]["db_connections"] < 70

    # 12. Re-execution is blocked (no double-execution).
    assert client.post(f"/api/v1/remediation/{rec_id}/execute",
                       json={"environment": "test"}, headers=operator).status_code == 409

    # 13. Incident lifecycle transitions through the real state machine.
    for status in ("INVESTIGATING", "MITIGATING", "RESOLVED"):
        resp = client.post(f"/api/v1/incidents/{inc_id}/status",
                           json={"status": status}, headers=operator)
        assert resp.status_code == 200, f"{status}: {resp.text}"

    # 14. Feedback on the AI analysis.
    fb = client.post("/api/v1/feedback",
                     json={"incident_id": inc_id, "target_type": "RCA",
                           "target_id": inc_id, "rating": "HELPFUL"}, headers=operator)
    assert fb.status_code == 201

    # 15. Complete audit trail is visible and ordered.
    with SessionLocal() as db:
        actions = set(db.execute(
            select(AuditEvent.action).where(AuditEvent.resource_id.in_(
                [inc_id, rec_id]))).scalars())
    required = {
        "ai.summary_generation", "ai.rca_generation", "ai.recommendation_generation",
        "remediation.approved", "remediation.executed", "feedback.submitted",
    }
    missing = required - actions
    assert not missing, f"missing audit events: {missing}"

    # 16. Dashboard-facing timeline reflects the whole story.
    timeline = client.get(f"/api/v1/incidents/{inc_id}/timeline", headers=viewer).json()
    assert len(timeline) >= 3
    assert any(e["type"] == "audit" for e in timeline)
