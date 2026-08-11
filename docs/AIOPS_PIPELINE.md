# AIOps Pipeline

This document traces a signal end to end, from raw telemetry to an audited
remediation, and points at the code and API for each stage. The single test
`tests/e2e/test_full_workflow.py` exercises this entire path over the real
HTTP API.

## The pipeline

```
Logs + Metrics
   │  POST /api/v1/ingest/logs, /ingest/metrics  (app/ingestion)
   ▼
Normalisation + storage
   │  canonical schema, dedup fingerprint, GIN/trigram index
   ▼
Anomaly detection            app/anomaly_detection
   │  rolling z-score · robust EWMA · saturation thresholds
   │  POST /api/v1/anomalies/detect
   ▼
Alert generation             app/alerting
   │  anomaly-cluster + error-burst rules, dedup/merge
   │  POST /api/v1/alerts/generate
   ▼
Correlation                  app/correlation
   │  union-find over temporal + dependency + trace + metric-family
   │  explainable reasons, suspected-origin inference
   │  POST /api/v1/correlate
   ▼
Incident                     app/incidents
   │  lifecycle state machine, evidence aggregation, timeline
   │  GET /api/v1/incidents/{id}, /evidence, /timeline
   ▼
RAG retrieval                app/rag
   │  hybrid (pgvector cosine + ts_rank via RRF), relevance floor
   │  cited runbooks + similar incidents
   │  POST /api/v1/incidents/{id}/retrieve
   ▼
AI incident intelligence     app/rca  (grounded on app/llm context)
   │  summary · ranked RCA · remediation recommendations
   │  citation verification, forced approval, uncertainty
   │  POST /api/v1/incidents/{id}/summarize, /rca, /recommendations
   ▼
Human review + approval      app/remediation
   │  risk-tiered authorization, allowlist + parameter validation
   │  POST /api/v1/remediation/{id}/approve, /reject
   ▼
Sandboxed execution
   │  typed action, timeout, post-action verification vs real telemetry
   │  POST /api/v1/remediation/{id}/execute  (409 on re-exec)
   ▼
Audit + feedback             app/audit, app/feedback
      insert-only audit events (incl. denials); HELPFUL/…/IRRELEVANT feedback
```

## Pipeline runner

`POST /api/v1/pipeline/run` runs detect → alert → correlate in one call over a
time window, returning per-stage counts. `make demo` triggers Scenario B and
runs the pipeline end to end.

## Failure isolation

If the LLM is unavailable, everything up to and including incident management
still works; only the AI stages degrade (503 with an explicit note, audited as
FAILURE). If the vector DB is unavailable, retrieval returns a controlled
error and never fabricates citations. Detectors, alerting, correlation, and
remediation have no LLM dependency.

## Determinism

Every scenario accepts a `seed`; the stub LLM provider is deterministic; the
evaluation harness pins seeds so the whole pipeline is reproducible offline.
