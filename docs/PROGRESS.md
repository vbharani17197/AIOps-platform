# Implementation Progress

- [x] Phase 0 — Environment and repository inspection
- [x] Phase 1 — Architecture and project foundation
  - [x] Repository structure (modular monolith)
  - [x] FastAPI app factory, settings, structured logging with secret redaction
  - [x] PostgreSQL + pgvector + pg_trgm, SQLAlchemy 2.0, Alembic migration 54c74aaa591b
  - [x] JWT auth, role model (VIEWER/OPERATOR/ADMIN), backend `require_role` guard
  - [x] Health endpoint (postgres + redis component checks)
  - [x] React/TS/Vite/Tailwind scaffold with health page; production build verified
  - [x] Docker Compose (core/ai/observability/full profiles) — authored, YAML-validated;
        container execution to be verified on a Docker-capable host
  - [x] Seed script (dev users, demo service topology)
  - [x] Tests: 7 passing (health, auth, roles, JWT tamper, secret redaction)
- [x] Phase 2 — Observability ingestion
  - [x] LogEvent + MetricPoint models, migration 5819757a26c3 (cycle-tested)
  - [x] Canonical normalization (severity aliases, service lowercasing, UTC timestamps)
  - [x] Idempotent ingestion: SHA-256 fingerprints + ON CONFLICT DO NOTHING
  - [x] POST /ingest/logs and /ingest/metrics (single + batch, 413 on oversized batch,
        per-record rejection reporting)
  - [x] GET /logs and /metrics with filters, substring search (trgm index), time range,
        pagination, sort; authenticated (401 otherwise)
  - [x] 24 new tests (31 total passing); live API verification incl. dedupe replay
- [x] Phase 3 — Synthetic incident generator
  - [x] Baseline telemetry for all 9 demo services (per-tier metric profiles)
  - [x] Scenarios A–E with time-curved effects + dependency-graph propagation
  - [x] Shared trace/correlation IDs on scenario error logs (correlation signal)
  - [x] CLI (`python -m app.observability.generator`), OPERATOR-gated API
        (`POST /api/v1/simulate`), scenario listing endpoint; `make demo` wired
  - [x] 13 new tests (44 total passing); live CLI + API runs verified
- [x] Phase 4 — Anomaly detection
  - [x] Extensible detector interface (Protocol + Finding dataclass)
  - [x] RollingZScoreDetector (rolling mean/σ, configurable threshold, min-points,
        relative floor for near-constant series)
  - [x] Robust EWMADetector (winsorized updates, warmup bootstrap, slow adaptation —
        catches ramps, survives outlier poisoning)
  - [x] SaturationThresholdDetector (pool/CPU/memory/error-rate limits — catches
        gradual saturation that adaptive stats intentionally track)
  - [x] Anomaly model + migration ad5739248478 (cycle-tested); idempotent runner
  - [x] GET /api/v1/anomalies (filters), POST /api/v1/anomalies/detect (OPERATOR)
  - [x] 14 new tests (58 total); 50-seed FP audit (0.25% on pure noise); live
        Scenario B detection verified (saturation CRITICAL on db_connections)
- [x] Phase 5 — Alerting and correlation
  - [x] Alert + Incident models, migration 1497f407b808 (full base↔head chain proven ×2)
  - [x] Anomaly-cluster + error-log-burst rules; dedupe via dedupe_key with
        merge/escalation (no alert storms)
  - [x] Correlation engine: temporal windows + dependency hops + shared traces +
        shared metric patterns; union-find grouping; plain-language reasons
  - [x] Suspected-origin inference (reachability, severity-weighted tie-break)
  - [x] APIs: GET /alerts, POST /alerts/generate, /correlate, /pipeline/run
  - [x] 9 new tests (67 total, passing twice consecutively); live Scenario B run:
        postgres origin identified across 9 services with stated reasons
- [x] Phase 6 — Incident management
  - [x] Validated lifecycle (OPEN→INVESTIGATING→MITIGATING→RESOLVED→CLOSED; CLOSED
        terminal; invalid transitions → 409 and audited as FAILURE)
  - [x] Resolving/closing an incident resolves its active alerts
  - [x] AuditEvent model + migration f51890025e47; immutable-style, secret-redacted
        metadata; system-user audit on incident creation
  - [x] APIs: incidents list/detail, status, evidence (anomalies+logs+metric
        evidence+dependency subgraph), timeline (data-derived narrative),
        /topology, /audit
  - [x] 13 new tests (80 total); live lifecycle + timeline verified
