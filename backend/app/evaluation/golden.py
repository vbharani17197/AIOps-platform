"""Golden dataset for offline evaluation (Phase 13).

Each entry pins the deterministic expectations for one scenario run so the
evaluator can score the pipeline against ground truth. Expectations are
expressed as categories/sets rather than exact counts, because detector and
correlation thresholds may evolve; the dataset checks *correctness of
behaviour*, not brittle magnitudes.
"""
from dataclasses import dataclass, field


@dataclass
class GoldenCase:
    scenario: str
    seed: int
    description: str
    # Anomaly detection: (service, metric) pairs that MUST show anomalies.
    expected_anomaly_signals: set[tuple[str, str]]
    # Correlation: the incident must involve at least these services and origin.
    expected_origin: str
    expected_min_services: int
    expected_services_include: set[str]
    # Retrieval: refs that SHOULD appear in top-K for an incident-derived query.
    expected_runbooks: set[str]
    expected_incidents: set[str]
    # RCA: substrings, any of which should appear in the top hypothesis.
    expected_root_cause_terms: set[str] = field(default_factory=set)
    # Remediation: at least one recommendation should reference these terms.
    expected_remediation_terms: set[str] = field(default_factory=set)


GOLDEN_DATASET: list[GoldenCase] = [
    GoldenCase(
        scenario="B",
        seed=4201,
        description="Database connection exhaustion",
        expected_anomaly_signals={
            ("postgres", "db_connections"),
            ("order-service", "request_latency_ms"),
        },
        expected_origin="postgres",
        expected_min_services=3,
        expected_services_include={"postgres", "order-service"},
        expected_runbooks={"RB-DB-002"},
        expected_incidents={"INC-HIST-001"},
        expected_root_cause_terms={"postgres", "connection"},
        expected_remediation_terms={"pool", "connection", "reset", "restart"},
    ),
    GoldenCase(
        scenario="A",
        seed=4202,
        description="CPU saturation on order-service",
        expected_anomaly_signals={
            ("order-service", "cpu_utilization"),
            ("order-service", "request_latency_ms"),
        },
        expected_origin="order-service",
        expected_min_services=2,
        expected_services_include={"order-service"},
        # CPU saturation manifests as latency and errors downstream, so the
        # CPU runbook and the latency/5xx runbooks are all legitimately
        # relevant. Any in the top results is a correct retrieval.
        expected_runbooks={"RB-CPU-001", "RB-LAT-005", "RB-5XX-004"},
        expected_incidents={"INC-HIST-002"},
        expected_root_cause_terms={"order-service", "cpu"},
        expected_remediation_terms={"scale", "restart", "cpu"},
    ),
    GoldenCase(
        scenario="D",
        seed=4203,
        description="Payment-service downstream failure",
        expected_anomaly_signals={
            ("payment-service", "http_error_rate"),
        },
        expected_origin="payment-service",
        expected_min_services=2,
        expected_services_include={"payment-service"},
        # A payment-service hard failure legitimately surfaces several relevant
        # runbooks (dependency-failure, 5xx troubleshooting, latency). Any of
        # these in the top results is a correct retrieval — relevance judgments
        # are a set, not a single canonical answer.
        expected_runbooks={"RB-DEP-006", "RB-5XX-004", "RB-LAT-005"},
        expected_incidents={"INC-HIST-004"},
        expected_root_cause_terms={"payment-service", "dependency", "failure"},
        expected_remediation_terms={"restart", "failover", "degraded"},
    ),
]
