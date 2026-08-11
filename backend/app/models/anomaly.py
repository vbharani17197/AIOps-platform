"""Anomaly model (Phase 4) and the platform-wide Severity enum.

Severity is defined here once and reused by alerts and incidents in later
phases, so severity semantics stay consistent across the pipeline.
"""
import enum
from datetime import datetime

from sqlalchemy import DateTime, Enum, Float, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.base import TimestampMixin, UUIDPrimaryKeyMixin


class Severity(str, enum.Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class Anomaly(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A single anomalous metric observation, with its full explanation.

    Fingerprint (detector|service|metric|env|timestamp) makes detection runs
    idempotent: re-running over an already-analysed window is a no-op.
    """

    __tablename__ = "anomalies"
    __table_args__ = (
        Index("uq_anomalies_fingerprint", "fingerprint", unique=True),
        Index("ix_anomalies_service_metric_ts", "service", "metric_name", "timestamp"),
        Index("ix_anomalies_severity_ts", "severity", "timestamp"),
    )

    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    service: Mapped[str] = mapped_column(String(128), nullable=False)
    metric_name: Mapped[str] = mapped_column(String(128), nullable=False)
    environment: Mapped[str] = mapped_column(String(32), nullable=False, default="production")

    observed_value: Mapped[float] = mapped_column(Float, nullable=False)
    baseline_value: Mapped[float] = mapped_column(Float, nullable=False)
    expected_lower: Mapped[float] = mapped_column(Float, nullable=False)
    expected_upper: Mapped[float] = mapped_column(Float, nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)

    detector: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[Severity] = mapped_column(Enum(Severity, name="severity"), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
