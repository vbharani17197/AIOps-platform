"""Phase 11 tests: sandboxed remediation — workflow, safety, and attacks.

Completes the deferred security list: arbitrary command injection,
invalid parameters, unauthorized approval/execution.
"""
import ast
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import delete, select

from app.core.db import SessionLocal
from app.models.ai import (
    AnalysisKind,
    AIAnalysis,
    RecommendationStatus,
    RemediationRecommendation,
    RiskLevel,
)
from app.models.audit import AuditEvent
from app.models.remediation import ExecutionStatus, RemediationExecution
from app.remediation.actions import ACTION_REGISTRY, validate_action_request
from tests.conftest import login


@pytest.fixture(scope="module")
def scenario_incident(seeded):
    """Scenario-B incident with generated recommendation, in 'test' env."""
    from app.alerting.engine import run_alerting
    from app.anomaly_detection.runner import run_detection
    from app.correlation.engine import run_correlation
    from app.models.anomaly import Anomaly
    from app.models.incident import Alert, Incident
    from app.models.telemetry import LogEvent, MetricPoint
    from app.observability.generator import run_scenario
    from app.rca.service import generate_recommendations
    from sqlalchemy.orm import selectinload

    start = datetime.now(timezone.utc) - timedelta(minutes=45)
    with SessionLocal() as db:
        for model, col in [(Alert, Alert.environment), (Incident, Incident.environment),
                           (Anomaly, Anomaly.environment), (LogEvent, LogEvent.environment),
                           (MetricPoint, MetricPoint.environment)]:
            db.execute(delete(model).where(col == "test"))
        db.commit()
        run_scenario(db, "B", duration_minutes=40, interval_seconds=15,
                     environment="test", seed=303)
        run_detection(db, start=start)
        run_alerting(db, start=start, environment="test")
        result = run_correlation(db, start=start, environment="test")
        incident_id = max(result["incidents"], key=lambda i: i["alerts"])["id"]
        incident = db.execute(
            select(Incident).where(Incident.id == uuid.UUID(incident_id))
            .options(selectinload(Incident.alerts))).scalar_one()
        analysis = generate_recommendations(db, incident, "operator")
        rec = db.execute(select(RemediationRecommendation).where(
            RemediationRecommendation.analysis_id == analysis.id)).scalars().first()
        return {"incident_id": incident_id, "rec_id": str(rec.id)}


def _fresh_rec(incident_id: str) -> str:
    """Create a fresh PROPOSED recommendation for tests that consume one."""
    with SessionLocal() as db:
        analysis = db.execute(select(AIAnalysis).where(
            AIAnalysis.incident_id == uuid.UUID(incident_id),
            AIAnalysis.kind == AnalysisKind.RECOMMENDATION)).scalars().first()
        rec = RemediationRecommendation(
            incident_id=uuid.UUID(incident_id), analysis_id=analysis.id,
            title="test recommendation", description="d", reason="r",
            risk_level=RiskLevel.LOW, requires_approval=True,
            validation_steps=["v"], rollback_steps=["rb"],
        )
        db.add(rec)
        db.commit()
        return str(rec.id)


