"""Phase 3 tests: synthetic generator correctness and simulation API."""
from datetime import datetime, timezone

import pytest

from app.observability.generator import (
    SCENARIOS,
    SERVICES,
    generate,
    transitive_dependents,
)
from tests.conftest import login

START = datetime(2026, 7, 7, 8, 0, 0, tzinfo=timezone.utc)


def metric_series(metrics, service, name):
    return [m["value"] for m in metrics if m["service"] == service and m["name"] == name]


class TestTopologyHelpers:
    def test_transitive_dependents_of_postgres(self):
        deps = transitive_dependents("postgres")
        # Everything that (directly or transitively) relies on postgres is impacted.
        for expected in ("order-service", "payment-service", "api-gateway", "frontend"):
            assert expected in deps
        assert "postgres" not in deps

    def test_dependents_of_payment_service(self):
        deps = transitive_dependents("payment-service")
        assert "order-service" in deps and "api-gateway" in deps and "frontend" in deps
        assert "redis" not in deps


class TestGenerator:
    def test_baseline_covers_all_services(self):
        logs, metrics = generate(None, start=START, duration_minutes=5, seed=42)
        assert {m["service"] for m in metrics} == set(SERVICES)
        # Datastores emit their specialised metrics, not HTTP metrics.
        assert metric_series(metrics, "postgres", "db_connections")
        assert not metric_series(metrics, "postgres", "http_error_rate")
        assert metric_series(metrics, "redis", "queue_depth")

    def test_deterministic_with_seed(self):
        a = generate("B", start=START, duration_minutes=5, seed=7)
        b = generate("B", start=START, duration_minutes=5, seed=7)
        # trace ids are unique per run; compare everything else
        strip = lambda logs: [{k: v for k, v in l.items() if k != "trace_id"} for l in logs]
        assert strip(a[0]) == strip(b[0]) and a[1] == b[1]

    def test_scenario_b_connection_exhaustion_shape(self):
        logs, metrics = generate("B", start=START, duration_minutes=20, seed=1)
        conns = metric_series(metrics, "postgres", "db_connections")
        assert conns[0] < 55 and max(conns[-5:]) > 90, "connections should ramp to pool limit"
        # downstream latency rises late
        lat = metric_series(metrics, "order-service", "request_latency_ms")
        assert sum(lat[-5:]) / 5 > 2 * (sum(lat[:5]) / 5)
        # error logs exist on postgres AND dependents, sharing one trace id
        err_logs = [l for l in logs if l["severity"] in ("error", "critical") and l.get("trace_id")]
        services_with_errors = {l["service"] for l in err_logs}
        assert "postgres" in services_with_errors
        assert services_with_errors & {"order-service", "payment-service", "api-gateway"}
        assert len({l["trace_id"] for l in err_logs}) == 1

    def test_scenario_d_hard_failure(self):
        _, metrics = generate("D", start=START, duration_minutes=10, seed=3)
        err = metric_series(metrics, "payment-service", "http_error_rate")
        assert max(err) > 60
        order_err = metric_series(metrics, "order-service", "http_error_rate")
        assert max(order_err) > 8

    def test_scenario_e_deployment_marker(self):
        logs, _ = generate("E", start=START, duration_minutes=10, seed=5)
        markers = [l for l in logs if l.get("metadata", {}).get("event") == "deployment"]
        assert len(markers) == 1 and markers[0]["service"] == "api-gateway"

    def test_scenario_c_memory_ramp(self):
        _, metrics = generate("C", start=START, duration_minutes=20, seed=9)
        mem = metric_series(metrics, "inventory-service", "memory_utilization")
        assert mem[0] < 65 and max(mem[-5:]) > 85

    def test_unknown_scenario_rejected(self):
        with pytest.raises(ValueError):
            generate("Z", start=START)


class TestSimulateAPI:
    def test_viewer_cannot_trigger(self, client):
        headers = login(client, "viewer", "viewer_dev_password")
        resp = client.post("/api/v1/simulate", json={"scenario": "A"}, headers=headers)
        assert resp.status_code == 403

    def test_operator_triggers_and_ingests(self, client):
        headers = login(client, "operator", "operator_dev_password")
        resp = client.post(
            "/api/v1/simulate",
            json={"scenario": "A", "duration_minutes": 3, "interval_seconds": 30, "seed": 11},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["metrics"]["accepted"] > 0
        assert body["logs"]["accepted"] > 0
        assert body["metrics"]["rejected"] == 0, "generator must produce valid records"

    def test_scenario_listing(self, client):
        headers = login(client, "viewer", "viewer_dev_password")
        resp = client.get("/api/v1/simulate/scenarios", headers=headers)
        keys = [s["key"] for s in resp.json()]
        assert keys == ["A", "B", "C", "D", "E"]

    def test_invalid_scenario_422(self, client):
        headers = login(client, "operator", "operator_dev_password")
        resp = client.post("/api/v1/simulate", json={"scenario": "Q"}, headers=headers)
        assert resp.status_code == 422
