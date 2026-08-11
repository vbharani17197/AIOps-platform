#!/usr/bin/env bash
#
# install-native.sh — install and run the platform directly on a Linux host,
# without Docker. Installs PostgreSQL (+pgvector), Redis, Python deps, and
# Node, then runs migrations and seeds data. Intended for development or a
# single low-resource VM.
#
# Usage:
#   sudo ./scripts/install-native.sh
#
# After it finishes, start the services with:
#   ./scripts/dev-start.sh         # backend API
#   (cd frontend && npm run dev)   # frontend dev server
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DB_USER="aiops"; DB_PASS="aiops_dev_password"; DB_NAME="aiops"

log()  { printf '\033[0;36m[native]\033[0m %s\n' "$*"; }
warn() { printf '\033[0;33m[warn]\033[0m %s\n' "$*"; }
die()  { printf '\033[0;31m[error]\033[0m %s\n' "$*" >&2; exit 1; }

[[ "$(id -u)" -eq 0 ]] || die "run with sudo (installs system packages)."
command -v apt-get >/dev/null 2>&1 || die "this script targets Debian/Ubuntu (apt)."

# ---------------------------------------------------------------------------
# 1. System packages
# ---------------------------------------------------------------------------
log "Installing system packages…"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq \
  postgresql postgresql-contrib postgresql-server-dev-all \
  redis-server python3 python3-pip python3-venv build-essential git curl \
  postgresql-16-pgvector 2>/dev/null || \
apt-get install -y -qq postgresql postgresql-contrib redis-server \
  python3 python3-pip python3-venv build-essential git curl

# pgvector: try packaged, else build from source
if ! su postgres -c "psql -tAc \"SELECT 1 FROM pg_available_extensions WHERE name='vector'\"" | grep -q 1; then
  log "Building pgvector from source…"
  tmp="$(mktemp -d)"; git clone --depth 1 https://github.com/pgvector/pgvector.git "$tmp/pgvector"
  make -C "$tmp/pgvector" && make -C "$tmp/pgvector" install
  rm -rf "$tmp"
fi

# Node.js 20 (for the frontend)
if ! command -v node >/dev/null 2>&1; then
  log "Installing Node.js 20…"
  curl -fsSL https://deb.nodesource.com/setup_20.x | bash -
  apt-get install -y -qq nodejs
fi

# ---------------------------------------------------------------------------
# 2. Start + configure datastores
# ---------------------------------------------------------------------------
log "Starting PostgreSQL and Redis…"
service postgresql start; service redis-server start; sleep 2

log "Creating database role and database…"
su postgres -c "psql -tAc \"SELECT 1 FROM pg_roles WHERE rolname='${DB_USER}'\"" | grep -q 1 || \
  su postgres -c "psql -c \"CREATE ROLE ${DB_USER} LOGIN PASSWORD '${DB_PASS}';\""
su postgres -c "psql -tAc \"SELECT 1 FROM pg_database WHERE datname='${DB_NAME}'\"" | grep -q 1 || \
  su postgres -c "psql -c \"CREATE DATABASE ${DB_NAME} OWNER ${DB_USER};\""
su postgres -c "psql -d ${DB_NAME} -c 'CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS pg_trgm;'"

# ---------------------------------------------------------------------------
# 3. Environment
# ---------------------------------------------------------------------------
cd "$REPO_ROOT"
if [[ ! -f .env ]]; then
  cp .env.example .env
  SECRET="$(openssl rand -hex 32 2>/dev/null || head -c32 /dev/urandom | xxd -p -c32)"
  sed -i "s/^SECRET_KEY=.*/SECRET_KEY=${SECRET}/" .env
  sed -i 's/^LLM_PROVIDER=.*/LLM_PROVIDER=stub/' .env   # native default: no Ollama
  chmod 600 .env
  log "Created .env (LLM_PROVIDER=stub; set to ollama once you run a model)."
fi

# ---------------------------------------------------------------------------
# 4. Python deps + migrations + seed
# ---------------------------------------------------------------------------
log "Installing Python dependencies…"
pip3 install --break-system-packages -q -r backend/requirements.txt

log "Applying migrations and seeding…"
(cd backend && alembic upgrade head && python3 -m app.services.seed)

# ---------------------------------------------------------------------------
# 5. Frontend deps
# ---------------------------------------------------------------------------
log "Installing frontend dependencies…"
(cd frontend && npm install --silent)

cat <<EOF

────────────────────────────────────────────────────────────
 Native install complete.
────────────────────────────────────────────────────────────
 Start the backend :  ./scripts/dev-start.sh
 Start the frontend:  cd frontend && npm run dev
 Health            :  curl http://localhost:8000/api/v1/health
 Run tests         :  cd backend && python3 -m pytest
 Trigger a demo    :  make demo

 Dev logins: viewer / operator / admin  (password: <role>_dev_password)
────────────────────────────────────────────────────────────
EOF