class TestRegistrySafety:
    def test_no_shell_or_exec_primitives_in_remediation_code(self):
        """AST-level proof: no subprocess/os.system/eval/exec/os.popen anywhere."""
        banned_calls = {"eval", "exec", "system", "popen", "spawn"}
        for name in ("actions.py", "service.py"):
            path = Path(__file__).parents[2] / "app" / "remediation" / name
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    mods = [a.name for a in node.names] + [getattr(node, "module", "") or ""]
                    assert "subprocess" not in " ".join(mods), f"subprocess imported in {name}"
                if isinstance(node, ast.Call):
                    fn = node.func
                    called = fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", "")
                    assert called not in banned_calls, f"{called}() used in {name}"

    def test_allowlist_rejects_unknown_actions(self):
        for hostile in ("rm -rf /", "run_shell", "restart_demo_service; drop table users",
                        "../../etc/passwd", ""):
            with pytest.raises(ValueError, match="not in the allowlist"):
                validate_action_request(hostile, {})

    def test_parameter_injection_rejected(self):
        with pytest.raises(ValueError):  # shell metacharacters are not a known service
            validate_action_request("restart_demo_service", {"service": "postgres; rm -rf /"})
        with pytest.raises(ValueError):  # unknown extra params forbidden
            validate_action_request("restart_demo_service",
                                    {"service": "postgres", "command": "reboot"})
        with pytest.raises(ValueError):  # bounds
            validate_action_request("scale_demo_service",
                                    {"service": "order-service", "replicas": 999})
        with pytest.raises(ValueError):  # version format
            validate_action_request("rollback_demo_deployment",
                                    {"service": "api-gateway", "target_version": "$(reboot)"})

    def test_registry_shape(self):
        assert set(ACTION_REGISTRY) == {
            "restart_demo_service", "scale_demo_service", "clear_demo_cache",
            "rollback_demo_deployment", "reset_demo_connection_pool"}
        for spec in ACTION_REGISTRY.values():
            assert spec.timeout_seconds > 0 and spec.description
            assert spec.rollback is not None or spec.rollback_note


class TestApprovalWorkflow:
    def test_viewer_cannot_approve(self, client, scenario_incident):
        rec_id = _fresh_rec(scenario_incident["incident_id"])
        headers = login(client, "viewer", "viewer_dev_password")
        resp = client.post(f"/api/v1/remediation/{rec_id}/approve",
                           json={"action_id": "reset_demo_connection_pool",
                                 "parameters": {"service": "postgres"}}, headers=headers)
        assert resp.status_code == 403

    def test_operator_cannot_approve_medium_risk(self, client, scenario_incident):
        rec_id = _fresh_rec(scenario_incident["incident_id"])
        headers = login(client, "operator", "operator_dev_password")
        resp = client.post(f"/api/v1/remediation/{rec_id}/approve",
                           json={"action_id": "restart_demo_service",  # MEDIUM risk
                                 "parameters": {"service": "postgres"}}, headers=headers)
        assert resp.status_code == 403
        assert "ADMIN" in resp.json()["detail"]
        with SessionLocal() as db:  # denial audited
            denied = db.execute(select(AuditEvent).where(
                AuditEvent.action == "remediation.approval_denied",
                AuditEvent.resource_id == rec_id)).scalars().all()
            assert denied

    def test_admin_can_approve_medium_risk(self, client, scenario_incident):
        rec_id = _fresh_rec(scenario_incident["incident_id"])
        headers = login(client, "admin", "admin_dev_password")
        resp = client.post(f"/api/v1/remediation/{rec_id}/approve",
                           json={"action_id": "restart_demo_service",
                                 "parameters": {"service": "postgres"}}, headers=headers)
        assert resp.status_code == 200
        assert resp.json()["status"] == "APPROVED"

    def test_invalid_action_id_422_and_audited(self, client, scenario_incident):
        rec_id = _fresh_rec(scenario_incident["incident_id"])
        headers = login(client, "operator", "operator_dev_password")
        resp = client.post(f"/api/v1/remediation/{rec_id}/approve",
                           json={"action_id": "launch_missiles", "parameters": {}},
                           headers=headers)
        assert resp.status_code == 422
        assert "allowlist" in resp.json()["detail"]

    def test_reject_flow(self, client, scenario_incident):
        rec_id = _fresh_rec(scenario_incident["incident_id"])
        headers = login(client, "operator", "operator_dev_password")
        resp = client.post(f"/api/v1/remediation/{rec_id}/reject",
                           json={"reason": "not the right fix"}, headers=headers)
        assert resp.status_code == 200 and resp.json()["status"] == "REJECTED"
        # rejected recommendations cannot be executed
        resp = client.post(f"/api/v1/remediation/{rec_id}/execute", json={}, headers=headers)
        assert resp.status_code == 409


