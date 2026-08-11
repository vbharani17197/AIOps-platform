#!/usr/bin/env bash
#
# install.sh — automated installer for the AIOps Incident Intelligence Platform
#
# Target: a fresh generic Ubuntu 22.04/24.04 Linux VM (also works on Debian).
# Installs Docker + Compose if missing, configures the environment, brings up
# the selected profile, downloads the Ollama model, runs migrations, seeds
# demo data, and verifies health.
#
# Usage:
#   sudo ./scripts/install.sh                 # 'core' profile (no LLM, uses stub)
#   sudo ./scripts/install.sh --profile ai    # core + Ollama + Qdrant
#   sudo ./scripts/install.sh --profile full  # everything (needs ~8GB+ RAM)
#   sudo ./scripts/install.sh --profile ai --model llama3.1:8b
#
# Idempotent: safe to re-run. Does not overwrite an existing .env.
set -euo pipefail

PROFILE="core"
MODEL="llama3.1:8b"
SKIP_MODEL=false
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

log()  { printf '\033[0;36m[install]\033[0m %s\n' "$*"; }
warn() { printf '\033[0;33m[warn]\033[0m %s\n' "$*"; }
die()  { printf '\033[0;31m[error]\033[0m %s\n' "$*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --profile) PROFILE="$2"; shift 2 ;;
    --model)   MODEL="$2"; shift 2 ;;
    --skip-model) SKIP_MODEL=true; shift ;;
    -h|--help) grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown argument: $1" ;;
  esac
done

case "$PROFILE" in core|ai|observability|full) ;; *) die "invalid profile: $PROFILE" ;; esac
log "Selected profile: $PROFILE"

# ---------------------------------------------------------------------------
# 1. Docker + Compose
# ---------------------------------------------------------------------------
if ! command -v docker >/dev/null 2>&1; then
  log "Installing Docker Engine…"
  curl -fsSL https://get.docker.com | sh
  systemctl enable --now docker
else
  log "Docker already installed: $(docker --version)"
fi

if docker compose version >/dev/null 2>&1; then
  COMPOSE="docker compose"
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE="docker-compose"
else
  die "Docker Compose plugin not found. Install docker-compose-plugin and re-run."
fi
log "Using compose command: $COMPOSE"

# ---------------------------------------------------------------------------
# 2. Environment file
# ---------------------------------------------------------------------------
cd "$REPO_ROOT"
if [[ ! -f .env ]]; then
  log "Creating .env from .env.example…"
  cp .env.example .env
  SECRET="$(openssl rand -hex 32 2>/dev/null || head -c32 /dev/urandom | xxd -p -c32)"
  sed -i "s/^SECRET_KEY=.*/SECRET_KEY=${SECRET}/" .env
  # Point datastore URLs at the compose service names.
  sed -i 's#@localhost:5432#@postgres:5432#' .env
  sed -i 's#redis://localhost:6379#redis://redis:6379#' .env
  sed -i 's#http://localhost:6333#http://qdrant:6333#' .env
  sed -i 's#http://localhost:9200#http://opensearch:9200#' .env
  if [[ "$PROFILE" == "core" ]]; then
    sed -i 's/^LLM_PROVIDER=.*/LLM_PROVIDER=stub/' .env
    log "core profile → LLM_PROVIDER=stub (no model download needed)"
  else
    sed -i 's/^LLM_PROVIDER=.*/LLM_PROVIDER=ollama/' .env
    sed -i "s#^LLM_BASE_URL=.*#LLM_BASE_URL=http://ollama:11434#" .env || true
    grep -q '^LLM_BASE_URL=' .env || echo 'LLM_BASE_URL=http://ollama:11434' >> .env
    sed -i "s/^LLM_MODEL=.*/LLM_MODEL=${MODEL}/" .env
  fi
  chmod 600 .env
  log "Generated a fresh SECRET_KEY and locked .env (chmod 600)."
else
  warn ".env already exists — leaving it untouched."
fi

# ---------------------------------------------------------------------------
# 3. Build + start the stack
# ---------------------------------------------------------------------------
log "Building and starting the '$PROFILE' profile (first build may take several minutes)…"
$COMPOSE -f infrastructure/docker-compose.yml --profile "$PROFILE" up -d --build

wait_for() { # name url tries
  local name="$1" url="$2" tries="${3:-40}"
  log "Waiting for $name…"
  for _ in $(seq 1 "$tries"); do
    if curl -fsS "$url" >/dev/null 2>&1; then log "$name is up."; return 0; fi
    sleep 3
  done
  die "$name did not become healthy in time. Check: $COMPOSE -f infrastructure/docker-compose.yml logs $name"
}

# ---------------------------------------------------------------------------
# 4. Ollama model (ai/full only)
# ---------------------------------------------------------------------------
if [[ "$PROFILE" == "ai" || "$PROFILE" == "full" ]] && [[ "$SKIP_MODEL" == false ]]; then
  wait_for "ollama" "http://localhost:11434/api/tags" 40
  log "Pulling Ollama model '$MODEL' (this can take a while)…"
  $COMPOSE -f infrastructure/docker-compose.yml exec -T ollama ollama pull "$MODEL" \
    || warn "Model pull failed; the platform still runs (AI features will report the model unavailable)."
fi

# ---------------------------------------------------------------------------
# 5. Migrations + seed
# ---------------------------------------------------------------------------
log "Applying database migrations…"
$COMPOSE -f infrastructure/docker-compose.yml exec -T backend alembic upgrade head

log "Seeding dev users, demo topology, and knowledge base…"
$COMPOSE -f infrastructure/docker-compose.yml exec -T backend python -m app.services.seed

# ---------------------------------------------------------------------------
# 6. Verify
# ---------------------------------------------------------------------------
wait_for "backend API" "http://localhost:8000/api/v1/health" 30
HEALTH="$(curl -fsS http://localhost:8000/api/v1/health)"
log "Health: $HEALTH"

cat <<EOF

────────────────────────────────────────────────────────────
 AIOps Incident Intelligence Platform is up (profile: $PROFILE)
────────────────────────────────────────────────────────────
 Dashboard : http://<this-host>:8080
 API + docs: http://<this-host>:8000/docs
 Health    : http://<this-host>:8000/api/v1/health

 Dev logins (change before any real exposure):
   viewer   / viewer_dev_password
   operator / operator_dev_password
   admin    / admin_dev_password

 Trigger a demo incident:
   $COMPOSE -f infrastructure/docker-compose.yml exec backend \\
     python -m app.observability.generator --scenario B --minutes 30 --run-pipeline

 Then open the dashboard → Incidents → open the incident → generate AI analysis.

 Logs:  $COMPOSE -f infrastructure/docker-compose.yml logs -f backend
 Stop:  $COMPOSE -f infrastructure/docker-compose.yml --profile $PROFILE down
────────────────────────────────────────────────────────────
EOF
