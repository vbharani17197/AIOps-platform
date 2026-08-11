# Quickstart

The fastest path from clone to a working incident demo.

## Option A — Docker (one command)

```bash
git clone <your-repo-url> aiops-platform && cd aiops-platform
sudo ./scripts/install.sh --profile core
```

That installs Docker if needed, starts everything, seeds data, and verifies
health. When it finishes:

1. Open the dashboard: `http://localhost:8080` (or the VM's IP).
2. Sign in: `operator` / `operator_dev_password`.
3. Trigger an incident:
   ```bash
   docker compose -f infrastructure/docker-compose.yml exec backend \
     python -m app.observability.generator --scenario B --minutes 30 --run-pipeline
   ```
4. Dashboard → **Incidents** → open the incident → **Generate summary**,
   **Run RCA**, **Recommend remediation** → approve → execute → watch the
   verification pass.

The `core` profile uses the deterministic stub LLM, so no model download is
needed and it runs on ~2 GB RAM. For real LLM output, use
`--profile ai --model llama3.1:8b` (needs ~8 GB RAM).

## Option B — Native (no Docker)

```bash
git clone <your-repo-url> aiops-platform && cd aiops-platform
sudo ./scripts/install-native.sh
./scripts/dev-start.sh --background        # backend on :8000
cd frontend && npm run dev                 # dashboard on :5173
```

## Verify

```bash
curl http://localhost:8000/api/v1/health         # {"status":"ok",...}
open http://localhost:8000/docs                  # interactive API docs
```

## The 60-second tour

- **Overview** — system health, open incidents, active alerts.
- **Incidents → (open one)** — the heart of the platform: correlated alerts,
  evidence (anomalies + logs), dependency context, timeline, and AI analysis
  (summary, ranked RCA with confidence + evidence, remediation with an
  approve → execute → verify workflow). Everything AI-generated is labelled and
  shows its evidence.
- **Knowledge Base** — try the retrieval tester (e.g. "database connection pool
  exhausted").
- **Topology** — the service dependency graph.
- **Evaluation** (admin) — run the golden dataset and see per-stage scores.

## Common next steps

- Run the tests: `cd backend && python3 -m pytest`
- Run the evaluation: `make evaluate`
- Read `docs/AIOPS_PIPELINE.md` for the end-to-end flow, or `docs/DEPLOYMENT.md`
  for full deployment and operations.
