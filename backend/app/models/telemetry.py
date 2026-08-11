"""Telemetry models: canonical log events and metric points (Phase 2).

Idempotency: every record carries a deterministic SHA-256 `fingerprint`
computed from its canonical identity fields. A unique index on the
fingerprint lets ingestion use INSERT .. ON CONFLICT DO NOTHING, so
re-delivered events are dropped instead of duplicated.
"""
import enum
from datetime import datetime

from sqlalchemy import DateTime, Enum, Float, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.base import TimestampMixin, UUIDPrimaryKeyMixin


class LogSeverity(str, enum.Enum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class LogEvent(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "log_events"
    __table_args__ = (
        Index("uq_log_events_fingerprint", "fingerprint", unique=True),
        Index("ix_log_events_service_ts", "service", "timestamp"),
        Index("ix_log_events_severity_ts", "severity", "timestamp"),
        # Trigram index for fast ILIKE message search (postgres log-search backend).
        Index(
            "ix_log_events_message_trgm",
            "message",
            postgresql_using="gin",
            postgresql_ops={"message": "gin_trgm_ops"},
        ),
    )

    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    service: Mapped[str] = mapped_column(String(128), nullable=False)
    environment: Mapped[str] = mapped_column(String(32), nullable=False, default="production")
    severity: Mapped[LogSeverity] = mapped_column(
        Enum(LogSeverity, name="log_severity"), nullable=False
    )
    host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    trace_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    correlation_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    meta: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)


class MetricPoint(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "metric_points"
    __table_args__ = (
        Index("uq_metric_points_fingerprint", "fingerprint", unique=True),
        Index("ix_metric_points_name_service_ts", "name", "service", "timestamp"),
    )

    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    service: Mapped[str] = mapped_column(String(128), nullable=False)
    environment: Mapped[str] = mapped_column(String(32), nullable=False, default="production")
    value: Mapped[float] = mapped_column(Float, nullable=False)
    labels: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
