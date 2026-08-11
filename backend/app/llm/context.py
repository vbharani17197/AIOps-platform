"""Incident context builder (Phase 8, spec Module 13).

Builds the structured, budgeted context handed to the LLM. Raw telemetry is
never dumped wholesale: each section is filtered, ranked, deduplicated,
truncated, and the whole context is held under a token budget (approximated
at 4 characters/token).

Log deduplication: messages are normalised (digits/hex/uuids masked) and
collapsed into patterns with occurrence counts — 200 copies of the same
error become one line with "×200".
"""
import re
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.incidents.service import get_evidence
from app.llm.prompts import wrap_untrusted
from app.models.incident import Incident
from app.rag.incident_retrieval import retrieve_for_incident

settings = get_settings()

CHARS_PER_TOKEN = 4


def estimate_tokens(text: str) -> int:
    return len(text) // CHARS_PER_TOKEN


_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
_HEX_RE = re.compile(r"\b[0-9a-f]{6,}\b", re.IGNORECASE)


def normalize_log_pattern(message: str) -> str:
    msg = _HEX_RE.sub("<hex>", message)
    msg = _NUM_RE.sub("<n>", msg)
    return msg[:300]


@dataclass
class BudgetedSection:
    label: str
    text: str


class IncidentContextBuilder:
    def __init__(self, db: Session, incident: Incident, token_budget: int | None = None):
        self.db = db
        self.incident = incident
        self.budget = token_budget or settings.CONTEXT_TOKEN_BUDGET

    def build(self, include_retrieval: bool = True) -> dict:
        """Return {'blocks': [wrapped strings], 'stats': {...}}."""
        evidence = get_evidence(self.db, self.incident)
        sections: list[BudgetedSection] = []

        # --- incident header (trusted platform data, still wrapped: it embeds
        #     alert titles derived from raw telemetry) ---
        header = (
            f"incident: {self.incident.title}\n"
            f"severity: {self.incident.severity.value} | status: {self.incident.status.value} | "
            f"environment: {self.incident.environment}\n"
            f"affected services: {', '.join(self.incident.affected_services)}\n"
            f"suspected origin: {self.incident.suspected_origin or 'unknown'}\n"
            f"correlation reasons:\n" + "\n".join(f"- {r}" for r in self.incident.correlation_reasons)
        )
        sections.append(BudgetedSection("incident", header))

        # --- alerts: highest severity first, capped ---
        sev_rank = {"CRITICAL": 3, "HIGH": 2, "MEDIUM": 1, "LOW": 0}
        alerts = sorted(evidence["alerts"], key=lambda a: sev_rank[a.severity.value], reverse=True)[:10]
        alert_lines = [
            f"[{a.severity.value}] {a.service}: {a.title} (events={a.count}, "
            f"{a.first_seen:%H:%M}–{a.last_seen:%H:%M} UTC) :: {a.description[:200]}"
            for a in alerts
        ]
        sections.append(BudgetedSection("alerts", "\n".join(alert_lines)))

        # --- anomalies: top by score, one line each ---
        anomalies = sorted(evidence["anomalies"], key=lambda x: x.score, reverse=True)[:15]
        anomaly_lines = [
            f"{a.service}/{a.metric_name}: {a.explanation}" for a in anomalies
        ]
        sections.append(BudgetedSection("anomalies", "\n".join(anomaly_lines)))

        # --- logs: deduplicated into patterns with counts ---
        patterns: dict[tuple[str, str, str], dict] = {}
        for log in evidence["logs"]:
            key = (log.service, log.severity.value, normalize_log_pattern(log.message))
            entry = patterns.setdefault(key, {"count": 0, "example": log.message[:220], "trace": log.trace_id})
            entry["count"] += 1
        top_patterns = sorted(patterns.items(), key=lambda kv: kv[1]["count"], reverse=True)[:20]
        log_lines = [
            f"[{sev}] {svc} ×{v['count']}: {v['example']}" + (f" (trace {v['trace']})" if v["trace"] else "")
            for (svc, sev, _), v in top_patterns
        ]
        sections.append(BudgetedSection("logs_deduplicated", "\n".join(log_lines)))

        # --- metric evidence summary ---
        metric_lines = []
        for service, metrics in evidence["metric_evidence"].items():
            for metric, ev in metrics.items():
                metric_lines.append(
                    f"{service}/{metric}: observed_max={ev.get('observed_max')} "
                    f"baseline={ev.get('baseline')} expected_upper={ev.get('expected_upper')}"
                )
        sections.append(BudgetedSection("metric_evidence", "\n".join(metric_lines[:20])))

        # --- dependency context ---
        dep = evidence["dependency_context"]
        dep_lines = [f"{e['service']} -> depends on -> {e['depends_on']}" for e in dep["edges"]]
        sections.append(BudgetedSection(
            "dependency_context",
            f"suspected origin: {dep['suspected_origin']}\n" + "\n".join(dep_lines),
        ))

        # --- retrieved knowledge (citations preserved) ---
        retrieval_stats = {"similar_incidents": 0, "runbooks": 0}
        if include_retrieval:
            retrieved = retrieve_for_incident(self.db, self.incident, top_k=3)
            for kind in ("similar_incidents", "runbooks"):
                chunks = retrieved[kind]
                retrieval_stats[kind] = len(chunks)
                body = "\n\n".join(
                    f"{c.citation()}\n{c.text[:900]}" for c in chunks
                )
                sections.append(BudgetedSection(kind, body))

        # --- budget enforcement: trim lowest-priority sections from the end
        #     of their text until the total fits ---
        blocks: list[str] = []
        total = 0
        for section in sections:
            wrapped = wrap_untrusted(section.label, section.text)
            tokens = estimate_tokens(wrapped)
            remaining = self.budget - total
            if tokens > remaining:
                keep_chars = max(remaining * CHARS_PER_TOKEN - 120, 0)
                if keep_chars < 200:  # not worth including a fragment
                    continue
                wrapped = wrap_untrusted(section.label, section.text[:keep_chars] + "\n…[truncated]")
                tokens = estimate_tokens(wrapped)
            blocks.append(wrapped)
            total += tokens

        return {
            "blocks": blocks,
            "stats": {
                "sections": len(blocks),
                "estimated_tokens": total,
                "budget": self.budget,
                "alerts": len(alerts),
                "anomalies": len(anomalies),
                "log_patterns": len(top_patterns),
                **retrieval_stats,
            },
        }
