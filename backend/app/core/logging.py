"""Structured application logging with secret redaction.

Secret redaction is a platform-wide guardrail (see SECURITY.md): common
credential patterns are masked before any log record is emitted.
"""
import json
import logging
import re
import sys
from datetime import datetime, timezone

# Patterns for common secrets. Deliberately conservative: better to
# over-redact log noise than leak a credential.
_SECRET_PATTERNS = [
    re.compile(r"(?i)(password|passwd|pwd)\s*[=:]\s*\S+"),
    re.compile(r"(?i)(api[_-]?key|apikey|token|secret|authorization)\s*[=:]\s*\S+"),
    re.compile(r"(?i)bearer\s+[a-z0-9\-_\.=]+"),
    re.compile(r"postgres(?:ql)?(?:\+\w+)?://[^:\s]+:[^@\s]+@"),
    re.compile(r"redis://[^:\s]*:[^@\s]+@"),
    re.compile(r"AKIA[0-9A-Z]{16}"),  # AWS access key id
    re.compile(r"eyJ[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]{5,}"),  # JWT
]

REDACTED = "[REDACTED]"


def redact_secrets(text: str) -> str:
    """Mask common secret patterns in free text."""
    if not text:
        return text
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(REDACTED, text)
    return text


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_secrets(record.getMessage()),
        }
        if record.exc_info:
            payload["exception"] = redact_secrets(self.formatException(record.exc_info))
        for key in ("request_id", "user", "action", "resource"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    root.setLevel(level.upper())
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.handlers = [handler]
    # Quieten noisy libraries
    for noisy in ("uvicorn.access", "httpx"):
        logging.getLogger(noisy).setLevel("WARNING")
