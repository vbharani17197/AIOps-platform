"""Ingestion schemas: validation and normalization to the canonical schema.

Design rules (see requirements):
- malformed records are rejected safely and reported per-record;
- severity strings from common logging ecosystems are normalized;
- oversized fields are rejected (guardrail against resource abuse);
- fingerprints make ingestion idempotent.
"""
import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.core.config import get_settings
from app.models.telemetry import LogSeverity

settings = get_settings()

_SEVERITY_ALIASES = {
    "debug": LogSeverity.DEBUG,
    "trace": LogSeverity.DEBUG,
    "info": LogSeverity.INFO,
    "notice": LogSeverity.INFO,
    "warn": LogSeverity.WARNING,
    "warning": LogSeverity.WARNING,
    "err": LogSeverity.ERROR,
    "error": LogSeverity.ERROR,
    "fatal": LogSeverity.CRITICAL,
    "critical": LogSeverity.CRITICAL,
    "crit": LogSeverity.CRITICAL,
    "emerg": LogSeverity.CRITICAL,
}

_ENVIRONMENTS = {"production", "staging", "development", "sandbox", "test", "eval"}


def _ensure_utc(ts: datetime) -> datetime:
    """Normalize timestamps to timezone-aware UTC."""
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


class LogEventIn(BaseModel):
    """A single inbound log record (pre-normalization)."""

    timestamp: datetime
    service: str = Field(min_length=1, max_length=128)
    environment: str = Field(default="production", max_length=32)
    severity: str = Field(min_length=1, max_length=16)
    host: str | None = Field(default=None, max_length=255)
    trace_id: str | None = Field(default=None, max_length=128)
    correlation_id: str | None = Field(default=None, max_length=128)
    message: str = Field(min_length=1)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("message")
    @classmethod
    def message_size_limit(cls, v: str) -> str:
        if len(v) > settings.MAX_LOG_MESSAGE_CHARS:
            raise ValueError(f"message exceeds {settings.MAX_LOG_MESSAGE_CHARS} characters")
        return v

    @field_validator("severity")
    @classmethod
    def normalize_severity(cls, v: str) -> str:
        norm = _SEVERITY_ALIASES.get(v.strip().lower())
        if norm is None:
            raise ValueError(f"unknown severity '{v}'")
        return norm.value

    @field_validator("environment")
    @classmethod
    def normalize_environment(cls, v: str) -> str:
        env = v.strip().lower()
        if env not in _ENVIRONMENTS:
            raise ValueError(f"unknown environment '{v}'")
        return env

    @field_validator("service")
    @classmethod
    def normalize_service(cls, v: str) -> str:
        return v.strip().lower()

    @field_validator("metadata")
    @classmethod
    def metadata_size_limit(cls, v: dict) -> dict:
        if len(json.dumps(v, default=str)) > 16_384:
            raise ValueError("metadata exceeds 16KB")
        return v

    def canonical(self) -> dict[str, Any]:
        """Return the canonical record dict, including its fingerprint."""
        ts = _ensure_utc(self.timestamp)
        identity = "|".join(
            [
                ts.isoformat(),
                self.service,
                self.severity,
                self.host or "",
                self.trace_id or "",
                self.message,
            ]
        )
        return {
            "timestamp": ts,
            "service": self.service,
            "environment": self.environment,
            "severity": self.severity,
            "host": self.host,
            "trace_id": self.trace_id,
            "correlation_id": self.correlation_id,
            "message": self.message,
            "meta": self.metadata,
            "fingerprint": hashlib.sha256(identity.encode()).hexdigest(),
        }


class MetricPointIn(BaseModel):
    """A single inbound time-series metric sample."""

    timestamp: datetime
    name: str = Field(min_length=1, max_length=128)
    service: str = Field(min_length=1, max_length=128)
    environment: str = Field(default="production", max_length=32)
    value: float
    labels: dict[str, str] = Field(default_factory=dict)

    @field_validator("value")
    @classmethod
    def value_finite(cls, v: float) -> float:
        if v != v or v in (float("inf"), float("-inf")):
            raise ValueError("value must be finite")
        return v

    @field_validator("name", "service")
    @classmethod
    def normalize_names(cls, v: str) -> str:
        return v.strip().lower()

    @field_validator("environment")
    @classmethod
    def normalize_environment(cls, v: str) -> str:
        env = v.strip().lower()
        if env not in _ENVIRONMENTS:
            raise ValueError(f"unknown environment '{v}'")
        return env

    @field_validator("labels")
    @classmethod
    def labels_limit(cls, v: dict) -> dict:
        if len(v) > 32:
            raise ValueError("too many labels (max 32)")
        return v

    def canonical(self) -> dict[str, Any]:
        ts = _ensure_utc(self.timestamp)
        label_key = json.dumps(self.labels, sort_keys=True)
        identity = "|".join([ts.isoformat(), self.name, self.service, label_key, repr(self.value)])
        return {
            "timestamp": ts,
            "name": self.name,
            "service": self.service,
            "environment": self.environment,
            "value": self.value,
            "labels": self.labels,
            "fingerprint": hashlib.sha256(identity.encode()).hexdigest(),
        }


class BatchIngestResult(BaseModel):
    """Per-batch ingestion outcome. Rejected records are reported, not dropped silently."""

    accepted: int
    duplicates: int
    rejected: int
    errors: list[dict[str, Any]] = Field(default_factory=list)
