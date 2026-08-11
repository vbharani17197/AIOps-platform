# Architecture

## Overview

The platform is a **modular monolith**: a single FastAPI backend organised
into cleanly separated modules, a React/TypeScript dashboard, PostgreSQL
(with pgvector) as the operational + vector store, and Redis for cache and
lightweight demo-environment state. Optional Ollama, Qdrant, OpenSearch,
Prometheus, and Grafana attach via Docker Compose profiles. There are no
microservices and no Kubernetes — deliberately, for learning clarity and low
resource use.

## System diagram

```mermaid
flowchart TD
    subgraph Client
        UI[React Dashboard]
    end

    subgraph Backend[FastAPI Modular Monolith]
        API[Versioned REST API /api/v1]
        ING[ingestion]
        GEN[observability generator]
        AD[anomaly_detection]
        AL[alerting]
        COR[correlation]
        INC[incidents]
        RAG[rag]
        LLM[llm abstraction]
        RCA[rca / AI intelligence]
        REM[remediation]
        GRD[guardrails]
        AUD[audit]
        FB[feedback]
        EVAL[evaluation]
    end

    subgraph Data
        PG[(PostgreSQL + pgvector)]
        RD[(Redis)]
    end

    subgraph Optional[Optional via compose profiles]
        OLL[Ollama]
        QD[(Qdrant)]
        OS[(OpenSearch)]
        PROM[Prometheus]
        GRAF[Grafana]
    end

    UI -->|JWT| API
    API --> ING & AD & AL & COR & INC & RAG & RCA & REM & FB & EVAL
    GEN --> ING
    ING --> PG
    AD --> PG
    AL --> PG
    COR --> PG
    INC --> PG
    RAG --> PG
    RAG -.optional.-> QD
    LLM -.optional.-> OLL
    RCA --> LLM
    RCA --> RAG
    REM --> RD
    REM --> ING
    GRD -.wraps.-> LLM
    GRD -.validates.-> RAG
    AUD --> PG
    FB --> PG
    EVAL --> AD & COR & RAG & RCA & REM
    ING -.optional.-> OS
    Backend -.metrics.-> PROM
    PROM --> GRAF
```

## Data flow (the AIOps pipeline)

```
telemetry → ingestion → anomaly_detection → alerting → correlation →
incidents → rag (retrieval) → rca (summary/RCA/recommendations, grounded via
llm) → remediation (human-approved, sandboxed) → audit + feedback
```

See `docs/AIOPS_PIPELINE.md` for the stage-by-stage trace with API endpoints.

## Module responsibilities

| Module | Responsibility |
|---|---|
| `ingestion` | Validate + normalise logs/metrics into canonical schema; dedup; batch handling |
| `observability` | Synthetic telemetry generator + 5 incident scenarios (A–E) |
| `anomaly_detection` | Rolling z-score, robust EWMA, saturation-threshold detectors + runner |
| `alerting` | Anomaly-cluster + error-burst rules; dedup/merge |
| `correlation` | Union-find grouping (temporal/dependency/trace/metric); explainable reasons; origin inference |
| `incidents` | Lifecycle state machine; evidence aggregation; timeline |
| `rag` | Chunking, embeddings, hybrid retrieval (pgvector + ts_rank via RRF), citations |
| `llm` | Provider abstraction (Ollama + deterministic stub); prompt boundaries; structured output; context builder |
| `rca` | AI summary, ranked RCA, remediation recommendations; citation verification; forced approval |
| `remediation` | Allowlisted action registry; approve/execute/verify/rollback; audit |
| `guardrails` | Document-poisoning validation; output secret-scrubbing |
| `audit` | Insert-only audit events with secret redaction |
| `feedback` | User feedback on AI outputs |
| `evaluation` | Golden dataset + 5-stage scoring harness |
| `core` | Config, DB session, logging, security (JWT/bcrypt), Redis client |

## Key design decisions

- **pgvector over a separate vector DB** for the default: one datastore, one
  backup, embeddings captured by `pg_dump`. Qdrant remains available in the
  `ai`/`full` profiles behind the same retrieval interface.
- **Postgres full-text (tsvector/trigram) over OpenSearch** for default log
  search; OpenSearch is opt-in via the `full` profile.
- **fastembed (ONNX) over torch/sentence-transformers** — small footprint,
  CPU-friendly, with a deterministic hash-embedding fallback so the pipeline
  never hard-depends on model downloads.
- **Deterministic stub LLM provider** alongside the real Ollama provider, so
  CI, the evaluation harness, and low-resource demos are fully reproducible and
  need no GPU. The provider is chosen by one config value.
- **Modular monolith** — every module is a package with a service layer; the
  API layer is thin. This keeps the AIOps flow legible end to end while leaving
  clean seams to split out later if ever needed.

## Persistence

Core entities (24 tables) span users/roles, telemetry (log_events,
metric_points), anomalies, alerts, incidents + correlations, knowledge
documents + chunks (pgvector), RAG retrievals, AI analyses + RCA hypotheses,
remediation recommendations + executions, feedback, audit events, service
topology, and evaluation runs + results. Migrations are Alembic-managed (10
revisions) and every migration is cycle-tested (upgrade → downgrade → upgrade).

## Security posture

Nine defense layers (auth/authorization, prompt-injection boundaries,
RAG-poisoning validation, hallucination/citation controls, secret protection,
remediation safety, resource limits, malformed-output containment, audit) —
detailed in `docs/SECURITY.md`, with the remediation model in
`docs/REMEDIATION_SAFETY.md`.

## Testing

171 tests across unit, integration, security, and a full end-to-end workflow
test that drives the entire pipeline over the real HTTP API. The evaluation
harness independently scores the pipeline against a golden dataset.

## Repository layout

```
backend/
  app/
    api/v1/            REST endpoints
    core/              config, db, logging, security, redis
    ingestion/ observability/ anomaly_detection/ alerting/ correlation/
    incidents/ rag/ llm/ rca/ remediation/ guardrails/ audit/ feedback/ evaluation/
    models/            SQLAlchemy models (24 tables)
    services/          seed
  alembic/versions/    migrations
  tests/               unit / integration / security / e2e
frontend/
  src/                 pages, components, api client, hooks
infrastructure/
  docker-compose.yml   core / ai / observability / full profiles
  docker/ prometheus/ grafana/
scripts/               install.sh, install-native.sh, dev-start.sh
docs/                  this file + the guides referenced above
```
