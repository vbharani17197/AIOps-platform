"""Phase 5 tests: alerting rules, deduplication, correlation, incident creation."""
import uuid
from datetime import datetime, timedelta, timezone

from app.alerting.engine import AlertRuleConfig, run_alerting
from app.anomaly_detection.runner import run_detection
from app.core.db import SessionLocal
from app.correlation.engine import (
    CorrelationConfig,
    dependency_distance,
    run_correlation,
    _suspected_origin,
)
from app.ingestion.service import ingest_logs
from app.models.incident import Alert, AlertStatus, Incident
from app.observability.generator import run_scenario
from sqlalchemy import select
from tests.conftest import login


def unique_env() -> str:
    # environments are constrained; reuse 'test' but isolate via time windows +
    # unique services inside each test where needed
    return "test"


def make_error_logs(service: str, base: datetime, n: int, trace: str | None = None):
    return [
        {
            "timestamp": (base + timedelta(seconds=20 * i)).isoformat(),
            "service": service,
            "environment": "test",
            "severity": "error",
            "message": f"upstream failure {uuid.uuid4().hex[:6]} step={i}",
            "trace_id": trace,
        }
        for i in range(n)
    ]


class TestAlertRules:
    def test_error_log_burst_creates_one_alert_and_merges(self):
        svc = f"svc-{uuid.uuid4().hex[:8]}"
        base = datetime(2026, 7, 1, 10, 0, tzinfo=timezone.utc)
        window = (base - timedelta(minutes=5), base + timedelta(minutes=30))
        with SessionLocal() as db:
            ingest_logs(db, make_error_logs(svc, base, 6, trace="tr-1"))
            r1 = run_alerting(db, start=window[0], end=window[1], environment="test")
            # more errors arrive; rerun must merge, not duplicate
            ingest_logs(db, make_error_logs(svc, base + timedelta(minutes=3), 4, trace="tr-1"))
            r2 = run_alerting(db, start=window[0], end=window[1], environment="test")

            alerts = list(
                db.execute(select(Alert).where(Alert.service == svc)).scalars()
            )
        assert r1["alerts_created"] >= 1
        assert len(alerts) == 1, "burst + rerun must yield exactly one alert"
        assert alerts[0].count >= 10
        assert "tr-1" in alerts[0].trace_ids
        assert r2["alerts_merged"] >= 1

    def test_below_threshold_no_alert(self):
        svc = f"svc-{uuid.uuid4().hex[:8]}"
        base = datetime(2026, 7, 1, 11, 0, tzinfo=timezone.utc)
        with SessionLocal() as db:
            ingest_logs(db, make_error_logs(svc, base, 3))
            run_alerting(
                db,
                start=base - timedelta(minutes=5),
                end=base + timedelta(minutes=30),
                environment="test",
                config=AlertRuleConfig(error_log_min_count=5),
            )
            alerts = list(db.execute(select(Alert).where(Alert.service == svc)).scalars())
        assert alerts == []


class TestCorrelationPrimitives:
    EDGES = {
        "frontend": {"api-gateway"},
        "api-gateway": {"order-service"},
        "order-service": {"payment-service", "postgres"},
        "payment-service": {"postgres"},
    }

    def test_dependency_distance(self):
        assert dependency_distance(self.EDGES, "order-service", "postgres", 3) == 1
        assert dependency_distance(self.EDGES, "api-gateway", "postgres", 3) == 2
        assert dependency_distance(self.EDGES, "postgres", "api-gateway", 3) == 2  # either direction
        assert dependency_distance(self.EDGES, "frontend", "postgres", 2) is None  # hop cap
        assert dependency_distance(self.EDGES, "frontend", "redis", 3) is None

    def test_suspected_origin_is_most_depended_upon(self):
        services = {"api-gateway", "order-service", "payment-service", "postgres"}
        assert _suspected_origin(services, self.EDGES) == "postgres"
        assert _suspected_origin({"frontend", "api-gateway"}, self.EDGES) == "api-gateway"


class TestScenarioBPipeline:
    """The signature integration test: scenario → anomalies → alerts → incident."""

    def _run(self):
        start = datetime.now(timezone.utc) - timedelta(minutes=45)
        end = datetime.now(timezone.utc)
        with SessionLocal() as db:
            # Isolation: this test owns the 'staging' environment. Clear any
            # derived state accumulated by earlier suite runs so alert counts
            # and grouping reflect exactly one scenario execution.
            from sqlalchemy import delete
            from app.models.anomaly import Anomaly
            from app.models.telemetry import LogEvent, MetricPoint
            db.execute(delete(Alert).where(Alert.environment == "staging"))
            db.execute(delete(Incident).where(Incident.environment == "staging"))
            db.execute(delete(Anomaly).where(Anomaly.environment == "staging"))
            db.execute(delete(LogEvent).where(LogEvent.environment == "staging"))
            db.execute(delete(MetricPoint).where(MetricPoint.environment == "staging"))
            db.commit()
            run_scenario(db, "B", duration_minutes=40, interval_seconds=15,
                         environment="staging", seed=123)
            run_detection(db, start=start, end=end)
            run_alerting(db, start=start, end=end, environment="staging")
            result = run_correlation(db, start=start, end=end, environment="staging")
        return result

    def test_scenario_b_creates_one_explained_incident(self):
        result = self._run()
        assert result["incidents_created"] >= 1
        # The dominant incident must span postgres and its dependents
        top = max(result["incidents"], key=lambda i: i["alerts"])
        assert "postgres" in top["affected_services"]
        assert set(top["affected_services"]) & {"order-service", "payment-service", "api-gateway"}
        assert top["suspected_origin"] == "postgres"
        reasons = " | ".join(top["correlation_reasons"])
        assert "dependency-related" in reasons
        assert "suspected origin: postgres" in reasons
        assert any("minutes" in r for r in top["correlation_reasons"])

        # correlated alerts are linked and status-transitioned
        with SessionLocal() as db:
            incident = db.get(Incident, uuid.UUID(top["id"]))
            linked = list(db.execute(select(Alert).where(Alert.incident_id == incident.id)).scalars())
        assert len(linked) == top["alerts"]
        assert all(a.status == AlertStatus.CORRELATED for a in linked)

    def test_rerun_correlation_does_not_duplicate_incidents(self):
        with SessionLocal() as db:
            before = len(list(db.execute(select(Incident)).scalars()))
            run_correlation(db, environment="staging")
            after = len(list(db.execute(select(Incident)).scalars()))
        assert after == before, "already-correlated alerts must not form new incidents"


class TestAlertAPI:
    def test_list_and_filter(self, client):
        headers = login(client, "viewer", "viewer_dev_password")
        resp = client.get("/api/v1/alerts", params={"status": "CORRELATED"}, headers=headers)
        assert resp.status_code == 200
        body = resp.json()
        assert all(i["status"] == "CORRELATED" for i in body["items"])

    def test_generate_requires_operator(self, client):
        headers = login(client, "viewer", "viewer_dev_password")
        assert client.post("/api/v1/alerts/generate", json={}, headers=headers).status_code == 403
        assert client.post("/api/v1/correlate", json={}, headers=headers).status_code == 403

    def test_pipeline_run(self, client):
        headers = login(client, "operator", "operator_dev_password")
        resp = client.post("/api/v1/pipeline/run", json={"environment": "staging"}, headers=headers)
        assert resp.status_code == 200
        body = resp.json()
        assert {"detection", "alerting", "correlation"} <= set(body)
