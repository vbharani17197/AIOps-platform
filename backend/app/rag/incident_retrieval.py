"""Knowledge-base seeding and incident-driven retrieval (Phase 7).

- seed_knowledge: loads sample runbooks and historical incidents through the
  full validated ingestion path (same as user uploads — no side door).
- retrieve_for_incident: builds a retrieval query from an incident's actual
  signals and returns similar historical incidents and relevant runbooks with
  citations, logging the retrieval against the incident.
"""
import json
import logging
from pathlib import Path

from sqlalchemy.orm import Session

from app.models.incident import Incident
from app.models.knowledge import DocType
from app.rag.service import RetrievedChunk, hybrid_search, ingest_document

logger = logging.getLogger(__name__)

SAMPLE_DIRS = [
    Path(__file__).resolve().parents[3] / "sample_data" / "runbooks",
    Path(__file__).resolve().parents[3] / "sample_data" / "incidents",
]


def seed_knowledge(db: Session) -> dict:
    loaded, failed = 0, []
    for directory in SAMPLE_DIRS:
        if not directory.exists():
            continue
        for path in sorted(directory.glob("*.json")):
            data = json.loads(path.read_text())
            try:
                ingest_document(
                    db,
                    ref=data["ref"],
                    title=data["title"],
                    doc_type=DocType(data["doc_type"]),
                    content=data["content"],
                    services=data.get("services", []),
                    tags=data.get("tags", []),
                    source=f"sample_data/{path.name}",
                    meta=data.get("meta", {}),
                )
                loaded += 1
            except Exception as exc:  # report, never silently swallow
                logger.error("failed to ingest %s: %s", path.name, exc)
                failed.append({"file": path.name, "error": str(exc)})
    return {"loaded": loaded, "failed": failed}


def build_incident_query(incident: Incident, db: Session | None = None) -> str:
    """Compose a retrieval query from the incident's real signals.

    Includes the suspected origin and the metric names that actually alerted on
    it, so cause-oriented runbooks (e.g. a CPU runbook for a CPU-saturation
    incident) rank alongside symptom-oriented ones. Alert titles tend to
    describe downstream symptoms (latency, 5xx), so without the origin metrics
    the query skews toward symptom runbooks.
    """
    parts = [incident.title]
    parts += [a.title for a in incident.alerts[:8]]
    origin_metrics: list[str] = []
    if incident.suspected_origin:
        parts.append(f"root cause at {incident.suspected_origin}")
        for a in incident.alerts:
            if a.service == incident.suspected_origin:
                origin_metrics += list(a.metric_evidence.keys())
        for m in dict.fromkeys(origin_metrics):  # dedupe, keep order
            parts.append(m.replace("_", " "))
    parts += incident.affected_services[:6]
    return " ; ".join(parts)[:1000]


def retrieve_for_incident(
    db: Session, incident: Incident, top_k: int = 4, requested_by: str = "system"
) -> dict[str, list[RetrievedChunk]]:
    query = build_incident_query(incident)
    similar_incidents = hybrid_search(
        db,
        query,
        top_k=top_k,
        doc_type=DocType.HISTORICAL_INCIDENT,
        incident_id=incident.id,
        requested_by=requested_by,
    )
    runbooks = hybrid_search(
        db,
        query,
        top_k=top_k,
        doc_type=DocType.RUNBOOK,
        incident_id=incident.id,
        requested_by=requested_by,
    )
    return {"query": query, "similar_incidents": similar_incidents, "runbooks": runbooks}
