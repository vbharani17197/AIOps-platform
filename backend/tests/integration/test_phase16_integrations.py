"""Phase 16 tests: Teams notifications + PostHog analytics + change report.

Covers: Adaptive Card shape, per-event toggles, fail-soft delivery, analytics
no-op-when-disabled, change-report construction from a real execution, the
recurring-offender pattern query, and the API surface.
"""
from types import SimpleNamespace

from app.notifications.channels import Notification, TeamsChannel, ConsoleChannel
from app.remediation.change_report import build_change_report
from tests.conftest import login


class TestTeamsAdaptiveCard:
    def _n(self):
        return Notification(
            title="New incident", summary="7 services affected", severity="CRITICAL",
            facts={"Origin": "postgres"}, link_text="Open", link_url="http://x/i/1",
        )

    def test_card_envelope_shape(self):
        card = TeamsChannel(webhook_url="http://x")._adaptive_card(self._n())
        assert card["type"] == "message"
        att = card["attachments"][0]
        assert att["contentType"] == "application/vnd.microsoft.card.adaptive"
        body = att["content"]
        assert body["type"] == "AdaptiveCard"
        assert body["version"] == "1.4"
        # severity maps to a colour + emoji
        assert body["body"][0]["color"] == "Attention"
        # link becomes an OpenUrl action
        assert body["actions"][0]["type"] == "Action.OpenUrl"
        assert body["actions"][0]["url"] == "http://x/i/1"
        # facts become a FactSet
        assert any(b["type"] == "FactSet" for b in body["body"])

    def test_no_action_without_link(self):
        n = Notification(title="t", summary="s")
        card = TeamsChannel(webhook_url="http://x")._adaptive_card(n)
        assert "actions" not in card["attachments"][0]["content"]

    def test_empty_webhook_fails_soft(self):
        assert TeamsChannel(webhook_url="").send(self._n()) is False

    def test_http_error_fails_soft(self, monkeypatch):
        import httpx
        def boom(*a, **k):
            raise httpx.ConnectError("refused")
        monkeypatch.setattr(httpx, "post", boom)
        assert TeamsChannel(webhook_url="http://x").send(self._n()) is False

    def test_console_channel_always_succeeds(self):
        assert ConsoleChannel().send(self._n()) is True


class TestNotificationToggles:
    def test_incident_toggle_off_returns_empty(self, monkeypatch):
        from app.notifications import service
        monkeypatch.setattr(service.settings, "NOTIFY_ON_INCIDENT_CREATED", False)
        incident = SimpleNamespace(
            id="1", title="t", affected_services=["a"], suspected_origin="a",
            severity=SimpleNamespace(value="HIGH"), environment="test")
        assert service.notify_incident_created(incident) == {}

    def test_critical_alert_only_fires_on_critical(self, monkeypatch):
        from app.notifications import service
        monkeypatch.setattr(service.settings, "NOTIFY_ON_CRITICAL_ALERT", True)
        high = SimpleNamespace(title="t", description="d", service="s", count=1,
                               environment="test", severity=SimpleNamespace(value="HIGH"))
        # non-critical: skipped
        assert service.notify_critical_alert(high) == {}
        crit = SimpleNamespace(title="t", description="d", service="s", count=1,
                               environment="test", severity=SimpleNamespace(value="CRITICAL"))
        # critical: dispatched (console at minimum)
        assert service.notify_critical_alert(crit).get("console") is True


class TestAnalyticsFailSoft:
    def test_capture_noop_when_disabled(self):
        from app.analytics.service import capture, _client, reset_client_cache
        reset_client_cache()
        assert _client() is None
        # must not raise
        capture("some_event", foo="bar")

    def test_track_helpers_noop(self):
        from app.analytics import service
        incident = SimpleNamespace(id="1", severity=SimpleNamespace(value="HIGH"),
                                   suspected_origin="postgres", affected_services=["a", "b"],
                                   environment="test")
        service.track_incident_created(incident)  # no raise


