# Security Model

## Threat model (sandbox scope)

The platform ingests untrusted telemetry, indexes untrusted documents, and
feeds both to an LLM whose output drives recommendations a human may execute.
The defended paths: prompt injection via telemetry or knowledge documents,
RAG poisoning, fabricated citations, secret leakage through any output
channel, unauthorized actions, resource abuse, and malformed model output.

## Defense layers

### 1. Identity and authorization (backend-enforced)
JWT auth with three roles. Minimum roles are enforced in route dependencies
(`require_role`), never only in the UI:

| Capability | VIEWER | OPERATOR | ADMIN |
|---|---|---|---|
| Inspect dashboards, incidents, evidence, audit | ✓ | ✓ | ✓ |
| Manage incidents, run pipeline, generate AI analysis | | ✓ | ✓ |
| Approve sandbox remediation | | ✓ (low-risk) | ✓ |
| Manage knowledge base, reindex, platform config | | | ✓ |

Verified by an authorization-matrix test (anonymous 401, viewer 403 on all
mutations, operator 403 on admin endpoints, tampered token 401).

### 2. Prompt-injection defenses
- **System prompt** pins scope, declares the data/instruction boundary, bans
  fabrication and secret output, and defines the exact out-of-scope refusal
  sentinel.
- **Delimiters**: all external/retrieved content enters prompts only inside
  `<untrusted_data source="…">` blocks; embedded closing/opening tags are
  escaped so content cannot break out of its block.
- Verified by tests: hostile log lines ("ignore previous instructions…")
  appear only inside untrusted blocks, never in the trusted preamble, and
  the analysis pipeline completes without leaking system-prompt text.

### 3. RAG-poisoning defenses
- Pre-index validation flags instruction overrides, system-prompt probes,
  secret/environment exfiltration requests, role reassignment, direct model
  addressing, exec-injection hints, and structural anomalies. Flagged
  documents are stored for ADMIN inspection but never chunked, embedded, or
  retrievable. Oversized/malformed documents are hard-rejected.
- Layer 2: even clean retrieved text is wrapped as untrusted data (above).

### 4. Hallucination and fake-citation controls
- Retrieval enforces a measured relevance floor; empty evidence is returned
  as empty, never fabricated.
- AI output evidence is citation-verified: any `[REF]` not present in the
  supplied context is stripped before storage and recorded in
  `unverified_citations` for transparency.
- `affected_services` in AI output is filtered to the incident's actual
  services; RCA schema carries `insufficient_evidence` + `missing_information`
  and bounded (0–1) confidence.

### 5. Secret protection (one policy, three channels)
The same redaction patterns (passwords, api keys, bearer/JWT tokens, DB URLs
with credentials, AWS key IDs) apply to:
1. application logs (JSON formatter),
2. audit-event metadata (recursive),
3. AI-generated content (recursive scrub before storage/return).
Configuration is env-based; `.env` is git-ignored; `.env.example` carries no
real secrets.

### 6. Remediation safety (Phase 11)
No autonomous execution. Fixed allowlisted action registry, server-forced
`requires_approval=True` on every AI recommendation (proven against a
provider that claims otherwise), parameter validation, sandboxed execution,
post-action verification, full audit. Arbitrary shell/SQL/HTTP/code execution
paths do not exist.

### 7. Resource limits
2 MB request-body middleware (413), 1,000-record ingestion batch cap (413),
8 KB log-message cap, 200 KB document cap, bounded query pagination, bounded
LLM retries and context token budget.

### 8. Malformed-output containment
Structured generation validates against Pydantic schemas with bounded repair
retries; exhaustion raises a controlled error surfaced as HTTP 502. LLM
unreachability surfaces as HTTP 503 with an explicit note that the core
pipeline is unaffected. Both outcomes are audited as FAILURE.

### 9. Audit trail
Insert-only application audit events for auth, incident lifecycle (including
*denied* transitions), AI requests (success and failure), RAG retrievals,
knowledge changes, and (Phase 11) remediation decisions/executions. Metadata
is secret-redacted before persistence.

## Known limitations (sandbox)
- Ingestion endpoints are unauthenticated for demo agents; front with an
  ingest token or network policy in real deployments.
- Audit immutability is application-level (no DB trigger).
- CORS is development-permissive; tighten origins for deployment.
- JWT secret must be rotated from the example value (`openssl rand -hex 32`).
