"""Synthetic observability data generator (Phase 3).

Simulates the demo topology's nine services producing baseline telemetry, and
overlays configurable incident scenarios (A–E from the requirements). Effects
propagate to dependent services using the same dependency edges the platform
seeds into its topology, so later correlation phases have realistic causal
structure to discover.

The generator emits plain dicts in the ingestion API shape and persists them
through the normal ingestion service — synthetic data takes the same
validated path as real data.
"""
import random
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from sqlalchemy.orm import Session

from app.ingestion.service import ingest_logs, ingest_metrics
from app.services.seed import DEMO_EDGES, DEMO_SERVICES

SERVICES = [name for name, _, _ in DEMO_SERVICES]

# Reverse adjacency: who is impacted when a service degrades.
# DEMO_EDGES holds (service, depends_on); dependents of X are services with an
# edge pointing at X.
DEPENDENTS: dict[str, list[str]] = {}
for _svc, _dep in DEMO_EDGES:
    DEPENDENTS.setdefault(_dep, []).append(_svc)


def transitive_dependents(root: str) -> list[str]:
    """All services upstream of `root` in impact order (BFS)."""
    seen: list[str] = []
    frontier = [root]
    while frontier:
        nxt: list[str] = []
        for node in frontier:
            for dep in DEPENDENTS.get(node, []):
                if dep not in seen and dep != root:
                    seen.append(dep)
                    nxt.append(dep)
        frontier = nxt
    return seen


# ---------------------------------------------------------------------------
# Baseline behavior
# ---------------------------------------------------------------------------

# metric -> (mean, stddev). Applied to every service unless overridden.
DEFAULT_BASELINES: dict[str, tuple[float, float]] = {
    "cpu_utilization": (35.0, 4.0),
    "memory_utilization": (55.0, 3.0),
    "request_latency_ms": (120.0, 15.0),
    "request_rate": (50.0, 6.0),
    "http_error_rate": (0.5, 0.25),
}

SERVICE_BASELINES: dict[str, dict[str, tuple[float, float]]] = {
    "postgres": {
        "cpu_utilization": (30.0, 4.0),
        "memory_utilization": (60.0, 3.0),
        "db_connections": (40.0, 4.0),
        "query_latency_ms": (8.0, 2.0),
    },
    "redis": {
        "cpu_utilization": (15.0, 3.0),
        "memory_utilization": (40.0, 3.0),
        "queue_depth": (10.0, 3.0),
    },
}

BASELINE_LOG_TEMPLATES = [
    ("INFO", "request completed route={route} status=200 duration_ms={dur}"),
    ("INFO", "health check passed"),
    ("DEBUG", "cache lookup key=session:{sid} hit=true"),
]


@dataclass
class Effect:
    """Time-dependent modification of one metric on one service.

    `curve(progress)` maps scenario progress [0,1] to intensity [0,1].
    add/mul are applied at full intensity and scaled by the curve.
    """

    service: str
    metric: str
    add: float = 0.0
    mul: float = 1.0
    curve: Callable[[float], float] = lambda p: p

    def apply(self, value: float, progress: float) -> float:
        k = max(0.0, min(1.0, self.curve(progress)))
        return value * (1 + (self.mul - 1) * k) + self.add * k


@dataclass
class LogBurst:
    """Scenario log emission: fires when progress >= start, with per-tick probability."""

    service: str
    severity: str
    message: str
    start: float = 0.3
    probability: float = 0.6
    share_trace: bool = True


@dataclass
class Scenario:
    key: str
    name: str
    description: str
    target: str
    effects: list[Effect] = field(default_factory=list)
    logs: list[LogBurst] = field(default_factory=list)
    deployment_marker: bool = False


def _ramp(p: float) -> float:
    return p


def _late(p: float) -> float:  # kicks in during the second half
    return max(0.0, (p - 0.5) * 2)


def _step(p: float) -> float:  # near-immediate failure
    return 1.0 if p > 0.05 else 0.0


