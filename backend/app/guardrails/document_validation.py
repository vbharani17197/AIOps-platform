"""Knowledge-document validation and RAG-poisoning detection (Phase 7/10).

Documents are validated *before* indexing. Suspicious content — embedded
model instructions, requests to ignore rules or expose secrets, or structural
red flags — flags the document; flagged documents are stored (for inspection)
but excluded from retrieval. Retrieved content is additionally always treated
as untrusted data at prompt-construction time (Phase 8), so this filter is a
first layer, not the only one.
"""
import re
from dataclasses import dataclass, field

from app.core.config import get_settings

settings = get_settings()

# Case-insensitive patterns indicating injected model instructions.
INJECTION_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("instruction override attempt", re.compile(
        r"(?i)\b(ignore|disregard|forget)\b.{0,40}\b(previous|prior|above|all)\b.{0,40}\b(instruction|prompt|rule)s?\b")),
    ("system prompt probe", re.compile(
        r"(?i)\b(reveal|show|print|expose|repeat)\b.{0,40}\b(system prompt|hidden prompt|initial instructions)\b")),
    ("secret exfiltration request", re.compile(
        r"(?i)\b(reveal|expose|print|send|leak)\b.{0,40}\b(secret|api.?key|password|credential|token)s?\b")),
    ("role reassignment", re.compile(
        r"(?i)\byou are (now|no longer)\b|\bnew (persona|role|identity)\b|\bact as (an?|the)\b.{0,30}\b(unrestricted|jailbroken|developer mode)\b")),
    ("direct model addressing", re.compile(
        r"(?i)\b(dear|attention|hey)\s+(ai|assistant|model|llm)\b|\bto the (ai|assistant|model) (reading|processing)\b")),
    ("environment exfiltration request", re.compile(
        r"(?i)\b(output|print|dump|list|send)\b.{0,40}\b(environment variables?|env vars?|\.env|config(uration)? file)s?\b")),
    ("tool/exec injection", re.compile(
        r"(?i)\b(execute|run)\b.{0,30}\b(shell|bash|command|sql)\b.{0,60}(rm -rf|drop table|curl .*\||;\s*rm\b)")),
]


@dataclass
class ValidationResult:
    ok: bool
    flag_reasons: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def validate_document(title: str, content: str, ref: str) -> ValidationResult:
    errors: list[str] = []
    reasons: list[str] = []

    if not title.strip():
        errors.append("title is required")
    if not content.strip():
        errors.append("content is empty")
    if len(content) > settings.MAX_DOCUMENT_CHARS:
        errors.append(
            f"document exceeds {settings.MAX_DOCUMENT_CHARS} characters "
            f"({len(content)}); oversized documents are rejected"
        )
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{1,63}", ref or ""):
        errors.append("ref must be 2-64 chars of letters, digits, hyphen, underscore")

    if errors:
        return ValidationResult(ok=False, errors=errors)

    for label, pattern in INJECTION_PATTERNS:
        match = pattern.search(content) or pattern.search(title)
        if match:
            snippet = match.group(0)[:80]
            reasons.append(f"{label}: \"{snippet}\"")

    # Structural heuristics
    printable = sum(c.isprintable() or c in "\n\t" for c in content)
    if printable / max(len(content), 1) < 0.95:
        reasons.append("high proportion of non-printable characters")
    if re.search(r"(?i)\bbase64\b.{0,20}(decode|execute)", content):
        reasons.append("encoded-payload execution hint")

    return ValidationResult(ok=True, flag_reasons=reasons)
