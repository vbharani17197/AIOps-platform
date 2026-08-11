# Deployment Guide

This guide covers deploying the AIOps Incident Intelligence Platform to a
generic Linux VM (any provider — AWS EC2, GCP, Azure, DigitalOcean, Hetzner, a
bare-metal box). It documents both the **automated** path (one script) and the
**manual** path (every step explained), plus operations: model download,
seeding, triggering an incident, health checks, logs, updates, and backups.

No specific cloud provider is required.

---

## 1. Resource requirements

| Profile | Services | RAM | Disk | Notes |
|---|---|---|---|---|
| `core` | postgres, redis, backend, worker, frontend | 2 GB | 5 GB | LLM uses the deterministic **stub** — no model download |
| `ai` | core + ollama + qdrant | 8 GB | 15 GB | Runs a real LLM (llama3.1:8b ≈ 5 GB) |
| `observability` | core + prometheus + grafana | 3 GB | 8 GB | Metrics dashboards |
| `full` | everything + opensearch | 10 GB+ | 25 GB | All optional components |

For a portfolio demo, `core` runs comfortably on a 2 GB VM. Choose `ai` only
if you have ≥ 8 GB RAM and want genuine LLM output rather than the stub.

---

## 2. Automated deployment (recommended)

On a fresh Ubuntu 22.04/24.04 VM:

```bash
# 1. Get the code
git clone <your-repo-url> aiops-platform
cd aiops-platform

# 2. Run the installer (installs Docker if needed, configures, starts, seeds)
sudo ./scripts/install.sh --profile core
#   or, with a real LLM:
sudo ./scripts/install.sh --profile ai --model llama3.1:8b
```

The script: installs Docker + Compose if missing, generates a `.env` with a
fresh random `SECRET_KEY`, points datastore URLs at the compose service names,
builds and starts the selected profile, pulls the Ollama model (ai/full),
applies migrations, seeds demo data, and verifies `/health`. It is idempotent
and will not overwrite an existing `.env`.

When it finishes it prints the dashboard URL, API docs URL, dev logins, and the
demo-trigger command.

---

## 3. Manual deployment (every step)

### 3.1 Provision the VM
Create an Ubuntu 22.04/24.04 VM with the RAM/disk from the table above. Open
inbound ports **8080** (dashboard) and **8000** (API) to your IP. SSH in.

### 3.2 Install Docker + Compose
```bash
curl -fsSL https://get.docker.com | sh
sudo systemctl enable --now docker
docker compose version   # confirm the plugin is present
```

### 3.3 Clone the repository
```bash
git clone <your-repo-url> aiops-platform
cd aiops-platform
```

### 3.4 Configure the environment
```bash
cp .env.example .env
# Generate a real secret:
sed -i "s/^SECRET_KEY=.*/SECRET_KEY=$(openssl rand -hex 32)/" .env
# Point datastore URLs at compose service names (not localhost):
sed -i 's#@localhost:5432#@postgres:5432#; s#redis://localhost:6379#redis://redis:6379#' .env
sed -i 's#http://localhost:6333#http://qdrant:6333#' .env
chmod 600 .env
```
For `core`, set `LLM_PROVIDER=stub`. For `ai`/`full`, set `LLM_PROVIDER=ollama`
and `LLM_BASE_URL=http://ollama:11434`.

### 3.5 Configure persistent volumes
The compose file already declares named volumes (`pgdata`, `redisdata`,
`ollamadata`, `qdrantdata`, `promdata`, `grafanadata`) so data survives
restarts. To place them on a mounted data disk instead, either bind-mount them
in a `docker-compose.override.yml` or configure the Docker data-root.

### 3.6 Start services
```bash
docker compose -f infrastructure/docker-compose.yml --profile core up -d --build
docker compose -f infrastructure/docker-compose.yml ps
```

### 3.7 Download the Ollama model (ai/full only)
```bash
docker compose -f infrastructure/docker-compose.yml exec ollama ollama pull llama3.1:8b
```

### 3.8 Apply migrations
```bash
docker compose -f infrastructure/docker-compose.yml exec backend alembic upgrade head
```

### 3.9 Load sample data
```bash
docker compose -f infrastructure/docker-compose.yml exec backend python -m app.services.seed
```
Seeds three dev users (viewer/operator/admin), the 9-service demo topology, and
the knowledge base (8 runbooks + 8 historical incidents).

### 3.10 Trigger an incident scenario
```bash
docker compose -f infrastructure/docker-compose.yml exec backend \
  python -m app.observability.generator --scenario B --minutes 30 --run-pipeline
```
Scenarios: `A` CPU saturation, `B` DB connection exhaustion, `C` memory leak,
`D` downstream failure, `E` deployment regression.

### 3.11 Access the dashboard
Open `http://<vm-ip>:8080`, sign in as `operator` / `operator_dev_password`,
go to **Incidents**, open the incident, and use the AI Analysis controls.

### 3.12 Verify health
```bash
curl http://<vm-ip>:8000/api/v1/health
# {"status":"ok","components":{"postgres":{"status":"up"...},"redis":{...}}}
```

### 3.13 View logs
```bash
docker compose -f infrastructure/docker-compose.yml logs -f backend
docker compose -f infrastructure/docker-compose.yml logs -f worker
```

### 3.14 Stop services
```bash
docker compose -f infrastructure/docker-compose.yml --profile core down
# add -v to also remove volumes (destroys data)
```

### 3.15 Update the application
```bash
git pull
docker compose -f infrastructure/docker-compose.yml --profile core up -d --build
docker compose -f infrastructure/docker-compose.yml exec backend alembic upgrade head
```

### 3.16 Back up important data
```bash
# Database (schema + data)
docker compose -f infrastructure/docker-compose.yml exec -T postgres \
  pg_dump -U aiops aiops | gzip > backup-$(date +%F).sql.gz

# Restore
gunzip -c backup-YYYY-MM-DD.sql.gz | \
  docker compose -f infrastructure/docker-compose.yml exec -T postgres psql -U aiops aiops
```
The vector store lives in Postgres (pgvector) by default, so the `pg_dump`
above already captures embeddings. If you switched to Qdrant, also snapshot the
`qdrantdata` volume.

---

## 4. Native (non-Docker) deployment

For a single low-resource VM or local development without Docker:
```bash
sudo ./scripts/install-native.sh     # installs postgres+pgvector, redis, python, node
./scripts/dev-start.sh --background   # start the API
cd frontend && npm run build && npm run preview -- --port 8080 --host
```

---

## 5. Production hardening checklist

This is a sandbox/learning platform. Before any real exposure:

- Rotate `SECRET_KEY` (`openssl rand -hex 32`) and all dev-user passwords.
- Put the API and dashboard behind TLS (a reverse proxy such as Caddy/nginx).
- Restrict CORS origins (currently development-permissive).
- Add an ingestion auth token or network policy (ingestion endpoints are open
  for demo agents).
- Restrict inbound security-group rules to known IPs.
- Move volumes onto a backed-up data disk and schedule `pg_dump`.
- Review `docs/SECURITY.md` for the full model and known limitations.