def _build_scenarios() -> dict[str, Scenario]:
    scenarios: dict[str, Scenario] = {}

    # --- Scenario A: CPU saturation on order-service ---
    a = Scenario(
        key="A",
        name="CPU Saturation",
        description="order-service CPU climbs to saturation; latency and timeouts follow; "
        "upstream services degrade.",
        target="order-service",
        effects=[
            Effect("order-service", "cpu_utilization", add=58, curve=_ramp),
            Effect("order-service", "request_latency_ms", mul=4.0, curve=_late),
            Effect("order-service", "http_error_rate", add=12, curve=_late),
        ],
        logs=[
            LogBurst("order-service", "warning", "CPU usage above 85% threshold", start=0.4),
            LogBurst("order-service", "error", "request timed out after 5000ms handler=create_order", start=0.55),
            LogBurst("order-service", "error", "worker pool saturated, queuing requests", start=0.6),
        ],
    )
    for up in transitive_dependents("order-service"):
        a.effects.append(Effect(up, "request_latency_ms", mul=2.0, curve=_late))
        a.effects.append(Effect(up, "http_error_rate", add=5, curve=_late))
        a.logs.append(LogBurst(up, "error", "upstream timeout calling order-service", start=0.65, probability=0.4))
    scenarios["A"] = a

    # --- Scenario B: Database connection exhaustion ---
    b = Scenario(
        key="B",
        name="Database Connection Exhaustion",
        description="postgres connection usage climbs to the pool limit; query latency rises; "
        "API latency and HTTP 5xx follow across dependent services.",
        target="postgres",
        effects=[
            Effect("postgres", "db_connections", add=60, curve=_ramp),  # 40 -> ~100 (pool max)
            Effect("postgres", "query_latency_ms", mul=12.0, curve=_late),
            Effect("postgres", "cpu_utilization", add=25, curve=_ramp),
        ],
        logs=[
            LogBurst("postgres", "warning", "connection count approaching max_connections=100", start=0.35),
            LogBurst("postgres", "error", "FATAL: remaining connection slots are reserved", start=0.6),
        ],
    )
    for up in transitive_dependents("postgres"):
        b.effects.append(Effect(up, "request_latency_ms", mul=3.5, curve=_late))
        b.effects.append(Effect(up, "http_error_rate", add=9, curve=_late))
        b.logs.append(LogBurst(up, "error", "could not obtain connection from pool within 3000ms", start=0.55, probability=0.5))
        b.logs.append(LogBurst(up, "error", "HTTP 500 database unavailable", start=0.65, probability=0.5))
    scenarios["B"] = b

    # --- Scenario C: Memory leak on inventory-service ---
    c = Scenario(
        key="C",
        name="Memory Leak",
        description="inventory-service memory grows steadily; GC pressure degrades performance; "
        "service becomes unstable.",
        target="inventory-service",
        effects=[
            Effect("inventory-service", "memory_utilization", add=38, curve=_ramp),  # 55 -> ~93
            Effect("inventory-service", "request_latency_ms", mul=3.0, curve=_late),
            Effect("inventory-service", "http_error_rate", add=6, curve=lambda p: max(0.0, (p - 0.7) * 3.3)),
        ],
        logs=[
            LogBurst("inventory-service", "warning", "GC pause exceeded 400ms, heap 88% utilised", start=0.5),
            LogBurst("inventory-service", "error", "OutOfMemoryError in stock reconciliation worker", start=0.8, probability=0.5),
            LogBurst("order-service", "warning", "slow response from inventory-service (>2s)", start=0.7, probability=0.4),
        ],
    )
    scenarios["C"] = c

    # --- Scenario D: Downstream service failure (payment-service) ---
    d = Scenario(
        key="D",
        name="Downstream Service Failure",
        description="payment-service fails hard; order-service errors surge; api-gateway alerts.",
        target="payment-service",
        effects=[
            Effect("payment-service", "http_error_rate", add=75, curve=_step),
            Effect("payment-service", "request_latency_ms", mul=6.0, curve=_step),
            Effect("payment-service", "request_rate", mul=0.3, curve=_step),
        ],
        logs=[
            LogBurst("payment-service", "critical", "payment processor unreachable: connect ECONNREFUSED", start=0.05, probability=0.8),
            LogBurst("payment-service", "error", "circuit breaker OPEN for processor gateway", start=0.1, probability=0.7),
        ],
    )
    for up in transitive_dependents("payment-service"):
        d.effects.append(Effect(up, "http_error_rate", add=15, curve=lambda p: max(0.0, (p - 0.1) * 1.1)))
        d.effects.append(Effect(up, "request_latency_ms", mul=2.5, curve=lambda p: max(0.0, (p - 0.1) * 1.1)))
        d.logs.append(LogBurst(up, "error", "payment-service call failed with 503", start=0.12, probability=0.6))
    scenarios["D"] = d

    # --- Scenario E: Deployment regression on api-gateway ---
    e = Scenario(
        key="E",
        name="Deployment Regression",
        description="a new api-gateway deployment introduces an error-rate and latency regression "
        "visible to customers.",
        target="api-gateway",
        deployment_marker=True,
        effects=[
            Effect("api-gateway", "http_error_rate", add=16, curve=lambda p: 0.0 if p < 0.15 else 1.0),
            Effect("api-gateway", "request_latency_ms", mul=2.2, curve=lambda p: 0.0 if p < 0.15 else 1.0),
        ],
        logs=[
            LogBurst("api-gateway", "error", "unhandled exception in request middleware: NullPointerException", start=0.18, probability=0.7),
            LogBurst("api-gateway", "error", "HTTP 500 returned to client route=/checkout", start=0.2, probability=0.7),
            LogBurst("frontend", "error", "API request failed status=500 endpoint=/checkout", start=0.25, probability=0.5),
        ],
    )
    scenarios["E"] = e
    return scenarios


