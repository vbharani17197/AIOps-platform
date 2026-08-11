"""Import every model module so SQLAlchemy metadata is always complete,
regardless of entry point (app, worker, script, alembic)."""
from app.models import ai, anomaly, audit, core, incident, knowledge, evaluation, feedback, remediation, telemetry  # noqa: F401
