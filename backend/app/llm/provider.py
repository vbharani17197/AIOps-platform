"""LLM provider abstraction (Phase 8).

- LLMProvider protocol: `generate(messages, options) -> str`.
- OllamaProvider: real HTTP implementation against Ollama's /api/chat.
  Connection problems raise LLMUnavailable — callers convert this into a
  controlled degradation; the core AIOps pipeline never depends on it.
- StubLLMProvider: deterministic, offline provider producing schema-valid,
  context-grounded output. Used for CI and for sandboxes where Ollama cannot
  run. It is explicitly a stub: every response carries provider metadata so
  output can never be mistaken for a real model's analysis.
"""
import json
import logging
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Literal, Protocol

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()


@dataclass(frozen=True)
class LLMMessage:
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass
class LLMOptions:
    temperature: float = field(default_factory=lambda: settings.LLM_TEMPERATURE)
    max_tokens: int = field(default_factory=lambda: settings.LLM_MAX_TOKENS)
    timeout: int = field(default_factory=lambda: settings.LLM_TIMEOUT)


class LLMError(Exception):
    """The provider responded but the call failed (bad request, model error)."""


class LLMUnavailable(LLMError):
    """The provider cannot be reached. Callers must degrade gracefully."""


class LLMProvider(Protocol):
    name: str

    def generate(self, messages: list[LLMMessage], options: LLMOptions | None = None) -> str:
        ...  # pragma: no cover - protocol


class OllamaProvider:
    """Ollama chat-completions provider."""

    def __init__(self, base_url: str | None = None, model: str | None = None):
        self.base_url = (base_url or settings.LLM_BASE_URL).rstrip("/")
        self.model = model or settings.LLM_MODEL
        self.name = f"ollama:{self.model}"

    def generate(self, messages: list[LLMMessage], options: LLMOptions | None = None) -> str:
        opts = options or LLMOptions()
        payload = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": False,
            "options": {"temperature": opts.temperature, "num_predict": opts.max_tokens},
        }
        try:
            resp = httpx.post(f"{self.base_url}/api/chat", json=payload, timeout=opts.timeout)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout) as exc:
            raise LLMUnavailable(f"Ollama unreachable at {self.base_url}: {type(exc).__name__}") from exc
        if resp.status_code != 200:
            raise LLMError(f"Ollama returned HTTP {resp.status_code}: {resp.text[:300]}")
        try:
            data = resp.json()
            content = data["message"]["content"]
        except (json.JSONDecodeError, KeyError) as exc:
            raise LLMError(f"unexpected Ollama response shape: {exc}") from exc
        if not isinstance(content, str) or not content.strip():
            raise LLMError("Ollama returned empty content")
        return content

    def is_reachable(self) -> bool:
        try:
            return httpx.get(f"{self.base_url}/api/tags", timeout=3).status_code == 200
        except httpx.HTTPError:
            return False