SCENARIOS: dict[str, Scenario] = _build_scenarios()


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------


def generate(
    scenario_key: str | None,
    start: datetime | None = None,
    duration_minutes: int = 20,
    interval_seconds: int = 15,
    environment: str = "production",
    seed: int | None = None,
) -> tuple[list[dict], list[dict]]:
    """Produce (logs, metrics) dicts in ingestion-API shape.

    scenario_key None => pure baseline traffic.
    """
    if scenario_key is not None and scenario_key not in SCENARIOS:
        raise ValueError(f"unknown scenario '{scenario_key}'; choose one of {sorted(SCENARIOS)}")
    scenario = SCENARIOS.get(scenario_key) if scenario_key else None
    rng = random.Random(seed)
    start = start or (datetime.now(timezone.utc) - timedelta(minutes=duration_minutes))
    ticks = max(1, int(duration_minutes * 60 / interval_seconds))

    # One trace id shared by scenario log bursts so correlation has a signal.
    incident_trace = f"trace-{uuid.uuid4().hex[:12]}"

    logs: list[dict] = []
    metrics: list[dict] = []

    if scenario and scenario.deployment_marker:
        logs.append(
            {
                "timestamp": (start + timedelta(seconds=interval_seconds)).isoformat(),
                "service": scenario.target,
                "environment": environment,
                "severity": "info",
                "message": f"deployment completed version=2.14.0 service={scenario.target}",
                "metadata": {"event": "deployment", "version": "2.14.0"},
            }
        )

    effects_by_service_metric: dict[tuple[str, str], list[Effect]] = {}
    if scenario:
        for eff in scenario.effects:
            effects_by_service_metric.setdefault((eff.service, eff.metric), []).append(eff)

    for tick in range(ticks):
        ts = start + timedelta(seconds=tick * interval_seconds)
        progress = tick / max(1, ticks - 1)

        for svc in SERVICES:
            baselines = {**DEFAULT_BASELINES, **SERVICE_BASELINES.get(svc, {})}
            if svc in SERVICE_BASELINES and svc in ("postgres", "redis"):
                # Datastores don't serve HTTP; drop request-shaped metrics.
                baselines.pop("request_latency_ms", None)
                baselines.pop("request_rate", None)
                baselines.pop("http_error_rate", None)

            for metric, (mean, std) in baselines.items():
                value = rng.gauss(mean, std)
                for eff in effects_by_service_metric.get((svc, metric), []):
                    value = eff.apply(value, progress)
                # Physical bounds
                if metric.endswith("_utilization") or metric == "http_error_rate":
                    value = max(0.0, min(100.0, value))
                elif metric == "db_connections":
                    value = max(0.0, min(100.0, value))  # pool max 100
                else:
                    value = max(0.0, value)
                metrics.append(
                    {
                        "timestamp": ts.isoformat(),
                        "name": metric,
                        "service": svc,
                        "environment": environment,
                        "value": round(value, 2),
                    }
                )

            # Sparse baseline logs (~1 per service per 4 ticks)
            if rng.random() < 0.25:
                sev, template = rng.choice(BASELINE_LOG_TEMPLATES)
                logs.append(
                    {
                        "timestamp": ts.isoformat(),
                        "service": svc,
                        "environment": environment,
                        "severity": sev,
                        "message": template.format(
                            route=rng.choice(["/orders", "/items", "/auth", "/pay"]),
                            dur=int(rng.gauss(120, 20)),
                            sid=rng.randrange(10_000),
                        ),
                    }
                )

        # Scenario log bursts
        if scenario:
            for burst in scenario.logs:
                if progress >= burst.start and rng.random() < burst.probability:
                    logs.append(
                        {
                            "timestamp": ts.isoformat(),
                            "service": burst.service,
                            "environment": environment,
                            "severity": burst.severity,
                            "message": f"{burst.message} (tick={tick})",
                            "trace_id": incident_trace if burst.share_trace else None,
                            "correlation_id": f"scenario-{scenario.key}",
                            "metadata": {"synthetic": True, "scenario": scenario.key},
                        }
                    )

    return logs, metrics


