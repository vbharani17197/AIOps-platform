# Troubleshooting

## Health check fails / backend won't start

```bash
docker compose -f infrastructure/docker-compose.yml logs backend
```

- **`connection refused` to postgres/redis** — the datastore isn't up yet or
  the `.env` URLs still point at `localhost` instead of the compose service
  names. In Docker, `DATABASE_URL` must use `@postgres:5432` and `REDIS_URL`
  must use `redis://redis:6379`. Re-run the installer or fix `.env` and
  `up -d` again.
- **`relation does not exist`** — migrations haven't run:
  `docker compose ... exec backend alembic upgrade head`.

## Dashboard loads but shows no data

- You haven't seeded or triggered a scenario yet:
  ```bash
  docker compose ... exec backend python -m app.services.seed
  docker compose ... exec backend python -m app.observability.generator \
    --scenario B --minutes 30 --run-pipeline
  ```
- The frontend can't reach the API — confirm `http://<host>:8000/api/v1/health`
  responds and that port 8000 is open.

## Login fails

- Use the seeded dev logins: `viewer` / `operator` / `admin`, password
  `<role>_dev_password`. If you changed `SECRET_KEY` after logging in, existing
  tokens are invalidated — sign in again.

## AI features return 503 "LLM provider unavailable"

- Expected when `LLM_PROVIDER=ollama` but the model isn't ready. Either pull the
  model (`docker compose ... exec ollama ollama pull llama3.1:8b`) or switch to
  the stub for a no-LLM demo (`LLM_PROVIDER=stub` in `.env`, then restart the
  backend). The **core** pipeline (detection, alerting, correlation, incidents)
  is unaffected by LLM availability by design.

## AI features return 502 "invalid output after retries"

- The model returned malformed JSON repeatedly. With Ollama, try a more capable
  model. The platform fails safe here — nothing partial is stored.

## Ollama is slow or OOM-kills

- `llama3.1:8b` needs ~8 GB RAM. On smaller VMs use a smaller model
  (`ollama pull llama3.2:3b` and set `LLM_MODEL=llama3.2:3b`) or run the `core`
  profile with the stub provider.

## Anomaly detection finds nothing

- The detection window may not cover your generated data. When calling the API,
  pass a `start` that predates the scenario, or use `--run-pipeline` on the
  generator which sets the window automatically.

## Port already in use

- Something else holds 8080/8000/5432/6379. Stop it, or remap the host port in
  `infrastructure/docker-compose.yml` (e.g. `"18080:80"`).

## Native install: pgvector or bcrypt errors

- **pgvector missing** — the native installer builds it from source; ensure
  `postgresql-server-dev-all` and `build-essential` are installed, then
  `CREATE EXTENSION vector;` in the `aiops` database.
- **bcrypt/passlib errors** — the platform uses `bcrypt` directly; make sure
  `pip install --break-system-packages -r backend/requirements.txt` completed.

## Tests fail intermittently on a tiny VM

- The suite spins up scenarios and the DB under load; on 1-vCPU boxes a
  background datastore can be starved. Ensure postgres/redis are running and
  re-run `python3 -m pytest`. Individual phase files pass in isolation.

## Reset everything

```bash
docker compose -f infrastructure/docker-compose.yml --profile full down -v
# then re-run the installer
```
`-v` removes the named volumes — this destroys all data.
