"""Platform health endpoint: reports component-level status."""
import logging

import redis as redis_lib
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])
settings = get_settings()


class ComponentHealth(BaseModel):
    status: str
    detail: str = ""


class HealthResponse(BaseModel):
    status: str
    environment: str
    components: dict[str, ComponentHealth]


@router.get("/health", response_model=HealthResponse)
def health(db: Session = Depends(get_db)) -> HealthResponse:
    components: dict[str, ComponentHealth] = {}

    try:
        db.execute(text("SELECT 1"))
        components["postgres"] = ComponentHealth(status="up")
    except Exception as exc:  # pragma: no cover - exercised via integration env
        logger.error("postgres health check failed: %s", exc)
        components["postgres"] = ComponentHealth(status="down", detail=type(exc).__name__)

    try:
        client = redis_lib.Redis.from_url(settings.REDIS_URL, socket_connect_timeout=2)
        client.ping()
        components["redis"] = ComponentHealth(status="up")
    except Exception as exc:
        logger.error("redis health check failed: %s", exc)
        components["redis"] = ComponentHealth(status="down", detail=type(exc).__name__)

    overall = "ok" if all(c.status == "up" for c in components.values()) else "degraded"
    return HealthResponse(status=overall, environment=settings.APP_ENV, components=components)