class StubLLMProvider:
    """Deterministic offline provider.

    Reads the schema marker and the labelled context sections our prompts
    always include, and produces valid, grounded JSON: it only references
    services and citations that actually appear in the provided context —
    the stub cannot hallucinate by construction.
    """

    name = "stub:deterministic"

    _SCHEMA_RE = re.compile(r"OUTPUT_SCHEMA:\s*([a-z_]+)")
    _SERVICES_RE = re.compile(r"affected services:\s*([a-z0-9_, -]+)", re.I)
    _CITE_RE = re.compile(r"\[([A-Z]+-[A-Z0-9-]+)\]")
    _ORIGIN_RE = re.compile(r"suspected origin:\s*([a-z0-9_-]+)", re.I)

    def generate(self, messages: list[LLMMessage], options: LLMOptions | None = None) -> str:
        text = "\n".join(m.content for m in messages)
        schema = (self._SCHEMA_RE.search(text) or [None, "unknown"])[1]
        services = []
        if m := self._SERVICES_RE.search(text):
            services = [s.strip() for s in m.group(1).split(",") if s.strip()][:9]
        origin = (self._ORIGIN_RE.search(text) or [None, None])[1]
        citations = sorted(set(self._CITE_RE.findall(text)))[:6]

        if schema == "incident_summary":
            return json.dumps(self._summary(services, origin, citations))
        if schema == "rca":
            return json.dumps(self._rca(services, origin, citations))
        if schema == "remediation":
            return json.dumps(self._remediation(services, origin, citations))
        return json.dumps({"note": "stub provider", "schema": schema})

    @staticmethod
    def _summary(services, origin, citations):
        return {
            "executive_summary": (
                f"Degradation affecting {len(services)} service(s)"
                + (f", most likely originating at {origin}" if origin else "")
                + ". Generated by the deterministic stub provider from supplied evidence only."
            ),
            "technical_summary": (
                "Correlated alerts and anomalies indicate elevated errors/latency across "
                + (", ".join(services) if services else "the affected services")
                + (f"; dependency analysis points at {origin} as the deepest affected node." if origin else ".")
            ),
            "affected_services": services,
            "customer_impact": "Requests to dependent user-facing services may fail or slow down.",
            "timeline_summary": "See the incident timeline for the recorded sequence of signals and actions.",
            "key_evidence": [f"[{c}]" for c in citations] or ["correlated alert group evidence"],
            "uncertainties": [
                "Stub provider output: derived deterministically from supplied context, not model reasoning."
            ],
        }

    @staticmethod
    def _rca(services, origin, citations):
        primary = origin or (services[0] if services else "unknown-service")
        evidence = [f"[{c}]" for c in citations]
        return {
            "hypotheses": [
                {
                    "rank": 1,
                    "root_cause": f"Resource degradation at {primary} propagating to dependents",
                    "confidence": 0.6,
                    "supporting_evidence": evidence[:3] or ["correlated alert group"],
                    "contradicting_evidence": [],
                    "affected_services": services,
                    "reasoning_summary": (
                        f"{primary} is the most depended-upon service in the correlated group; "
                        "its anomalies precede or accompany downstream error/latency anomalies."
                    ),
                    "recommended_validation_steps": [
                        f"Inspect {primary} resource metrics against baseline",
                        "Confirm downstream errors reference the suspected dependency",
                    ],
                },
                {
                    "rank": 2,
                    "root_cause": "Recent change/deployment regression in an affected service",
                    "confidence": 0.25,
                    "supporting_evidence": evidence[3:5] or [],
                    "contradicting_evidence": ["no deployment marker found in supplied context"]
                    if "deployment" not in " ".join(evidence).lower() else [],
                    "affected_services": services,
                    "reasoning_summary": "Change-induced regressions are a common alternative cause.",
                    "recommended_validation_steps": ["Review recent deployments across affected services"],
                },
            ],
            "insufficient_evidence": not (services or citations),
            "missing_information": [] if (services or citations) else [
                "no affected services or retrieved evidence supplied in context"
            ],
        }

    @staticmethod
    def _remediation(services, origin, citations):
        primary = origin or (services[0] if services else "affected service")
        evidence = [f"[{c}]" for c in citations]
        return {
            "recommendations": [
                {
                    "title": f"Reset connection pool / restart {primary} (sandbox action)",
                    "description": f"Apply the allowlisted sandbox recovery action for {primary} "
                                   "to relieve the degraded resource.",
                    "reason": f"{primary} is the suspected origin of the correlated degradation.",
                    "supporting_evidence": evidence[:3] or ["correlated alert group"],
                    "risk_level": "LOW",
                    "requires_approval": True,
                    "validation_steps": [
                        f"Confirm {primary} metrics return toward baseline within 10 minutes",
                        "Confirm dependent-service error rates recover",
                    ],
                    "rollback_steps": ["No rollback required for a pool reset; monitor for recurrence"],
                }
            ]
        }


@lru_cache
def get_llm_provider() -> LLMProvider:
    if settings.LLM_PROVIDER == "stub":
        return StubLLMProvider()
    return OllamaProvider()
