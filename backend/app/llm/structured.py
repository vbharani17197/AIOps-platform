"""Structured LLM output handling (Phase 8).

generate_structured() enforces: extract JSON → validate against the Pydantic
schema → on failure, one repair round-trip per retry with the validation
errors quoted back → controlled StructuredOutputError when retries exhaust.
Malformed model output can therefore never crash the platform or leak
unvalidated content to callers.
"""
import json
import logging
import re
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from app.core.config import get_settings
from app.llm.provider import LLMMessage, LLMOptions, LLMProvider

logger = logging.getLogger(__name__)
settings = get_settings()

T = TypeVar("T", bound=BaseModel)


class StructuredOutputError(Exception):
    """The provider could not produce schema-valid output within retry limits."""

    def __init__(self, attempts: int, last_error: str):
        self.attempts = attempts
        self.last_error = last_error
        super().__init__(f"invalid structured output after {attempts} attempt(s): {last_error[:300]}")


_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def extract_json(text: str) -> str:
    """Best-effort safe extraction of a JSON object from model text."""
    text = text.strip()
    if m := _FENCE_RE.search(text):
        text = m.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("no JSON object found in output")
    return text[start : end + 1]


def generate_structured(
    provider: LLMProvider,
    messages: list[LLMMessage],
    schema: type[T],
    options: LLMOptions | None = None,
    max_retries: int | None = None,
) -> T:
    max_retries = settings.LLM_MAX_RETRIES if max_retries is None else max_retries
    convo = list(messages)
    last_error = "no attempts made"

    for attempt in range(1, max_retries + 2):  # initial call + retries
        raw = provider.generate(convo, options)
        try:
            candidate = extract_json(raw)
            return schema.model_validate_json(candidate)
        except (ValueError, ValidationError, json.JSONDecodeError) as exc:
            last_error = str(exc)
            logger.warning(
                "structured output invalid (attempt %d/%d, schema=%s): %s",
                attempt, max_retries + 1, schema.__name__, last_error[:200],
            )
            # Repair round-trip: quote the errors back, demand corrected JSON.
            convo = convo + [
                LLMMessage(role="assistant", content=raw[:4000]),
                LLMMessage(
                    role="user",
                    content=(
                        "The previous response was not valid for the required schema. "
                        f"Validation errors:\n{last_error[:1500]}\n\n"
                        "Respond again with ONLY the corrected single JSON object. "
                        "Do not include any text outside the JSON."
                    ),
                ),
            ]

    raise StructuredOutputError(attempts=max_retries + 1, last_error=last_error)
