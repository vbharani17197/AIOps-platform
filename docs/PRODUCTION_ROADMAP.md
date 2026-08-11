# Production Roadmap & Business Case

> **Purpose of this document.** This platform is a working, sandboxed
> demonstration of *how* to apply AI to incident response safely. This document
> is the honest bridge between what it demonstrates today and what a
> production deployment would require — the business problems it targets, the
> engineering gaps that remain, and the roadmap and ROI reasoning to close
> them. It is written to be defensible in a design review, not to oversell.

---

## 1. The business problems this targets

Incident response has a small number of expensive, well-understood problems.
The platform's architecture maps deliberately onto each.

| Business problem | Cost when unsolved | How the design addresses it |
|---|---|---|
| **Alert fatigue / noise** | Engineers triage 50 alerts for 1 fault; on-call burnout drives attrition | Correlation collapses related alerts into one incident and *explains why* |
| **Slow diagnosis → long outages** | Every minute of a revenue-path outage is lost revenue + SLA credits; MTTR is dominated by *diagnosis*, not the fix | RAG retrieves how similar incidents were resolved; RCA proposes evidence-backed causes |
| **Knowledge loss / key-person risk** | "Ask Priya" doesn't work at 3 a.m. or after she leaves; high bus-factor | Runbooks + historical incidents become a searchable knowledge base available to anyone on call |
| **Inconsistency & weak audit under pressure** | Skipped steps, undocumented changes; fails compliance and blameless-retro goals | Immutable audit trail + enforced approve→execute→verify workflow |
| **Automation becoming the outage** | A bad automated "fix" cascades a small incident into a catastrophic one | Human-approval gate, allowlisted actions, no arbitrary execution |
| **AI distrust blocking adoption** | Teams won't act on a black box mid-crisis; the tool gets ignored | Confidence, supporting *and* contradicting evidence, explicit uncertainty, no fabrication |

The single dominant lever is **MTTR (mean-time-to-resolution)**: correlation,
RAG, and RCA all exist to shorten the time from "something is wrong" to "we
know what and how to fix it." For a business with frequent, revenue-impacting
incidents, MTTR reduction alone typically justifies the entire investment.

---

## 2. What is demonstrated today vs. what production needs

Being explicit about this distinction is the point of the document.

| Capability | Demonstrated in this build | Production gap |
|---|---|---|
| Correlation, RCA, RAG, guardrails, audit | ✅ Real, tested (187 tests) | Tuning against real data; scale |
| Telemetry | ⚠️ Synthetic generator | Real ingestion from live systems |
| Remediation | ⚠️ Sandboxed (simulated infra) | Real infra adapters, staged rollout |
| Deployment | ⚠️ Single VM, modular monolith | Multi-tenancy, HA, horizontal scale |
| LLM | ⚠️ Deterministic stub / local Ollama | Model selection, cost governance |
| Security | ⚠️ Sandbox posture, documented gaps | TLS, secret rotation, ingestion auth, RBAC depth |

**The honest framing:** the *hard, differentiating* parts — the safe
architecture, the evidence-grounded AI, the guardrails — are built and proven.
The remaining work is largely *integration and hardening*, which is
well-understood engineering rather than research risk.

---

## 3. The roadmap

Ordered by leverage and dependency. Each phase notes its business
justification and its primary risk.

### Phase 1 — Real telemetry ingestion *(the unlock)*

Until real data flows in, none of the value is realized. This is the
highest-leverage phase.

- **Adopt standard collectors, don't build agents.** Accept the OpenTelemetry
  Collector's OTLP output and Prometheus `remote_write`. Existing
  infrastructure then points at the platform with a config change, not a
  rewrite.
- **Add backpressure.** Insert a durable queue (Kafka or Redis Streams) between
  ingestion and processing; add sampling/aggregation so cost scales sub-linearly
  with volume.
- **Business case:** converts a demo into a tool.
- **Primary risk:** telemetry *volume* is where observability budgets blow up.
  Size storage and sampling before turning on real feeds.

### Phase 2 — Real remediation *(the trust gap)*

The safety model is already production-realistic; only the execution *target*
changes.

- **Replace sandbox actions with real adapters** — Kubernetes API (restart /
  scale), cloud SDK (autoscaling), feature-flag kill-switches. The allowlist and
  approval workflow stay identical; only the implementation behind each action
  changes.
