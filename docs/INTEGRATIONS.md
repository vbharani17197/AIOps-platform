# Integrations: Microsoft Teams & PostHog

The platform can push **notifications** to a Microsoft Teams channel and stream
**analytics** events to PostHog. Both are **off by default**, **fail-soft** (a
problem with either never affects the core AIOps pipeline), and configured
entirely through `.env`.

---

## 1. Microsoft Teams notifications

The platform sends an **Adaptive Card** to a Teams **Workflows** webhook. It
deliberately uses Workflows (Power Automate), not the legacy "Incoming
Webhook" connectors, because Microsoft is retiring those connectors.

### 1.1 Create the webhook in Teams (GUI steps)

1. Open **Microsoft Teams**.
2. Go to the **team and channel** where you want alerts to appear.
3. Click the **•••** (More options) next to the channel name → **Workflows**.
   (Or: **+** to add a tab → **Workflows**.)
4. Search for and select the template **"Post to a channel when a webhook
   request is received."**
5. Confirm the connection (sign in if prompted), pick the **team** and
   **channel**, then **Create**.
6. Teams shows a **webhook URL** — click **Copy**. Keep it secret; anyone with
   it can post to your channel.

### 1.2 Enable it in the platform

In your `.env`:

```dotenv
NOTIFICATIONS_ENABLED=true
TEAMS_WEBHOOK_URL=<paste the URL you copied>
DASHBOARD_BASE_URL=http://<your-host>:8080   # for "Open incident" links
```

Restart the backend (or `docker compose ... up -d`).

### 1.3 Test it

- **From the dashboard:** sign in as **admin** → **Settings** →
  **Send test notification** (or call the API below).
- **From the API:**
  ```bash
  curl -X POST http://<host>:8000/api/v1/analytics/notifications/test \
    -H "Authorization: Bearer <admin-token>"
  ```
A card titled "AIOps test notification" should appear in your Teams channel
within a few seconds.

### 1.4 What triggers a message

Each is individually toggleable in `.env`:

| Event | Setting | Card contents |
|---|---|---|
| Incident created | `NOTIFY_ON_INCIDENT_CREATED` | title, severity, origin, services, deep link |
| Critical alert | `NOTIFY_ON_CRITICAL_ALERT` | alert title, service, event count |
| Remediation executed | `NOTIFY_ON_REMEDIATION_EXECUTED` | action, result, duration, and the **change report** (e.g. `db_connections → 40`) |

If `NOTIFICATIONS_ENABLED=false` or the webhook is blank, messages are written
to the application log instead (console channel), so nothing breaks.

---

## 2. PostHog analytics

The platform streams structured events (incident_created, alert_generated,
rca_generated, remediation_executed, recurring_offender_detected) to PostHog so
you can build trend dashboards and spot patterns over time — most importantly,
**which services recur as incident origins**, the signal that a recurring
problem deserves a code fix rather than repeated remediation.

It is **host-agnostic**: point it at PostHog Cloud or your own self-hosted
instance by changing one URL.

### 2.1 Get your project key (GUI steps)

1. Open your PostHog instance (Cloud: `https://us.posthog.com` or
   `https://eu.posthog.com`; or your self-hosted URL).
2. **Settings** → **Project** → **Project API key** — copy the **write-only
   project key** (`phc_...`).
3. Note your **host** (`https://us.i.posthog.com`, `https://eu.i.posthog.com`,
   or your self-hosted ingestion URL).

### 2.2 Enable it in the platform

```dotenv
ANALYTICS_ENABLED=true
POSTHOG_PROJECT_KEY=phc_xxxxxxxxxxxxxxxxxxxxxxxx
POSTHOG_HOST=https://us.i.posthog.com     # or eu / your self-hosted URL
RECURRING_INCIDENT_THRESHOLD=3
```

Restart the backend. Trigger a scenario (Settings → Simulate) and the events
appear in PostHog under **Activity** / **Events**.

### 2.3 The recurring-offender signal

Independently of PostHog, the platform computes this from its own database:

```bash
curl http://<host>:8000/api/v1/analytics/recurring-offenders?days=30 \
  -H "Authorization: Bearer <token>"
```

Returns services whose incident count crosses the threshold, each with a
`suggested_classification` of **bug** or **enhancement** and a plain-language
rationale. Use it to decide when to file a fix rather than remediate again.

---

## 3. Verify configuration

```bash
curl http://<host>:8000/api/v1/analytics/status -H "Authorization: Bearer <token>"
# → { analytics_enabled, analytics_configured, posthog_host,
#     notifications_enabled, teams_configured }
```

## 4. Design notes

- **Fail-soft:** both integrations catch and log their own errors; correlation
  and remediation continue regardless. This mirrors how the LLM layer degrades.
- **Off by default:** a fresh install needs no external accounts. Console
  logging stands in for Teams; analytics is a silent no-op until configured.
- **Not deprecated:** Teams uses the Workflows webhook (Adaptive Card envelope),
  the supported path after the Office 365 connector retirement.