- [x] Phase 7 — Knowledge base and RAG
  - [x] KnowledgeDocument/KnowledgeChunk (pgvector) / RAGRetrieval models,
        migration e3cc04212a07 (cycle-tested); unified doc table (documented deviation)
  - [x] Embedding abstraction: fastembed bge-small-en-v1.5 (default) + hash fallback
  - [x] Validation with RAG-poisoning heuristics; flagged docs stored but never indexed
  - [x] Metadata-preserving chunking; hybrid retrieval (pgvector + ts_rank via RRF);
        relevance floor calibrated by measurement (0.58); citations; retrieval logging
  - [x] 16 sample docs (8 runbooks + 8 historical incidents) via the validated path
  - [x] APIs: documents (ADMIN write), search, reindex, POST /incidents/{id}/retrieve
  - [x] 25 new tests (105 total); Scenario B incident retrieves INC-HIST-001 + RB-DB-002
- [x] Phase 8 — LLM integration
  - [x] LLMProvider abstraction; OllamaProvider (real HTTP, LLMUnavailable on
        connect/timeout, LLMError on bad responses); deterministic evidence-grounded
        StubLLMProvider for sandbox/CI (cannot cite unseen documents by construction)
  - [x] Prompt security: strict system prompt (scope, data boundary, grounding,
        secrets), <untrusted_data> delimiters with breakout escaping
  - [x] Structured outputs: JSON extraction (fences/prose), Pydantic validation,
        repair round-trips quoting validation errors, bounded retries, controlled
        StructuredOutputError
  - [x] IncidentContextBuilder: severity-ranked alerts, top-score anomalies,
        pattern-deduplicated logs (×N), metric evidence, dependency subgraph,
        retrieved knowledge with citations, token budgeting with truncation
  - [x] GET /api/v1/llm/status (graceful-degradation note when Ollama down)
  - [x] 16 new tests (121 total); env-file resolution bug found and fixed
- [x] Phase 9 — AI incident intelligence
  - [x] AIAnalysis / RCAHypothesis / RemediationRecommendation models,
        migration 2329a6e252d2 (cycle-tested); full provenance stored
  - [x] Summary / RCA / Recommendations services on the Phase-8 foundation:
        budgeted context → boundary-safe prompt → structured gen → guardrails
  - [x] Citation verification: fabricated [REFS] stripped and recorded in
        unverified_citations — proven with a fabricating test provider
  - [x] Server-side approval override: requires_approval forced True even when
        the model claims otherwise — proven with a sneaky test provider
  - [x] Grounding: affected_services filtered to the incident's actual services;
        bounded confidence; insufficient-evidence path in schema + instruction
  - [x] Controlled failures: LLM down → 503 (+FAILURE audit), malformed output
        → 502 after bounded retries; core pipeline unaffected
  - [x] APIs: POST summarize/rca/recommendations (OPERATOR+), GET analysis
  - [x] 8 new tests (129 total); live RCA + recommendation run verified
- [x] Phase 10 — Guardrails and security
  - [x] AI-output secret scrubbing (same redaction policy as logs + audit)
  - [x] 2MB request-body middleware; expanded poisoning patterns (env exfiltration)
  - [x] Adversarial security suite (15 tests): injection-in-logs confinement,
        poisoned-runbook flagging + retrieval exclusion, leaky-provider secret
        scrub, authorization matrix (anon/viewer/operator/tampered-token),
        resource limits, scope sentinel
  - [x] Security testing exposed + fixed a real evidence-selection bug:
        per-alert log caps + newest-first final ordering in get_evidence
  - [x] SECURITY.md; 144 tests passing twice consecutively
- [x] Phase 11 — Sandboxed remediation
  - [x] Fixed 5-action allowlist registry: typed strict params (extra=forbid),
        risk levels, timeouts, sandbox execution, telemetry-verified outcomes,
        rollback where meaningful; AST-verified free of shell/exec primitives
  - [x] Workflow: approve (risk-tiered — LOW⇒OPERATOR, MEDIUM⇒ADMIN; registry
        risk governs) → execute (409 unless APPROVED, re-validated, no re-exec)
        → verification gates SUCCEEDED → rollback endpoint where supported
  - [x] RemediationExecution model + approved_action column, migration
        245479fdfaea (cycle-tested); denied/invalid decisions audited
  - [x] Deferred attacks covered: command-injection action IDs, shell-metachar
        params, extra params, bounds, unauthorized approval/execution
  - [x] REMEDIATION_SAFETY.md; 15 new tests (159 total, ×2 consecutive);
        live approve→execute→verified-recovery run (db_connections 100→40)