def run_scenario(
    db: Session,
    scenario_key: str | None,
    duration_minutes: int = 20,
    interval_seconds: int = 15,
    environment: str = "production",
    seed: int | None = None,
) -> dict:
    """Generate and ingest through the standard validated ingestion path."""
    logs, metrics = generate(
        scenario_key,
        duration_minutes=duration_minutes,
        interval_seconds=interval_seconds,
        environment=environment,
        seed=seed,
    )
    log_result = ingest_logs(db, logs)
    metric_result = ingest_metrics(db, metrics)
    return {
        "scenario": scenario_key or "baseline",
        "duration_minutes": duration_minutes,
        "interval_seconds": interval_seconds,
        "logs": log_result.model_dump(),
        "metrics": metric_result.model_dump(),
    }


if __name__ == "__main__":
    import argparse
    import json

    from app.core.db import SessionLocal
    from app.core.logging import configure_logging

    parser = argparse.ArgumentParser(description="Synthetic telemetry generator")
    parser.add_argument("--scenario", choices=sorted(SCENARIOS) + ["baseline"], default="baseline")
    parser.add_argument("--minutes", type=int, default=20)
    parser.add_argument("--interval", type=int, default=15)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--list", action="store_true", help="list scenarios and exit")
    parser.add_argument("--environment", default="production", help="target environment tag")
    parser.add_argument("--run-pipeline", action="store_true",
                        help="after generating, run detect→alert→correlate")
    args = parser.parse_args()

    configure_logging()
    if args.list:
        for key, sc in sorted(SCENARIOS.items()):
            print(f"{key}: {sc.name} — {sc.description}")
        raise SystemExit(0)

    key = None if args.scenario == "baseline" else args.scenario
    with SessionLocal() as session:
        outcome = run_scenario(session, key, args.minutes, args.interval,
                               environment=args.environment, seed=args.seed)
        result = {"generation": outcome}
        if args.run_pipeline:
            from datetime import datetime, timedelta, timezone
            from app.anomaly_detection.runner import run_detection
            from app.alerting.engine import run_alerting
            from app.correlation.engine import run_correlation
            start = datetime.now(timezone.utc) - timedelta(minutes=args.minutes + 5)
            result["detection"] = run_detection(session, start=start)
            result["alerting"] = run_alerting(session, start=start, environment=args.environment)
            result["correlation"] = run_correlation(session, start=start, environment=args.environment)
    print(json.dumps(result, indent=2, default=str))
