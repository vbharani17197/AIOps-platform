"""Notification channels (Teams via Workflows webhook + console fallback).

Design mirrors the LLM provider abstraction: a small interface, pluggable
implementations, and *fail-soft* behaviour — a delivery failure is logged and
swallowed so the core AIOps pipeline is never affected by a flaky webhook.

Teams: posts an Adaptive Card to a Microsoft Teams **Workflows** (Power
Automate) webhook URL. This is the current, supported method; the legacy
Office 365 "Incoming Webhook" connectors are being retired by Microsoft, so
we deliberately target the Workflows model and send the Adaptive-Card payload
shape it expects.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Literal, Protocol

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

Severity = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]

# Adaptive Card colour hints (Teams "Attention"/"Warning"/"Good"/"Accent").
_SEVERITY_STYLE = {
    "CRITICAL": ("Attention", "🔴"),
    "HIGH": ("Attention", "🟠"),
    "MEDIUM": ("Warning", "🟡"),
    "LOW": ("Accent", "🔵"),
    "SUCCESS": ("Good", "🟢"),
    "INFO": ("Accent", "ℹ️"),
}


@dataclass
class Notification:
    """A channel-agnostic message. Adapters render this to their own format."""

    title: str
    summary: str
    severity: str = "INFO"
    facts: dict[str, str] = field(default_factory=dict)  # label -> value rows
    link_text: str | None = None
    link_url: str | None = None
    event_type: str = "generic"


class NotificationChannel(Protocol):
    name: str

    def send(self, notification: Notification) -> bool:
        ...  # pragma: no cover - protocol


class ConsoleChannel:
    """Always-available fallback: structured log line. Never fails."""

    name = "console"

    def send(self, notification: Notification) -> bool:
        logger.info(
            "notification[%s] %s | %s | facts=%s | link=%s",
            notification.severity, notification.title, notification.summary,
            notification.facts, notification.link_url or "-",
        )
        return True


class TeamsChannel:
    """Posts an Adaptive Card to a Teams Workflows webhook URL."""

    name = "teams"

    def __init__(self, webhook_url: str | None = None, timeout: int | None = None):
        self.webhook_url = webhook_url or settings.TEAMS_WEBHOOK_URL
        self.timeout = timeout or settings.TEAMS_TIMEOUT

    def _adaptive_card(self, n: Notification) -> dict:
        style, emoji = _SEVERITY_STYLE.get(n.severity, _SEVERITY_STYLE["INFO"])
        body: list[dict] = [
            {
                "type": "TextBlock",
                "text": f"{emoji} {n.title}",
                "weight": "Bolder",
                "size": "Large",
                "color": style,
                "wrap": True,
            },
            {"type": "TextBlock", "text": n.summary, "wrap": True, "spacing": "Small"},
        ]
        if n.facts:
            body.append({
                "type": "FactSet",
                "facts": [{"title": k, "value": str(v)} for k, v in n.facts.items()],
            })
        card: dict = {
            "type": "AdaptiveCard",
            "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
            "version": "1.4",
            "body": body,
        }
        if n.link_url and n.link_text:
            card["actions"] = [
                {"type": "Action.OpenUrl", "title": n.link_text, "url": n.link_url}
            ]
        # Workflows webhook expects an attachments envelope around the card.
        return {
            "type": "message",
            "attachments": [
                {
                    "contentType": "application/vnd.microsoft.card.adaptive",
                    "content": card,
                }
            ],
        }

    def send(self, notification: Notification) -> bool:
        if not self.webhook_url:
            logger.warning("teams channel enabled but TEAMS_WEBHOOK_URL is empty")
            return False
        try:
            resp = httpx.post(
                self.webhook_url,
                json=self._adaptive_card(notification),
                timeout=self.timeout,
            )
        except httpx.HTTPError as exc:  # fail soft
            logger.error("teams notification failed to send: %s", exc)
            return False
        # Workflows webhooks return 200/202 on accept.
        if resp.status_code not in (200, 201, 202):
            logger.error("teams notification rejected: HTTP %s %s",
                         resp.status_code, resp.text[:200])
            return False
        return True
