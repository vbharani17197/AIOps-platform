"""Ingestion service: validates, normalizes, deduplicates, persists telemetry.

Duplicate handling: canonical fingerprints + INSERT .. ON CONFLICT DO NOTHING
on the unique fingerprint index, so redelivery is idempotent and cheap.
Partial batches: valid records are stored; invalid ones are reported with
their index and reason (no silent drops, no whole-batch failure).
"""
import logging
from typing import Any, Type

from pydantic import BaseModel, ValidationError
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.ingestion.schemas import BatchIngestResult, LogEventIn, MetricPointIn
from app.models.telemetry import LogEvent, MetricPoint

logger = logging.getLogger(__name__)


def _ingest(
    db: Session,
    raw_records: list[dict[str, Any]],
    schema: Type[BaseModel],
    table,
) -> BatchIngestResult:
    rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    seen_fingerprints: set[str] = set()
    intra_batch_dupes = 0

    for idx, raw in enumerate(raw_records):
        try:
            record = schema.model_validate(raw)
        except ValidationError as exc:
            errors.append(
                {
                    "index": idx,
                    "reasons": [
                        f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
                    ],
                }
            )
            continue
        row = record.canonical()
        if row["fingerprint"] in seen_fingerprints:
            intra_batch_dupes += 1
            continue
        seen_fingerprints.add(row["fingerprint"])
        rows.append(row)

    inserted = 0
    if rows:
        stmt = pg_insert(table).values(rows).on_conflict_do_nothing(index_elements=["fingerprint"])
        result = db.execute(stmt)
        db.commit()
        inserted = result.rowcount or 0

    duplicates = (len(rows) - inserted) + intra_batch_dupes
    outcome = BatchIngestResult(
        accepted=inserted, duplicates=duplicates, rejected=len(errors), errors=errors
    )
    if errors:
        logger.warning(
            "ingestion rejected %d/%d records (table=%s)",
            len(errors),
            len(raw_records),
            table.__tablename__,
        )
    return outcome


def ingest_logs(db: Session, raw_records: list[dict[str, Any]]) -> BatchIngestResult:
    return _ingest(db, raw_records, LogEventIn, LogEvent)


def ingest_metrics(db: Session, raw_records: list[dict[str, Any]]) -> BatchIngestResult:
    return _ingest(db, raw_records, MetricPointIn, MetricPoint)
