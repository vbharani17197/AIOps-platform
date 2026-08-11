"""Phase 4 tests: detectors and the detection pipeline."""
import random
from datetime import datetime, timedelta, timezone

from app.anomaly_detection.detectors import EWMADetector, Point, RollingZScoreDetector
from app.anomaly_detection.runner import run_detection
from app.core.db import SessionLocal
from app.models.anomaly import Severity
from app.observability.generator import run_scenario
from tests.conftest import login

START = datetime(2026, 7, 6, 8, 0, 0, tzinfo=timezone.utc)


def series(values: list[float]) -> list[Point]:
    return [Point(START + timedelta(seconds=15 * i), v) for i, v in enumerate(values)]


def stable(n: int, mean: float = 50.0, noise: float = 1.5, seed: int = 1) -> list[float]:
    rng = random.Random(seed)
    return [rng.gauss(mean, noise) for _ in range(n)]


class TestZScoreDetector:
    def test_no_findings_on_stable_series(self):
        det = RollingZScoreDetector()
        assert det.detect(series(stable(60))) == []

    def test_spike_detected_with_explanation(self):
        values = stable(40) + [95.0]
        findings = RollingZScoreDetector().detect(series(values))
        assert len(findings) == 1
        f = findings[0]
        assert f.observed == 95.0
        assert f.expected_lower < 60 < 95
        assert f.score > 3
        assert f.severity in (Severity.HIGH, Severity.CRITICAL)
        assert "rolling mean" in f.explanation and "z-score" in f.explanation

    def test_drop_detected_too(self):
        values = stable(40) + [5.0]
        findings = RollingZScoreDetector().detect(series(values))
        assert len(findings) == 1 and findings[0].observed == 5.0

    def test_min_points_respected(self):
        values = stable(5) + [500.0]
        assert RollingZScoreDetector(min_points=10).detect(series(values)) == []

    def test_constant_series_small_wiggle_not_flagged(self):
        # min_std / relative floor guard: 50,50,...,50.4 must not be an anomaly
        values = [50.0] * 30 + [50.4]
        assert RollingZScoreDetector().detect(series(values)) == []


class TestEWMADetector:
    def test_no_findings_on_stable_series(self):
        assert EWMADetector().detect(series(stable(60, seed=2))) == []

    def test_catches_gradual_ramp(self):
        # 40 stable points then a ramp: EWMA should flag before the ramp peaks.
        values = stable(40, mean=40.0, seed=3) + [40 + 3.5 * i for i in range(1, 18)]
        findings = EWMADetector().detect(series(values))
        assert findings, "ramp should be detected"
        assert findings[0].observed < values[-1], "detection should fire before the peak"
        assert "EWMA" in findings[0].explanation

    def test_anomaly_does_not_poison_baseline(self):
        # A big spike followed by return to normal: the post-spike normal points
        # must NOT be flagged as anomalies (baseline dampening).
        values = stable(40, seed=4) + [200.0] + stable(10, seed=5)
        findings = EWMADetector().detect(series(values))
        flagged = {round(f.observed) for f in findings}
        assert 200 in flagged
        assert all(f.observed > 100 for f in findings), f"normal points flagged: {flagged}"


class TestDetectionPipeline:
    def test_scenario_b_produces_expected_anomalies(self):
        """Full path: synthetic scenario → metrics → detection → stored anomalies."""
        start = datetime.now(timezone.utc) - timedelta(minutes=40)
        with SessionLocal() as db:
            run_scenario(db, "B", duration_minutes=40, interval_seconds=15, seed=99)
            result = run_detection(db, start=start)
        assert result["new_anomalies"] > 0
        # rerun is idempotent
        with SessionLocal() as db:
            rerun = run_detection(db, start=start)
        assert rerun["new_anomalies"] == 0 and rerun["duplicates"] > 0

    def test_detected_anomalies_cover_root_cause_metric(self, client):
        headers = login(client, "viewer", "viewer_dev_password")
        resp = client.get(
            "/api/v1/anomalies",
            params={"service": "postgres", "metric": "db_connections", "limit": 5},
            headers=headers,
        )
        body = resp.json()
        assert body["total"] > 0, "scenario B must produce db_connections anomalies"
        item = body["items"][0]
        # deviation in either direction is anomalous (saturation breach going
        # up, or a sharp recovery drop after remediation)
        assert (item["observed_value"] > item["expected_upper"]
                or item["observed_value"] < item["expected_lower"])
        assert item["explanation"]

    def test_detect_endpoint_requires_operator(self, client):
        headers = login(client, "viewer", "viewer_dev_password")
        assert client.post("/api/v1/anomalies/detect", json={}, headers=headers).status_code == 403

    def test_severity_filter(self, client):
        headers = login(client, "viewer", "viewer_dev_password")
        resp = client.get("/api/v1/anomalies", params={"severity": "CRITICAL"}, headers=headers)
        assert resp.status_code == 200
        assert all(i["severity"] == "CRITICAL" for i in resp.json()["items"])


class TestSaturationDetector:
    def test_saturation_flags_pool_limit(self):
        from app.anomaly_detection.detectors import SaturationThresholdDetector
        det = SaturationThresholdDetector().for_metric("db_connections")
        findings = det.detect(series([50.0, 70.0, 88.0, 97.0]))
        assert [round(f.observed) for f in findings] == [88, 97]
        assert findings[0].severity == Severity.HIGH
        assert findings[1].severity == Severity.CRITICAL
        assert "saturation" in findings[0].explanation

    def test_unknown_metric_skipped(self):
        from app.anomaly_detection.detectors import SaturationThresholdDetector
        assert SaturationThresholdDetector().for_metric("request_latency_ms") is None