- **Roll out in stages:** run *recommend-only* for months, measuring whether the
  AI's suggestions match what humans actually did; enable real execution only
  for the lowest-risk actions first, expanding as confidence data accrues.
- **Business case:** highest upside (real MTTR cut) *and* highest downside
  (automation-induced outage). The staged rollout **is** the risk mitigation.

### Phase 3 — Production hardening *(table stakes)*

- **Multi-tenancy** — team/org isolation so teams see only their services.
- **HA & scale** — split the monolith at its existing seams (workers are already
  separate); Postgres read replicas; dedicated vector-store cluster if needed.
- **Security** — the checklist already in `docs/SECURITY.md`: TLS everywhere,
  secret rotation, ingestion auth tokens, tightened CORS, RBAC beyond the three
  demo roles.
- **Business case:** what a security review and procurement will require before
  the tool can be adopted internally or sold.

### Phase 4 — LLM quality & cost *(ongoing tuning)*

- **Model selection via the existing evaluation harness.** Expand the golden
  dataset with *real* historical incidents; use it to compare models
  objectively.
- **Cost governance** — response caching, context-token budgets (partially
  built), per-team quotas.
- **Business case:** justifies the AI's ongoing inference cost against measured
  MTTR savings — the actual ROI equation (below).

---

## 4. The ROI equation

The business case reduces to one comparison.

**Cost** = infrastructure + LLM inference + engineering to build & maintain the
integrations above.

**Benefit** =
```
 (MTTR minutes saved per incident)
   × (incidents per month)
   × (cost per minute of degradation: lost revenue + SLA credits + engineer time)
 + (reduced on-call burnout → retention value)
 + (compliance / audit value)
```

**Interpretation:**

- **Frequent, revenue-impacting incidents** → the MTTR term dominates and pays
  for everything else. Build/adopt is justified.
- **Rare incidents** → it isn't. The honest recommendation there is to buy an
  incumbent (Datadog, PagerDuty, etc.) rather than build.

**Deciding which situation you are in is the first real business decision** —
before any of the engineering above. A short measurement exercise (pull last
12 months of incidents, estimate MTTR and per-minute cost) answers it.

---

## 5. Build vs. buy

| Factor | Favors building on this | Favors buying an incumbent |
|---|---|---|
| Incident volume | High, revenue-impacting | Low / infrequent |
| Customization need | Domain-specific runbooks, unusual topology | Standard stack |
| AI-safety requirements | Strict grounding/guardrail control needed | Vendor defaults acceptable |
| Data residency / control | Must self-host, open-source-first | Cloud SaaS acceptable |
| Team capacity | Have engineers to own it | Prefer a managed product |

This platform is most compelling where the right-hand column does **not** apply:
high incident cost, strong customization and AI-safety needs, and a preference
for open-source self-hosting.

---

## 6. Suggested sequencing

A pragmatic order that delivers value early and defers the riskiest work:

1. **Phase 1 (ingestion)** behind a feature flag → get *real* incidents flowing,
   even if remediation stays sandboxed. Immediate value: correlation + RCA on
   real data.
2. **Phase 3 (hardening) essentials** — TLS, auth, RBAC — in parallel, so the
   real-data deployment is defensible.
3. **Phase 2 (remediation) in recommend-only mode** — accrue the confidence data
   that justifies real execution later.
4. **Phase 4 (LLM tuning)** continuously, using real incidents in the eval
   harness.
5. **Phase 2 real execution** — last, lowest-risk actions first, only once the
   recommend-only data supports it.

---

## 7. What this repository proves

Independent of the roadmap, the current build demonstrates the parts that are
hard to fake:

- A safe architecture where **AI recommends and humans decide** — no autonomous
  or arbitrary execution.
- **Evidence-grounded AI** with confidence, contradicting evidence, uncertainty,
  and no fabricated citations.
- An **explainable** pipeline end to end, with a full audit trail.
- A **reproducible evaluation** harness that scores the pipeline against ground
  truth.
- **187 tests**, cycle-tested migrations, and complete deployment automation.

The roadmap above is the "what would it take to productionize" answer. The
repository is the proof that the foundational, differentiating work — the safe
application of AI to a high-stakes workflow — is already done.
