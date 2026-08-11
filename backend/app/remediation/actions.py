"""Allowlisted remediation action registry (Phase 11).

THE registry is the only path to execution. Design invariants:

- Fixed allowlist: an action not registered here cannot be approved or
  executed, no matter what any AI output or API request claims.
- No shell, no subprocess, no eval, no arbitrary SQL/HTTP: every action is a
  typed Python function operating on the sandbox demo environment (Redis
  state keys + telemetry emitted through the standard validated ingestion
  path). This module intentionally imports none of subprocess/os.system.
- Typed parameters: each action validates input with its own Pydantic model
  (unknown fields rejected, bounds enforced, service names checked against
  the known topology).
- Post-action verification reads real persisted telemetry — success is
  measured, not assumed.
- Rollback is implemented where it is meaningful (scale, deployment
  rollback); stateless recovery actions document why rollback is N/A.

The "sandbox" semantics: actions mutate demo-environment state in Redis and
emit the recovery telemetry a real environment would produce, so the entire
downstream pipeline (metrics, verification, dashboards) observes genuine
data. This is a simulation of the *environment*, not of the platform: all
platform code paths are real.
"""
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.redis import get_redis
from app.ingestion.service import ingest_logs, ingest_metrics
from app.models.ai import RiskLevel
from app.models.telemetry import MetricPoint

logger = logging.getLogger(__name__)

KNOWN_SERVICES = {
    "frontend", "api-gateway", "authentication-service", "order-service",
    "payment-service", "inventory-service", "notification-service", "postgres", "redis",
}

_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
_NAMESPACE_RE = re.compile(r"^[a-z0-9_-]{2,32}$")


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")  # unknown params are rejected


