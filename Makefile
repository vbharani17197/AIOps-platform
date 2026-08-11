.PHONY: setup start stop restart logs test lint seed demo evaluate clean migrate frontend-dev

# Native development (this machine). For containers see infrastructure/docker-compose.yml.

install:          ## Automated Docker install (profile=core|ai|observability|full)
	sudo ./scripts/install.sh --profile $(or $(profile),core)

install-native:   ## Automated native (non-Docker) install
	sudo ./scripts/install-native.sh

setup:            ## Install backend deps, run migrations, seed dev data
	pip install --break-system-packages -r backend/requirements.txt
	cd frontend && npm install
	cd backend && alembic upgrade head
	cd backend && python -m app.services.seed

start:            ## Start backend API (foreground)
	cd backend && uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

frontend-dev:     ## Start frontend dev server
	cd frontend && npm run dev

stop:             ## Stop background dev services (postgres/redis stay up)
	-pkill -f "uvicorn app.main:app"

restart: stop start

logs:             ## Tail backend logs when run via scripts/dev-start.sh
	tail -f /tmp/aiops-backend.log

migrate:          ## Apply database migrations
	cd backend && alembic upgrade head

seed:             ## Seed dev users and demo topology
	cd backend && python -m app.services.seed

test:             ## Run backend test suite
	cd backend && python -m pytest

lint:             ## Syntax check all backend sources
	cd backend && python -m compileall -q app tests

demo:             ## (Phase 3+) trigger a demo incident scenario
	cd backend && python -m app.observability.generator --scenario B --minutes 20

evaluate:         ## (Phase 13+) run offline evaluation
	cd backend && python -m app.api.v1.evaluation

clean:
	find . -name __pycache__ -type d -exec rm -rf {} + 2>/dev/null; true
