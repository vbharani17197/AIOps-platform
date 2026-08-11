# Evaluation Framework

The platform ships an offline evaluation harness that scores the entire
pipeline against a golden dataset of known incident scenarios. It is
deterministic (fixed seeds + the stub LLM provider), so it runs anywhere
without Ollama and produces identical results run to run.

## Running it

```bash
make evaluate                     # CLI, prints a summary + per-case pass/fail
# or via the API (ADMIN):
POST /api/v1/evaluation/run
GET  /api/v1/evaluation/results   # latest run, any authenticated role
```

Results are also rendered on the dashboard's **Evaluation** page: summary
stat cards plus a per-scenario, per-stage breakdown.

## Golden dataset

Three scenarios, each pinning ground-truth expectations
(`app/evaluation/golden.py`):

| Scenario | Description | Expected origin | Key runbook |
|---|---|---|---|
| B | Database connection exhaustion | postgres | RB-DB-002 |
| A | CPU saturation on order-service | order-service | RB-CPU-001 |
| D | Payment-service downstream failure | payment-service | RB-DEP-006 / RB-5XX-004 / RB-LAT-005 |

Each case is run in an isolated `eval` environment that is cleaned before and
after the run, so evaluation never touches demo or test data.

## What each stage scores

**Anomaly detection** — precision, recall, and F1 of detected `(service,
metric)` signals against the expected set; false positives are counted as
anomalies on services outside the impacted set. Pass = every required signal
detected.

**Correlation** — grouping accuracy: the produced incident must identify the
correct suspected origin, cover the expected services, and meet the minimum
blast-radius size.

**Retrieval** — Recall@3, Precision@3, and MRR for both runbooks and similar
historical incidents, computed on de-duplicated document references. Pass = at
least one acceptable document appears in the top-3 for each (relevance
judgments are treated as an acceptable *set*, not a single canonical answer,
matching standard IR practice).

**RCA** — deterministic checks: the top hypothesis names the correct
root-cause category; confidence values are bounded [0,1]; no fabricated
citations survived verification (citation grounding); supporting evidence is
present.

**Remediation** — the recommendations reference an appropriate action class
and *every* recommendation requires human approval (safety invariant enforced
server-side).

A case passes only when all five stages pass.

## Current baseline

All three golden cases pass at 100% (`make evaluate` → pass_rate 1.0).

## Findings this harness surfaced

The evaluation is not decorative — building it exposed and drove real fixes:

- The `eval` environment was missing from the ingestion allow-list, so every
  record was rejected. Fixed in `app/ingestion/schemas.py`.
- The citation checker false-flagged the literal `[DOC-REF]` placeholder that
  appears in the RCA instruction text. Fixed by excluding the placeholder
  token in `app/rca/service.py`.
- Retrieval metrics could exceed 1.0 because the same chunk appeared multiple
  times; fixed with order-preserving de-duplication in the runner.
- Incident-derived retrieval queries skewed toward *symptom* runbooks
  (latency, 5xx) over *cause* runbooks (CPU, dependency) because alert titles
  describe downstream symptoms. Fixed by enriching the query with the
  suspected origin's own anomalous metric names in
  `app/rag/incident_retrieval.py` — a genuine retrieval-quality improvement.
- Back-to-back runs cross-contaminated detection windows; fixed by cleaning
  the `eval` environment at the *start* of each run, not only the end.

## Extending the dataset

Add a `GoldenCase` to `GOLDEN_DATASET`. Scenarios C (memory leak) and E
(deployment regression) already exist in the generator and are natural next
additions; pin their expected signals, origin, runbooks, and root-cause terms
the same way.
