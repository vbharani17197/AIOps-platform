#!/usr/bin/env bash
#
# dev-start.sh — start the backend API for native (non-Docker) development.
# Ensures PostgreSQL and Redis are running first, then launches uvicorn.
#
# Usage:
#   ./scripts/dev-start.sh              # foreground
#   ./scripts/dev-start.sh --background # detached, logs to /tmp/aiops-backend.log
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKGROUND=false
[[ "${1:-}" == "--background" ]] && BACKGROUND=true

log() { printf '\033[0;36m[dev]\033[0m %s\n' "$*"; }

# Ensure datastores are up (best-effort; ignore if already running or no perms).
if ! pg_isready -h localhost >/dev/null 2>&1; then
  log "Starting PostgreSQL…"; service postgresql start >/dev/null 2>&1 || sudo service postgresql start
fi
if ! redis-cli ping >/dev/null 2>&1; then
  log "Starting Redis…"; service redis-server start >/dev/null 2>&1 || sudo service redis-server start
fi

cd "$REPO_ROOT/backend"
log "Applying any pending migrations…"
alembic upgrade head

if [[ "$BACKGROUND" == true ]]; then
  log "Starting backend in the background (logs: /tmp/aiops-backend.log)…"
  setsid nohup uvicorn app.main:app --host 0.0.0.0 --port 8000 \
    > /tmp/aiops-backend.log 2>&1 < /dev/null &
  sleep 3
  curl -fsS http://localhost:8000/api/v1/health >/dev/null && log "Backend healthy at http://localhost:8000"
else
  log "Starting backend (Ctrl-C to stop)…"
  exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
fi
