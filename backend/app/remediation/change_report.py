"""Structured change report for an executed remediation (Phase 16).

Produces the human-readable "what changed" artifact the operator asked for:
the action taken, the concrete before/after metric values (the delta), and a
checklist of the recommendation's validation steps marked pass/fail based on
the post-action verification. This is the honest alternative to a screenshot —
an infrastructure action (a pool reset, a restart) has no UI to capture, so
the meaningful evidence is the measured recovery, not a picture.
"""
from __future__ import annotations

from app.remediation.actions import ACTION_REGISTRY


def build_change_report(execution, recommendation) -> dict:
    """Assemble the report from an execution's result + verification.

    Verification checks look like:
        {"passed": true, "checks": {"db_connections": 40.0,
                                    "expectation": "db_connections<70"}}
    and the action's execute() returns before/after style values (e.g.
    previous_replicas / replicas). We normalise both into a `changes` list of
    {metric, before, after, delta} plus a validation checklist.
    """
    result = execution.result or {}
    verification = execution.verification or {}
    checks = verification.get("checks", {})

    changes: list[dict] = []

    # 1. Explicit before/after pairs returned by scale/rollback actions.
    _pair(changes, "replicas", result.get("previous_replicas"), result.get("replicas"))
    _pair(changes, "version", result.get("previous_version"), result.get("version"))

    # 2. Numeric verification checks are the measured post-action state.
    for metric, value in checks.items():
        if metric in ("expectation", "passed") or not _is_number(value):
            continue
        changes.append({
            "metric": metric,
            "before": None,          # pre-action value not captured for probes
            "after": value,
            "delta": None,
            "note": checks.get("expectation", ""),
        })

    # 3. Counters (restarts, pool_resets) as informational changes.
    for key in ("restarts_total", "pool_resets_total", "keys_deleted"):
        if key in result:
            changes.append({"metric": key, "before": None, "after": result[key], "delta": None})

    spec = ACTION_REGISTRY.get(execution.action_id)
    passed = bool(verification.get("passed"))

    # Validation checklist: the recommendation's validation_steps, marked by the
    # overall verification outcome (each step is confirmed by the same probe).
    validation_steps = getattr(recommendation, "validation_steps", []) or []
    checklist = [
        {"step": step, "status": "passed" if passed else "not_confirmed"}
        for step in validation_steps
    ]

    return {
        "action_id": execution.action_id,
        "action_description": spec.description if spec else "",
        "parameters": execution.parameters,
        "status": execution.status.value if hasattr(execution.status, "value") else str(execution.status),
        "duration_ms": execution.duration_ms,
        "executed_by": execution.executed_by,
        "verification_passed": passed,
        "verification_expectation": checks.get("expectation", ""),
        "changes": changes,
        "validation_checklist": checklist,
        "rollback_available": bool(spec and spec.rollback) if spec else False,
        "rollback_note": spec.rollback_note if spec else "",
    }


def _pair(changes: list, metric: str, before, after) -> None:
    if before is None and after is None:
        return
    delta = None
    if _is_number(before) and _is_number(after):
        delta = after - before
    changes.append({"metric": metric, "before": before, "after": after, "delta": delta})


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)
