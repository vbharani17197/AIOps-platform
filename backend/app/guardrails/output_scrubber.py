"""AI output scrubbing (Phase 10).

Even with grounded prompts, a model could echo secret-shaped strings it saw
in raw telemetry or invent credential-looking text. Every AI-generated
content structure is recursively scrubbed with the platform's secret
patterns before storage or return — the same redaction applied to logs and
audit metadata, giving one consistent policy: secrets never leave the
platform through any output channel.
"""
from typing import Any

from app.core.logging import redact_secrets


def scrub_output(value: Any) -> Any:
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, dict):
        return {k: scrub_output(v) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub_output(v) for v in value]
    return value
