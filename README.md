# GenAI-Powered AIOps Incident Intelligence Platform

## The problem

When a production system breaks, the on-call engineer doesn't get *one* alert —
they get fifty. A single database slowdown cascades: the database alerts, then
every service that depends on it, then the API gateway, then the frontend. Now
someone has to figure out, at 3 a.m., that those fifty alerts are **one**
incident, trace it to the actual root cause, remember how it was fixed last
time, and act — fast, under pressure, without making it worse.

That work is slow, stressful, and dependent on whoever happens to remember the
system best. Slow diagnosis means longer outages, and longer outages mean lost
revenue and burned-out engineers.

## What this does about it

This platform automates the tedious middle of incident response while keeping
a human firmly in control of any action. It takes raw telemetry and walks it
all the way to an explained, evidence-backed incident with a recommended fix:

```
Logs + Metrics → Anomaly Detection → Alerts → Correlation → Incident
→ RAG (past incidents + runbooks) → AI Summary → Root Cause Analysis
→ Remediation Recommendation → Human Approval → Sandboxed Fix → Audit
```

Two design commitments make it different from "just ask an LLM":

- **The AI recommends; humans decide.** It can only execute from a fixed
  allowlist of safe actions, every action requires explicit human approval, and
  there is no code path for it to run arbitrary commands. Malicious text hidden
  in a log ("ignore previous instructions…") is treated as data, never obeyed.
- **Evidence is never hidden.** Every AI conclusion shows its confidence,
  supporting *and* contradicting evidence, cited sources, and stated
  uncertainty. If the evidence is insufficient, it says so instead of guessing.

---

## See it in action

**Anomaly detection** — real statistical detectors (rolling z-score, EWMA,
saturation thresholds), not an LLM, each finding shown with its observed value,
baseline, and threshold:

![Anomalies](docs/screenshots/anomalies.png)

**Incident detail** — correlated alerts grouped into one incident, with an
explainable "why correlated" breakdown (temporal proximity, dependency
relationships, shared trace IDs) and the AI analysis controls:

![Incident detail](docs/screenshots/incident-detail.png)

**Inspectable evidence** — the anomalies, logs, dependency context, and a full
timeline behind every incident. The AI never hides what it's reasoning over:

![Evidence and timeline](docs/screenshots/evidence-timeline.png)

---

## How it works

A **modular monolith** — one FastAPI backend cleanly separated into modules, a
React/TypeScript dashboard, PostgreSQL (with pgvector) for storage and vector
search, and Redis for caching. No microservices, no Kubernetes — deliberately,
for clarity and low resource use.

- **Anomaly detection** uses understandable statistics, not an LLM, so it's
  fast, cheap, and explainable.
- **Correlation** groups related alerts with union-find over temporal,
  dependency, trace, and metric signals — and explains every grouping.
- **RAG** retrieves similar past incidents and relevant runbooks (hybrid
  pgvector + keyword search) so the AI reasons over real evidence with citations.
- **The LLM layer** is a swappable abstraction: a local, open-source model via
  **Ollama**, or a deterministic stub for instant, reproducible runs.
- **Remediation** is an allowlisted, human-approved, sandboxed workflow with
  post-action verification and a full audit trail.

Open-source-first: no paid APIs are required to run the core platform.

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | React, TypeScript, Vite, Tailwind CSS |
| Backend | Python, FastAPI, Pydantic, SQLAlchemy, Alembic |
| Database | PostgreSQL (+ pgvector, pg_trgm) |
| Cache / queue | Redis |
| Vector search | pgvector (Qdrant optional) |
| Embeddings | fastembed (BAAI/bge-small-en-v1.5), hash fallback |
| LLM runtime | Ollama (local) or deterministic stub |
| Containers | Docker + Docker Compose (profiles: core / ai / observability / full) |
| Testing | pytest — 177 tests across unit, integration, security, and end-to-end |

## Quick start

```bash
git clone <your-repo-url> aiops-platform && cd aiops-platform
sudo ./scripts/install.sh --profile core      # stub LLM, ~2 GB RAM, no model download
# or, for a real local LLM (needs ~8 GB RAM):
sudo ./scripts/install.sh --profile ai --model llama3.1:8b
```

Then open `http://<host>:8080`, sign in as `operator` / `operator_dev_password`,
and trigger a demo incident:

```bash
docker compose -f infrastructure/docker-compose.yml exec backend \
  python -m app.observability.generator --scenario B --minutes 30 --run-pipeline
```

Full guides: `docs/DEPLOYMENT_BOOK.md` (deployment + operations, battle-tested
with real-world fixes), `docs/ARCHITECTURE.md`, `docs/SECURITY.md`,
`docs/RAG_DESIGN.md`, `docs/REMEDIATION_SAFETY.md`, `docs/EVALUATION.md`, and
`docs/PRODUCTION_ROADMAP.md` (business case + what productionizing would take).

## What's demonstrated vs. production

This is a **learning / portfolio build**, and it's honest about the line. The
hard, differentiating parts — the safe architecture, evidence-grounded AI, and
guardrails — are built and tested. It ships a synthetic telemetry generator, so
the whole pipeline runs on one VM with no external wiring. Monitoring *real*
infrastructure would mean adding collectors that push real telemetry to the
ingestion API, and real remediation would swap the sandbox actions for infra
adapters — both mapped out in `docs/PRODUCTION_ROADMAP.md`.

## Safety & evaluation highlights

- No autonomous or arbitrary execution; allowlisted actions only; human approval
  enforced server-side.
- Prompt-injection boundaries, RAG-poisoning validation, fabricated-citation
  stripping, and secret scrubbing.
- An offline evaluation harness scores the pipeline (anomaly, correlation,
  retrieval, RCA, remediation) against a golden dataset — deterministically, no
  GPU required.
- 177 tests, including a full end-to-end workflow test over the real API.

## License

MIT (or your choice) — see `LICENSE`.

---
