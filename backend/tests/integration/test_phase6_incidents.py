"""Phase 6 tests: incident lifecycle, evidence aggregation, timeline, audit, topology."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.alerting.engine import run_alerting
from app.anomaly_detection.runner import run_detection
from app.audit.service import record_audit
from app.core.db import SessionLocal
from app.correlation.engine import run_correlation
from app.incidents.service import InvalidTransition, transition_incident
from app.models.audit import AuditEvent
from app.models.incident import Alert, AlertStatus, Incident, IncidentStatus
from app.observability.generator import run_scenario
from tests.conftest import login


@pytest.fixture(scope="module")
def incident_id(seeded):
    """One fresh scenario-B incident in the 'test' environment for this module."""
    from sqlalchemy import delete
    from app.models.anomaly import Anomaly
    from app.models.telemetry import LogEvent, MetricPoint

    start = datetime.now(timezone.utc) - timedelta(minutes=45)
    with SessionLocal() as db:
        for model, col in [
            (Alert, Alert.environment), (Incident, Incident.environment),
            (Anomaly, Anomaly.environment), (LogEvent, LogEvent.environment),
            (MetricPoint, MetricPoint.environment),
        ]:
            db.execute(delete(model).where(col == "test"))
        db.commit()
        run_scenario(db, "B", duration_minutes=40, interval_seconds=15,
                     environment="test", seed=55)
        run_detection(db, start=start)
        run_alerting(db, start=start, environment="test")
        result = run_correlation(db, start=start, environment="test")
    assert result["incidents_created"] >= 1
    top = max(result["incidents"], key=lambda i: i["alerts"])
    return top["id"]


class TestLifecycle:
    def test_valid_transition_chain_and_alert_resolution(self, incident_id):
        import uuid
        with SessionLocal() as db:
            incident = db.get(Incident, uuid.UUID(incident_id))
            transition_incident(db, incident, IncidentStatus.INVESTIGATING, "operator")
            transition_incident(db, incident, IncidentStatus.MITIGATING, "operator")
            transition_incident(db, incident, IncidentStatus.RESOLVED, "operator")
            db.refresh(incident)
            assert incident.status == IncidentStatus.RESOLVED
            alerts = list(db.execute(select(Alert).where(Alert.incident_id == incident.id)).scalars())
            assert alerts and all(a.status == AlertStatus.RESOLVED for a in alerts)

    def test_invalid_transition_rejected_and_audited(self, incident_id):
        import uuid
        with SessionLocal() as db:
            incident = db.get(Incident, uuid.UUID(incident_id))
            # RESOLVED -> MITIGATING is not a valid edge
            with pytest.raises(InvalidTransition):
                transition_incident(db, incident, IncidentStatus.MITIGATING, "operator")
            failures = list(
                db.execute(
                    select(AuditEvent).where(
                        AuditEvent.resource_id == incident_id,
                        AuditEvent.result == "FAILURE",
                    )
                ).scalars()
            )
            assert failures, "invalid transition must be audited as FAILURE"

    def test_status_change_audit_trail_complete(self, incident_id):
        with SessionLocal() as db:
            events = list(
                db.execute(
                    select(AuditEvent).where(
                        AuditEvent.resource_id == incident_id,
                        AuditEvent.action == "incident.status_change",
                        AuditEvent.result == "SUCCESS",
                    )
                ).scalars()
            )
        transitions = [(e.meta["from"], e.meta["to"]) for e in events]
        assert ("OPEN", "INVESTIGATING") in transitions
        assert ("MITIGATING", "RESOLVED") in transitions
        assert all(e.username == "operator" for e in events)

    def test_creation_was_audited_by_system(self, incident_id):
        with SessionLocal() as db:
            created = db.execute(
                select(AuditEvent).where(
                    AuditEvent.resource_id == incident_id,
                    AuditEvent.action == "incident.created",
                )
            ).scalar_one()
        assert created.username == "system"
        assert created.meta["alerts"] >= 2


class TestAuditRedaction:
    def test_secrets_never_stored_in_audit_meta(self):
        with SessionLocal() as db:
            ev = record_audit(
                db,
                username="tester",
                action="test.redaction",
                resource_type="test",
                meta={"note": "password=supersecret123", "nested": {"url": "postgresql://u:p@h/db"}},
                commit=True,
            )
            db.refresh(ev)
            assert "supersecret123" not in str(ev.meta)
            assert ":p@" not in str(ev.meta)
            assert "[REDACTED]" in ev.meta["note"]


class TestIncidentAPI:
    def test_list_and_detail(self, client, incident_id):
        headers = login(client, "viewer", "viewer_dev_password")
        resp = client.get("/api/v1/incidents", params={"environment": "test"}, headers=headers)
        assert resp.status_code == 200 and resp.json()["total"] >= 1
        detail = client.get(f"/api/v1/incidents/{incident_id}", headers=headers).json()
        assert detail["suspected_origin"] == "postgres"
        assert len(detail["alerts"]) >= 2
        assert detail["correlation_reasons"]

    def test_viewer_cannot_transition(self, client, incident_id):
        headers = login(client, "viewer", "viewer_dev_password")
        resp = client.post(
            f"/api/v1/incidents/{incident_id}/status", json={"status": "CLOSED"}, headers=headers
        )
        assert resp.status_code == 403

    def test_operator_transition_and_conflict(self, client, incident_id):
        headers = login(client, "operator", "operator_dev_password")
        # incident is RESOLVED from lifecycle test; RESOLVED -> CLOSED valid
        resp = client.post(
            f"/api/v1/incidents/{incident_id}/status", json={"status": "CLOSED"}, headers=headers
        )
        assert resp.status_code == 200 and resp.json()["status"] == "CLOSED"
        # CLOSED is terminal
        resp = client.post(
            f"/api/v1/incidents/{incident_id}/status", json={"status": "OPEN"}, headers=headers
        )
        assert resp.status_code == 409

    def test_evidence_endpoint(self, client, incident_id):
        headers = login(client, "viewer", "viewer_dev_password")
        ev = client.get(f"/api/v1/incidents/{incident_id}/evidence", headers=headers).json()
        assert ev["anomalies"], "evidence must include the anomalies behind the alerts"
        assert ev["logs"], "evidence must include supporting logs"
        assert ev["dependency_context"]["suspected_origin"] == "postgres"
        assert ev["dependency_context"]["edges"], "affected-subgraph edges expected"
        assert any(a["explanation"] for a in ev["anomalies"])

    def test_timeline_endpoint_ordered(self, client, incident_id):
        headers = login(client, "viewer", "viewer_dev_password")
        tl = client.get(f"/api/v1/incidents/{incident_id}/timeline", headers=headers).json()
        assert len(tl) >= 4
        stamps = [e["timestamp"] for e in tl]
        assert stamps == sorted(stamps)
        types = {e["type"] for e in tl}
        assert {"incident", "alert", "audit"} <= types

    def test_audit_listing_filters(self, client, incident_id):
        headers = login(client, "viewer", "viewer_dev_password")
        resp = client.get(
            "/api/v1/audit",
            params={"resource_type": "incident", "resource_id": incident_id},
            headers=headers,
        )
        body = resp.json()
        assert body["total"] >= 4
        actions = {i["action"] for i in body["items"]}
        assert "incident.created" in actions and "incident.status_change" in actions


class TestTopologyAPI:
    def test_topology_graph(self, client):
        headers = login(client, "viewer", "viewer_dev_password")
        resp = client.get("/api/v1/topology", headers=headers)
        body = resp.json()
        assert len(body["nodes"]) == 9
        assert len(body["edges"]) == 13
        names = {n["name"] for n in body["nodes"]}
        assert {"frontend", "api-gateway", "postgres", "redis"} <= names

    def test_topology_requires_auth(self, client):
        assert client.get("/api/v1/topology").status_code == 401