class TestChangeReport:
    def test_report_from_pool_reset(self):
        execution = SimpleNamespace(
            action_id="reset_demo_connection_pool", parameters={"service": "postgres"},
            status=SimpleNamespace(value="SUCCEEDED"), duration_ms=12, executed_by="operator",
            result={"pool_resets_total": 3},
            verification={"passed": True, "checks": {"db_connections": 40.0,
                                                     "expectation": "db_connections<70"}})
        rec = SimpleNamespace(validation_steps=["Confirm recovery", "Confirm downstream"])
        report = build_change_report(execution, rec)
        assert report["verification_passed"] is True
        metrics = {c["metric"]: c for c in report["changes"]}
        assert metrics["db_connections"]["after"] == 40.0
        assert metrics["db_connections"]["note"] == "db_connections<70"
        assert all(s["status"] == "passed" for s in report["validation_checklist"])
        assert report["rollback_available"] is False  # pool reset has no rollback

    def test_report_from_scale_shows_before_after_delta(self):
        execution = SimpleNamespace(
            action_id="scale_demo_service", parameters={"service": "order-service", "replicas": 8},
            status=SimpleNamespace(value="SUCCEEDED"), duration_ms=5, executed_by="operator",
            result={"previous_replicas": 4, "replicas": 8},
            verification={"passed": True, "checks": {"replicas": 8, "expected": 8}})
        rec = SimpleNamespace(validation_steps=["Confirm replica count"])
        report = build_change_report(execution, rec)
        replicas = next(c for c in report["changes"] if c["metric"] == "replicas")
        assert replicas["before"] == 4 and replicas["after"] == 8 and replicas["delta"] == 4
        assert report["rollback_available"] is True

    def test_failed_verification_marks_steps_unconfirmed(self):
        execution = SimpleNamespace(
            action_id="reset_demo_connection_pool", parameters={"service": "postgres"},
            status=SimpleNamespace(value="FAILED"), duration_ms=9, executed_by="operator",
            result={}, verification={"passed": False, "checks": {"db_connections": 95.0}})
        rec = SimpleNamespace(validation_steps=["Confirm recovery"])
        report = build_change_report(execution, rec)
        assert report["verification_passed"] is False
        assert report["validation_checklist"][0]["status"] == "not_confirmed"


class TestRecurringOffenders:
    def test_query_and_classification(self, seeded):
        """Create several postgres-origin incidents, expect an offender row."""
        import uuid
        from datetime import datetime, timezone
        from sqlalchemy import delete
        from app.core.db import SessionLocal
        from app.models.incident import Incident
        from app.analytics.service import recurring_offenders

        with SessionLocal() as db:
            db.execute(delete(Incident).where(Incident.environment == "pattern-test"))
            db.commit()
            for i in range(4):
                db.add(Incident(
                    title=f"inc {i}", description="d",
                    severity=list(__import__("app.models.anomaly", fromlist=["Severity"]).Severity)[1],
                    environment="pattern-test", started_at=datetime.now(timezone.utc),
                    detected_at=datetime.now(timezone.utc), affected_services=["postgres"],
                    suspected_origin="postgres", correlation_reasons=["r"]))
            db.commit()
            offenders = recurring_offenders(db, days=30, threshold=3)
            db.execute(delete(Incident).where(Incident.environment == "pattern-test"))
            db.commit()

        pg = next((o for o in offenders if o["service"] == "postgres"), None)
        assert pg is not None
        assert pg["incident_count"] >= 4
        # >= 2x threshold (6)? we have 4, so classification is "bug"
        assert pg["suggested_classification"] in ("bug", "enhancement")
        assert "postgres" in pg["rationale"]


class TestAnalyticsAPI:
    def test_status_endpoint(self, client):
        headers = login(client, "viewer", "viewer_dev_password")
        resp = client.get("/api/v1/analytics/status", headers=headers)
        assert resp.status_code == 200
        body = resp.json()
        assert "analytics_enabled" in body and "teams_configured" in body

    def test_recurring_offenders_endpoint(self, client):
        headers = login(client, "operator", "operator_dev_password")
        resp = client.get("/api/v1/analytics/recurring-offenders?days=30", headers=headers)
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)

    def test_test_notification_requires_admin(self, client):
        operator = login(client, "operator", "operator_dev_password")
        assert client.post("/api/v1/analytics/notifications/test", headers=operator).status_code == 403
        admin = login(client, "admin", "admin_dev_password")
        resp = client.post("/api/v1/analytics/notifications/test", headers=admin)
        assert resp.status_code == 200
        assert resp.json()["dispatched"]["console"] is True