- [x] Phase 12 — Dashboard
  - [x] Feedback model + API (HELPFUL/NOT_HELPFUL/INCORRECT/IRRELEVANT),
        migration ba5f01e6762b; audited
  - [x] Auth-gated SPA: typed API client (JWT, role helpers), app shell, login
  - [x] 10 pages: Overview, Incidents, Incident Detail (priority), Alerts,
        Anomalies, Logs, Metrics, Topology, Knowledge Base, Evaluation, Settings
  - [x] Incident Detail: header + lifecycle controls, AI summary/RCA/recommendation
        generation, AI-GENERATED-ANALYSIS labels, confidence bars, supporting +
        contradicting evidence, uncertainties, RAG retrieval with citations,
        approval → execute → verification controls, feedback buttons, correlated
        alerts, evidence (anomalies+logs), dependency context, timeline
  - [x] Frontend builds clean (tsc strict + Vite); all page endpoints 200;
        rendering verified via headless screenshots (Overview + Incident Detail)
  - [x] 3 new backend tests (162 total)
- [x] Phase 13 — Evaluation framework
  - [x] Golden dataset (3 scenarios B/A/D) pinning expected anomaly signals,
        origin, services, runbooks, incidents, root-cause and remediation terms
  - [x] Metrics: Recall@K, Precision@K, MRR, precision/recall/F1
  - [x] Runner scores 5 stages (anomaly/correlation/retrieval/rca/remediation);
        deterministic via seeds + stub LLM; isolated 'eval' environment
  - [x] EvaluationRun/EvaluationResult models, migration 7bd53d7c331e (cycle-tested)
  - [x] POST /evaluation/run (ADMIN), GET /evaluation/results; CLI via
        `python -m app.api.v1.evaluation`; `make evaluate` wired
  - [x] Evaluation dashboard page wired to real data (per-stage breakdown)
  - [x] Harness surfaced+fixed 5 real bugs (eval env allow-list, citation
        placeholder false-flag, recall>1.0, symptom-vs-cause retrieval query,
        cross-run contamination); all 3 cases pass at 100%
  - [x] EVALUATION.md; 8 new tests (170 total, passing ×2 consecutively)
- [x] Phase 14 — End-to-end testing
  - [x] tests/e2e/test_full_workflow.py: complete workflow over the real HTTP
        API — simulate → ingest → detect → alert → correlate → incident →
        retrieve (cited) → summarize → RCA → recommend → viewer-denied approval
        → operator approval → sandbox execute → verification → no-double-exec →
        lifecycle transitions → feedback → full audit trail → timeline
  - [x] Verified backend authorization (viewer 403), forced approval, verified
        recovery (db_connections<70), and every required audit event present
  - [x] AIOPS_PIPELINE.md; 171 tests passing ×2 consecutively
  - [x] Fixed test to follow real lifecycle state machine; made scenario-A
        eval robust to knowledge-base additions from prior tests
- [x] Phase 15 — Cloud deployment documentation + installation guides
  - [x] scripts/install.sh — automated Docker installer (installs Docker,
        generates .env with random SECRET_KEY, starts profile, pulls Ollama
        model, migrates, seeds, verifies health; idempotent; profile-aware)
  - [x] scripts/install-native.sh — automated non-Docker installer
        (postgres+pgvector, redis, python, node, migrate, seed)
  - [x] scripts/dev-start.sh — native backend launcher (ensures datastores)
  - [x] generator CLI gained --run-pipeline / --environment for demo triggering
  - [x] docs/DEPLOYMENT.md — automated + full manual VM guide (16 steps:
        provision → Docker → clone → env → volumes → start → model → migrate →
        seed → trigger → dashboard → health → logs → stop → update → backup)
        + resource table + production hardening checklist
  - [x] docs/QUICKSTART.md, docs/TROUBLESHOOTING.md, docs/ARCHITECTURE.md
        (with Mermaid diagram); README + Makefile (install targets) updated
  - [x] Final gates: 171 tests pass; evaluation 100%; compose YAML valid;
        seed loads 16 docs; health endpoint verified
