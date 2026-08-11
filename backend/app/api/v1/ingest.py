"""Ingestion APIs.

POST /api/v1/ingest/logs     — single object or list (batch)
POST /api/v1/ingest/metrics  — single object or list (batch)

Sandbox note: ingestion endpoints are unauthenticated so telemetry agents and
the synthetic generator can post freely in the demo environment. For real
deployments put them behind an ingest token or network policy (SECURITY.md).
"""
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.ingestion.schemas import BatchIngestResult
from app.ingestion.service import ingest_logs, ingest_metrics

router = APIRouter(prefix="/ingest", tags=["ingestion"])
settings = get_settings()


def _as_batch(payload: Any) -> list[dict]:
    if isinstance(payload, dict):
        return [payload]
    if isinstance(payload, list):
        if len(payload) == 0:
            raise HTTPException(status_code=422, detail="empty batch")
        if len(payload) > settings.MAX_BATCH_EVENTS:
            raise HTTPException(
                status_code=413,
                detail=f"batch exceeds maximum of {settings.MAX_BATCH_EVENTS} records",
            )
        if not all(isinstance(item, dict) for item in payload):
            raise HTTPException(status_code=422, detail="batch items must be objects")
        return payload
    raise HTTPException(status_code=422, detail="payload must be an object or a list of objects")


@router.post("/logs", response_model=BatchIngestResult)
def post_logs(payload: Any = Body(...), db: Session = Depends(get_db)) -> BatchIngestResult:
    return ingest_logs(db, _as_batch(payload))


@router.post("/metrics", response_model=BatchIngestResult)
def post_metrics(payload: Any = Body(...), db: Session = Depends(get_db)) -> BatchIngestResult:
    return ingest_metrics(db, _as_batch(payload))
