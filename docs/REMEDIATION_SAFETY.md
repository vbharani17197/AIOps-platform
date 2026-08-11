# Remediation Safety Model

## Principle

The platform **recommends**; humans **decide**; the sandbox **executes** —
only allowlisted, typed, verified actions. There is no autonomous execution
path and no mechanism for the LLM (or any API caller) to run arbitrary
shell commands, Python, SQL, or HTTP requests. The remediation modules are
AST-verified in CI to contain no `subprocess`, `os.system`, `eval`, `exec`,
or `popen` usage.

## The allowlist

| Action | Risk | Approver | Rollback |
|---|---|---|---|
| `scale_demo_service` | LOW | OPERATOR+ | yes (restore previous replicas) |
| `clear_demo_cache` | LOW | OPERATOR+ | n/a — cache rebuilds on demand |
| `reset_demo_connection_pool` | LOW | OPERATOR+ | n/a — self-healing |
| `restart_demo_service` | MEDIUM | ADMIN | n/a — restart is not reversible |
| `rollback_demo_deployment` | MEDIUM | ADMIN | yes (restore previous version) |

Each registry entry defines: description, risk level, a **strict Pydantic
parameter model** (`extra="forbid"` — unknown fields rejected; services
checked against the known topology; replica bounds 1–10; semver-validated
versions; namespace regex), a timeout, the execution implementation, a
post-action verification, and rollback where meaningful.

## Workflow

```
AI recommends (requires_approval forced True server-side)
      ↓
Human reviews evidence, chooses a concrete allowlisted action + parameters
      ↓
POST /remediation/{rec}/approve
   → allowlist check → typed parameter validation
   → risk-tiered authorization: LOW ⇒ OPERATOR+, MEDIUM/HIGH ⇒ ADMIN
     (the REGISTRY's risk level governs, never the AI-claimed risk)
   → approval stored on the recommendation; audit event
      ↓
POST /remediation/{rec}/execute
   → recommendation must be APPROVED (409 otherwise; 409 on re-execution)
   → allowlist + parameters RE-validated from stored approval
   → executor authorization re-checked
   → sandbox execution with duration capture + timeout enforcement
   → result captured
   → post-action verification reads real persisted telemetry
     (e.g. pool reset ⇒ latest db_connections must be < 70)
   → status SUCCEEDED only if verification passed
   → audit event with result + verification
      ↓
optional POST /remediation/executions/{id}/rollback (where supported)
```

Denied approvals and executions are audited as DENIED; invalid action
requests as FAILURE — refusals are part of the trail.

## Sandbox semantics

Actions mutate demo-environment state in Redis
(`demo:service:{svc}:replicas|version|restarts|pool_resets`,
`demo:cache:{ns}:*`) and emit the recovery telemetry a real environment
would produce **through the standard validated ingestion path**. Post-action
verification therefore reads genuine persisted metrics; dashboards show the
recovery. The *environment* is simulated; every platform code path is real.

## Attack coverage (tested)

- `action_id` of `rm -rf /`, `restart_demo_service; drop table users`,
  path traversal, empty string → rejected by allowlist (422)
- `service: "postgres; rm -rf /"` → rejected (unknown service)
- extra parameter `command: reboot` → rejected (`extra="forbid"`)
- `replicas: 999`, `target_version: "$(reboot)"` → rejected (bounds/format)
- viewer approving anything → 403; operator approving MEDIUM → 403 + DENIED audit
- executing unapproved / already-executed recommendation → 409
- AST scan proves no shell/exec primitives exist in remediation code
