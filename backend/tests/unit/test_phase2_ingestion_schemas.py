"""Phase 2 unit tests: ingestion schemas — validation, normalization, fingerprints."""
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.ingestion.schemas import LogEventIn, MetricPointIn

NOW = datetime(2026, 7, 7, 10, 0, 0, tzinfo=timezone.utc)


def valid_log(**overrides):
    base = {
        "timestamp": NOW,
        "service": "Payment-Service",
        "severity": "warn",
        "message": "connection pool nearing capacity",
    }
    base.update(overrides)
    return base


class TestLogSchema:
    def test_normalization(self):
        rec = LogEventIn.model_validate(valid_log()).canonical()
        assert rec["service"] == "payment-service"  # lowercased
        assert rec["severity"] == "WARNING"  # alias normalized
        assert rec["environment"] == "production"  # default
        assert rec["timestamp"].tzinfo is not None
        assert len(rec["fingerprint"]) == 64

    def test_naive_timestamp_becomes_utc(self):
        rec = LogEventIn.model_validate(valid_log(timestamp=datetime(2026, 7, 7, 10, 0))).canonical()
        assert rec["timestamp"].utcoffset().total_seconds() == 0

    def test_fingerprint_deterministic_and_distinct(self):
        a = LogEventIn.model_validate(valid_log()).canonical()
        b = LogEventIn.model_validate(valid_log()).canonical()
        c = LogEventIn.model_validate(valid_log(message="other message")).canonical()
        assert a["fingerprint"] == b["fingerprint"]
        assert a["fingerprint"] != c["fingerprint"]

    @pytest.mark.parametrize(
        "bad",
        [
            {"severity": "catastrophic"},
            {"message": ""},
            {"service": ""},
            {"environment": "mars"},
            {"message": "x" * 9000},
        ],
    )
    def test_invalid_rejected(self, bad):
        with pytest.raises(ValidationError):
            LogEventIn.model_validate(valid_log(**bad))

    def test_severity_alias_table(self):
        for alias, expected in [("fatal", "CRITICAL"), ("err", "ERROR"), ("trace", "DEBUG"), ("notice", "INFO")]:
            assert LogEventIn.model_validate(valid_log(severity=alias)).severity == expected


class TestMetricSchema:
    def test_normalization_and_fingerprint(self):
        rec = MetricPointIn.model_validate(
            {"timestamp": NOW, "name": "CPU_Utilization", "service": "API-Gateway", "value": 82.5}
        ).canonical()
        assert rec["name"] == "cpu_utilization"
        assert rec["service"] == "api-gateway"
        assert len(rec["fingerprint"]) == 64

    def test_labels_affect_fingerprint(self):
        base = {"timestamp": NOW, "name": "latency", "service": "s", "value": 1.0}
        a = MetricPointIn.model_validate({**base, "labels": {"route": "/a"}}).canonical()
        b = MetricPointIn.model_validate({**base, "labels": {"route": "/b"}}).canonical()
        assert a["fingerprint"] != b["fingerprint"]

    @pytest.mark.parametrize("bad_value", [float("nan"), float("inf"), float("-inf")])
    def test_non_finite_rejected(self, bad_value):
        with pytest.raises(ValidationError):
            MetricPointIn.model_validate(
                {"timestamp": NOW, "name": "m", "service": "s", "value": bad_value}
            )

    def test_too_many_labels_rejected(self):
        with pytest.raises(ValidationError):
            MetricPointIn.model_validate(
                {
                    "timestamp": NOW,
                    "name": "m",
                    "service": "s",
                    "value": 1.0,
                    "labels": {f"k{i}": "v" for i in range(40)},
                }
            )
