"""Phase 2 integration tests: ingestion → persistence → query APIs."""
import uuid
from datetime import datetime, timedelta, timezone

from tests.conftest import login

NOW = datetime(2026, 7, 7, 12, 0, 0, tzinfo=timezone.utc)


def unique_service() -> str:
    return f"itest-{uuid.uuid4().hex[:8]}"


class TestLogIngestion:
    def test_single_and_duplicate(self, client):
        svc = unique_service()
        rec = {
            "timestamp": NOW.isoformat(),
            "service": svc,
            "severity": "error",
            "message": "HTTP 500 from upstream",
            "trace_id": "trace-abc",
        }
        first = client.post("/api/v1/ingest/logs", json=rec)
        assert first.status_code == 200 and first.json()["accepted"] == 1
        again = client.post("/api/v1/ingest/logs", json=rec)
        body = again.json()
        assert body["accepted"] == 0 and body["duplicates"] == 1

    def test_batch_partial_rejection(self, client):
        svc = unique_service()
        batch = [
            {"timestamp": NOW.isoformat(), "service": svc, "severity": "info", "message": "ok-1"},
            {"timestamp": NOW.isoformat(), "service": svc, "severity": "nonsense", "message": "bad"},
            {"timestamp": NOW.isoformat(), "service": svc, "severity": "warn", "message": "ok-2"},
        ]
        resp = client.post("/api/v1/ingest/logs", json=batch)
        body = resp.json()
        assert body["accepted"] == 2 and body["rejected"] == 1
        assert body["errors"][0]["index"] == 1
        assert "severity" in body["errors"][0]["reasons"][0]

    def test_intra_batch_duplicates_collapsed(self, client):
        svc = unique_service()
        rec = {"timestamp": NOW.isoformat(), "service": svc, "severity": "info", "message": "same"}
        resp = client.post("/api/v1/ingest/logs", json=[rec, rec, rec])
        body = resp.json()
        assert body["accepted"] == 1 and body["duplicates"] == 2

    def test_oversized_batch_rejected(self, client):
        rec = {"timestamp": NOW.isoformat(), "service": "s", "severity": "info", "message": "m"}
        resp = client.post("/api/v1/ingest/logs", json=[rec] * 1001)
        assert resp.status_code == 413

    def test_malformed_payload_rejected(self, client):
        assert client.post("/api/v1/ingest/logs", json="not an object").status_code == 422
        assert client.post("/api/v1/ingest/logs", json=[1, 2, 3]).status_code == 422
        assert client.post("/api/v1/ingest/logs", json=[]).status_code == 422


class TestMetricIngestion:
    def test_batch_and_duplicates(self, client):
        svc = unique_service()
        batch = [
            {
                "timestamp": (NOW + timedelta(seconds=i * 15)).isoformat(),
                "name": "cpu_utilization",
                "service": svc,
                "value": 40.0 + i,
            }
            for i in range(5)
        ]
        resp = client.post("/api/v1/ingest/metrics", json=batch)
        assert resp.json()["accepted"] == 5
        resp2 = client.post("/api/v1/ingest/metrics", json=batch)
        assert resp2.json()["accepted"] == 0 and resp2.json()["duplicates"] == 5


class TestQueryAPIs:
    def test_query_requires_auth(self, client):
        assert client.get("/api/v1/logs").status_code == 401
        assert client.get("/api/v1/metrics").status_code == 401

    def test_log_filters_and_search(self, client):
        svc = unique_service()
        other = unique_service()
        headers = login(client, "viewer", "viewer_dev_password")
        batch = [
            {"timestamp": NOW.isoformat(), "service": svc, "severity": "error",
             "message": "database connection refused"},
            {"timestamp": (NOW + timedelta(minutes=1)).isoformat(), "service": svc,
             "severity": "info", "message": "request completed"},
            {"timestamp": (NOW + timedelta(minutes=2)).isoformat(), "service": other,
             "severity": "error", "message": "database connection refused"},
        ]
        assert client.post("/api/v1/ingest/logs", json=batch).json()["accepted"] == 3

        resp = client.get("/api/v1/logs", params={"service": svc}, headers=headers)
        assert resp.json()["total"] == 2

        resp = client.get(
            "/api/v1/logs", params={"service": svc, "severity": "ERROR"}, headers=headers
        )
        body = resp.json()
        assert body["total"] == 1 and body["items"][0]["message"] == "database connection refused"

        resp = client.get("/api/v1/logs", params={"service": svc, "q": "connection"}, headers=headers)
        assert resp.json()["total"] == 1

        resp = client.get(
            "/api/v1/logs",
            params={"service": svc, "start": (NOW + timedelta(seconds=30)).isoformat()},
            headers=headers,
        )
        assert resp.json()["total"] == 1

    def test_metric_time_range_and_order(self, client):
        svc = unique_service()
        headers = login(client, "viewer", "viewer_dev_password")
        batch = [
            {"timestamp": (NOW + timedelta(minutes=i)).isoformat(), "name": "latency_ms",
             "service": svc, "value": float(i)}
            for i in range(4)
        ]
        client.post("/api/v1/ingest/metrics", json=batch)
        resp = client.get(
            "/api/v1/metrics",
            params={"service": svc, "name": "latency_ms", "order": "asc"},
            headers=headers,
        )
        values = [item["value"] for item in resp.json()["items"]]
        assert values == [0.0, 1.0, 2.0, 3.0]