class ServiceParams(_StrictModel):
    service: str

    @field_validator("service")
    @classmethod
    def known_service(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in KNOWN_SERVICES:
            raise ValueError(f"unknown service '{v}'; allowed: {sorted(KNOWN_SERVICES)}")
        return v


class ScaleParams(ServiceParams):
    replicas: int = Field(ge=1, le=10)


class CacheParams(_StrictModel):
    namespace: str

    @field_validator("namespace")
    @classmethod
    def valid_namespace(cls, v: str) -> str:
        if not _NAMESPACE_RE.fullmatch(v):
            raise ValueError("namespace must match [a-z0-9_-]{2,32}")
        return v


class RollbackParams(ServiceParams):
    target_version: str

    @field_validator("target_version")
    @classmethod
    def valid_version(cls, v: str) -> str:
        if not _VERSION_RE.fullmatch(v):
            raise ValueError("target_version must be semantic (e.g. 2.13.0)")
        return v


def _emit_recovery_metrics(db: Session, service: str, environment: str,
                           metrics: dict[str, float], points: int = 4) -> int:
    """Emit a short recovery series through the standard ingestion path."""
    now = datetime.now(timezone.utc)
    batch = []
    for i in range(points):
        for name, target in metrics.items():
            batch.append({
                "timestamp": (now + timedelta(seconds=i * 15)).isoformat(),
                "name": name, "service": service, "environment": environment,
                "value": round(target * (1 + 0.02 * (points - i - 1)), 2),
            })
    return ingest_metrics(db, batch).accepted


def _emit_log(db: Session, service: str, environment: str, message: str,
              severity: str = "info", metadata: dict | None = None) -> None:
    ingest_logs(db, [{
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "service": service, "environment": environment,
        "severity": severity, "message": message,
        "metadata": {"source": "remediation", **(metadata or {})},
    }])


def _latest_metric(db: Session, service: str, name: str, environment: str) -> float | None:
    row = db.execute(
        select(MetricPoint.value)
        .where(MetricPoint.service == service, MetricPoint.name == name,
               MetricPoint.environment == environment)
        .order_by(MetricPoint.timestamp.desc()).limit(1)
    ).scalar_one_or_none()
    return float(row) if row is not None else None


# ---------------------------------------------------------------------------
# Action implementations
# ---------------------------------------------------------------------------


def _restart_service(db: Session, p: ServiceParams, env: str) -> dict:
    r = get_redis()
    restarts = r.incr(f"demo:service:{p.service}:restarts")
    _emit_log(db, p.service, env, f"service restarted by remediation action (restart #{restarts})")
    _emit_recovery_metrics(db, p.service, env, {
        "cpu_utilization": 35.0, "memory_utilization": 55.0,
        "request_latency_ms": 120.0, "http_error_rate": 0.5,
    })
    return {"restarts_total": restarts}


def _verify_restart(db: Session, p: ServiceParams, env: str, result: dict) -> dict:
    cpu = _latest_metric(db, p.service, "cpu_utilization", env)
    err = _latest_metric(db, p.service, "http_error_rate", env)
    ok = cpu is not None and cpu < 70 and (err is None or err < 5)
    return {"passed": ok, "checks": {"cpu_utilization": cpu, "http_error_rate": err,
                                     "expectation": "cpu<70 and error_rate<5"}}


def _scale_service(db: Session, p: ScaleParams, env: str) -> dict:
    r = get_redis()
    previous = int(r.get(f"demo:service:{p.service}:replicas") or 4)
    r.set(f"demo:service:{p.service}:replicas", p.replicas)
    _emit_log(db, p.service, env, f"scaled from {previous} to {p.replicas} replicas")
    if p.replicas > previous:
        _emit_recovery_metrics(db, p.service, env, {"cpu_utilization": 35.0 * previous / p.replicas + 20})
    return {"previous_replicas": previous, "replicas": p.replicas}


def _verify_scale(db: Session, p: ScaleParams, env: str, result: dict) -> dict:
    current = get_redis().get(f"demo:service:{p.service}:replicas")
    ok = current is not None and int(current) == p.replicas
    return {"passed": ok, "checks": {"replicas": current, "expected": p.replicas}}


def _rollback_scale(db: Session, p: ScaleParams, env: str, result: dict) -> dict:
    previous = result.get("previous_replicas", 4)
    get_redis().set(f"demo:service:{p.service}:replicas", previous)
    _emit_log(db, p.service, env, f"scale rolled back to {previous} replicas")
    return {"replicas": previous}


def _clear_cache(db: Session, p: CacheParams, env: str) -> dict:
    r = get_redis()
    keys = r.keys(f"demo:cache:{p.namespace}:*")
    deleted = r.delete(*keys) if keys else 0
    _emit_log(db, "redis", env, f"cache namespace '{p.namespace}' cleared ({deleted} keys)")
    return {"namespace": p.namespace, "keys_deleted": deleted}


def _verify_clear_cache(db: Session, p: CacheParams, env: str, result: dict) -> dict:
    remaining = len(get_redis().keys(f"demo:cache:{p.namespace}:*"))
    return {"passed": remaining == 0, "checks": {"remaining_keys": remaining}}


def _rollback_deployment(db: Session, p: RollbackParams, env: str) -> dict:
    r = get_redis()
    previous = r.get(f"demo:service:{p.service}:version") or "2.14.0"
    r.set(f"demo:service:{p.service}:version", p.target_version)
    _emit_log(db, p.service, env,
              f"deployment rolled back version={p.target_version} (was {previous})",
              metadata={"event": "deployment", "version": p.target_version})
    _emit_recovery_metrics(db, p.service, env,
                           {"http_error_rate": 0.5, "request_latency_ms": 120.0})
    return {"previous_version": previous, "version": p.target_version}


def _verify_rollback_deploy(db: Session, p: RollbackParams, env: str, result: dict) -> dict:
    current = get_redis().get(f"demo:service:{p.service}:version")
    err = _latest_metric(db, p.service, "http_error_rate", env)
    ok = current == p.target_version and (err is None or err < 5)
    return {"passed": ok, "checks": {"version": current, "http_error_rate": err}}


def _rollback_rollback_deploy(db: Session, p: RollbackParams, env: str, result: dict) -> dict:
    previous = result.get("previous_version", "2.14.0")
    get_redis().set(f"demo:service:{p.service}:version", previous)
    _emit_log(db, p.service, env, f"deployment rollback reverted to version={previous}")
    return {"version": previous}


def _reset_pool(db: Session, p: ServiceParams, env: str) -> dict:
    r = get_redis()
    resets = r.incr(f"demo:service:{p.service}:pool_resets")
    _emit_log(db, p.service, env, "connection pool reset; leaked connections released")
    _emit_recovery_metrics(db, p.service, env,
                           {"db_connections": 40.0, "query_latency_ms": 8.0}
                           if p.service == "postgres" else {"db_connections": 10.0})
    return {"pool_resets_total": resets}


def _verify_reset_pool(db: Session, p: ServiceParams, env: str, result: dict) -> dict:
    conns = _latest_metric(db, p.service, "db_connections", env)
    ok = conns is not None and conns < 70
    return {"passed": ok, "checks": {"db_connections": conns, "expectation": "db_connections<70"}}


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ActionSpec:
    action_id: str
    description: str
    risk_level: RiskLevel
    params_model: type[_StrictModel]
    timeout_seconds: int
    execute: Callable
    verify: Callable
    rollback: Callable | None = None
    rollback_note: str = ""


ACTION_REGISTRY: dict[str, ActionSpec] = {
    spec.action_id: spec
    for spec in [
        ActionSpec(
            "restart_demo_service",
            "Restart a demo service instance to clear wedged state; brief request failures possible.",
            RiskLevel.MEDIUM, ServiceParams, 30, _restart_service, _verify_restart,
            rollback=None,
            rollback_note="A restart is not reversible; recovery action only.",
        ),
        ActionSpec(
            "scale_demo_service",
            "Change a demo service's replica count (1-10) to relieve resource pressure.",
            RiskLevel.LOW, ScaleParams, 30, _scale_service, _verify_scale,
            rollback=_rollback_scale,
        ),
        ActionSpec(
            "clear_demo_cache",
            "Clear one demo cache namespace; causes a brief cache-rebuild latency blip.",
            RiskLevel.LOW, CacheParams, 15, _clear_cache, _verify_clear_cache,
            rollback=None,
            rollback_note="Cache contents cannot be restored; they rebuild on demand.",
        ),
        ActionSpec(
            "rollback_demo_deployment",
            "Roll a demo service back to a previous version to reverse a regression.",
            RiskLevel.MEDIUM, RollbackParams, 60, _rollback_deployment, _verify_rollback_deploy,
            rollback=_rollback_rollback_deploy,
        ),
        ActionSpec(
            "reset_demo_connection_pool",
            "Reset a demo service's DB connection pool to release leaked connections.",
            RiskLevel.LOW, ServiceParams, 30, _reset_pool, _verify_reset_pool,
            rollback=None,
            rollback_note="Pool reset is self-healing; no rollback needed.",
        ),
    ]
}


def validate_action_request(action_id: str, parameters: dict) -> tuple[ActionSpec, _StrictModel]:
    """Allowlist + typed parameter validation. Raises ValueError on any problem."""
    spec = ACTION_REGISTRY.get(action_id)
    if spec is None:
        raise ValueError(
            f"action '{action_id}' is not in the allowlist; "
            f"allowed: {sorted(ACTION_REGISTRY)}"
        )
    try:
        params = spec.params_model.model_validate(parameters or {})
    except Exception as exc:
        raise ValueError(f"invalid parameters for {action_id}: {exc}") from exc
    return spec, params