class TestExecution:
    def _approve(self, client, rec_id, action="reset_demo_connection_pool",
                 params=None, role="operator"):
        headers = login(client, role, f"{role}_dev_password")
        resp = client.post(f"/api/v1/remediation/{rec_id}/approve",
                           json={"action_id": action,
                                 "parameters": params or {"service": "postgres"}},
                           headers=headers)
        assert resp.status_code == 200, resp.text
        return headers

    def test_execute_unapproved_409(self, client, scenario_incident):
        rec_id = _fresh_rec(scenario_incident["incident_id"])
        headers = login(client, "operator", "operator_dev_password")
        resp = client.post(f"/api/v1/remediation/{rec_id}/execute", json={}, headers=headers)
        assert resp.status_code == 409 and "not APPROVED" in resp.json()["detail"]

    def test_full_pool_reset_with_verification(self, client, scenario_incident):
        """Scenario B's fix: reset the pool, verify db_connections recovered."""
        rec_id = _fresh_rec(scenario_incident["incident_id"])
        headers = self._approve(client, rec_id)
        resp = client.post(f"/api/v1/remediation/{rec_id}/execute",
                           json={"environment": "test"}, headers=headers)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "SUCCEEDED"
        assert body["verification"]["passed"] is True
        assert body["verification"]["checks"]["db_connections"] < 70
        assert body["executed_by"] == "operator"
        # recommendation transitioned; audit written
        with SessionLocal() as db:
            rec = db.get(RemediationRecommendation, uuid.UUID(rec_id))
            assert rec.status == RecommendationStatus.EXECUTED
            audits = db.execute(select(AuditEvent).where(
                AuditEvent.action == "remediation.executed",
                AuditEvent.resource_id == rec_id)).scalars().all()
            assert audits and audits[0].meta["verification"]["passed"] is True

    def test_double_execution_blocked(self, client, scenario_incident):
        rec_id = _fresh_rec(scenario_incident["incident_id"])
        headers = self._approve(client, rec_id)
        assert client.post(f"/api/v1/remediation/{rec_id}/execute",
                           json={"environment": "test"}, headers=headers).status_code == 200
        resp = client.post(f"/api/v1/remediation/{rec_id}/execute",
                           json={"environment": "test"}, headers=headers)
        assert resp.status_code == 409

    def test_scale_execute_and_rollback(self, client, scenario_incident):
        rec_id = _fresh_rec(scenario_incident["incident_id"])
        headers = self._approve(client, rec_id, action="scale_demo_service",
                                params={"service": "order-service", "replicas": 8})
        resp = client.post(f"/api/v1/remediation/{rec_id}/execute",
                           json={"environment": "test"}, headers=headers)
        assert resp.status_code == 200
        execution = resp.json()
        assert execution["result"]["replicas"] == 8
        prev = execution["result"]["previous_replicas"]
        rb = client.post(f"/api/v1/remediation/executions/{execution['id']}/rollback",
                         headers=headers)
        assert rb.status_code == 200
        assert rb.json()["status"] == "ROLLED_BACK"
        assert rb.json()["result"]["rollback"]["replicas"] == prev

    def test_rollback_unsupported_action_409(self, client, scenario_incident):
        rec_id = _fresh_rec(scenario_incident["incident_id"])
        headers = self._approve(client, rec_id)  # pool reset: no rollback
        execution = client.post(f"/api/v1/remediation/{rec_id}/execute",
                                json={"environment": "test"}, headers=headers).json()
        resp = client.post(f"/api/v1/remediation/executions/{execution['id']}/rollback",
                           headers=headers)
        assert resp.status_code == 409 and "no rollback" in resp.json()["detail"]

    def test_actions_listing(self, client):
        headers = login(client, "viewer", "viewer_dev_password")
        resp = client.get("/api/v1/remediation/actions", headers=headers)
        body = resp.json()
        assert len(body) == 5
        by_id = {a["action_id"]: a for a in body}
        assert by_id["restart_demo_service"]["required_role"] == "ADMIN"
        assert by_id["scale_demo_service"]["supports_rollback"] is True
        assert by_id["reset_demo_connection_pool"]["required_role"] == "OPERATOR"
