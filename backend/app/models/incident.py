"""Alert and Incident models (Phase 5).

An Alert aggregates evidence (anomalies, logs, traces) for one symptom on one
service. Deduplication works through `dedupe_key`: while an alert for the same
(rule, service, metric) is still OPEN, new evidence merges into it instead of
creating alert storms.

An Incident is created from a correlated alert group; `correlation_reasons`
records, in plain language, why the group was formed. Alerts link to their
incident via `incident_id` (a 1:N relationship — an alert belongs to at most
one incident — so a separate association table would add nothing).
"""
import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.models.anomaly import Severity
from app.models.base import TimestampMixin, UUIDPrimaryKeyMixin


class AlertStatus(str, enum.Enum):
    OPEN = "OPEN"
    CORRELATED = "CORRELATED"
    RESOLVED = "RESOLVED"
    SUPPRESSED = "SUPPRESSED"


class IncidentStatus(str, enum.Enum):
    OPEN = "OPEN"
    INVESTIGATING = "INVESTIGATING"
    MITIGATING = "MITIGATING"
    RESOLVED = "RESOLVED"
    CLOSED = "CLOSED"


class Alert(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "alerts"
    __table_args__ = (
        Index("ix_alerts_dedupe_status", "dedupe_key", "status"),
        Index("ix_alerts_service_ts", "service", "first_seen"),
    )

    title: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source: Mapped[str] = mapped_column(String(32), nullable=False)  # anomaly_rule | log_pattern
    rule: Mapped[str] = mapped_column(String(128), nullable=False)
    service: Mapped[str] = mapped_column(String(128), nullable=False)
    environment: Mapped[str] = mapped_column(String(32), nullable=False, default="production")
    severity: Mapped[Severity] = mapped_column(Enum(Severity, name="severity", create_type=False), nullable=False)
    status: Mapped[AlertStatus] = mapped_column(
        Enum(AlertStatus, name="alert_status"), nullable=False, default=AlertStatus.OPEN
    )

    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    dedupe_key: Mapped[str] = mapped_column(String(256), nullable=False)
    anomaly_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    log_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    trace_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    metric_evidence: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    meta: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("incidents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    incident: Mapped["Incident | None"] = relationship("Incident", back_populates="alerts")


class Incident(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "incidents"

    title: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    severity: Mapped[Severity] = mapped_column(Enum(Severity, name="severity", create_type=False), nullable=False)
    status: Mapped[IncidentStatus] = mapped_column(
        Enum(IncidentStatus, name="incident_status"), nullable=False, default=IncidentStatus.OPEN
    )
    environment: Mapped[str] = mapped_column(String(32), nullable=False, default="production")

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    affected_services: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    suspected_origin: Mapped[str | None] = mapped_column(String(128), nullable=True)
    correlation_reasons: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    meta: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    alerts: Mapped[list[Alert]] = relationship("Alert", back_populates="incident")
