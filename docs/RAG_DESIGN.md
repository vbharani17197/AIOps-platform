# RAG Design

## Pipeline

```
document → validate (poisoning heuristics) → normalize → chunk (metadata preserved)
        → embed (provider abstraction) → store (pgvector)
query    → embed → semantic rank ┐
         → full-text rank        ├→ Reciprocal Rank Fusion → relevance floor → Top-K + citations
         → metadata filters ─────┘                                    ↓
                                                             RAGRetrieval log
```

## Storage

One `knowledge_documents` table discriminated by `doc_type`
(HISTORICAL_INCIDENT / RUNBOOK / POSTMORTEM / TROUBLESHOOTING) with
type-specific structure in `meta`. This is a documented deviation from the
spec's separate HistoricalIncident/Runbook entities: a single table keeps
validation, chunking, embedding, retrieval, and citation logic on one code
path. `knowledge_chunks` carries the pgvector embedding plus denormalized
metadata every chunk must preserve: document ref, title, type, services,
tags, source, chunk index.

## Embeddings

`EmbeddingProvider` protocol with two implementations:

- **FastEmbedProvider** (default): open-source `BAAI/bge-small-en-v1.5`
  (384-dim) via fastembed/ONNX. Chosen over sentence-transformers because it
  avoids a multi-GB torch dependency on constrained hardware while remaining
  fully open-source; the abstraction makes sentence-transformers a drop-in
  addition.
- **HashEmbeddingProvider**: deterministic hashed bag-of-words fallback. Used
  when the model can't be loaded and available for hermetic CI. Retrieval
  degrades gracefully instead of failing.

## Hybrid retrieval

Two ranked lists are produced under the same metadata filters (doc_type,
service, tag; flagged/unindexed documents excluded in SQL):

1. semantic: pgvector cosine similarity;
2. keyword: Postgres `plainto_tsquery` + `ts_rank` full text.

Lists are merged with Reciprocal Rank Fusion (k=60). A **relevance floor**
then applies: a result below `RAG_MIN_RELEVANCE` semantic similarity with no
keyword match is dropped, so low-quality context never reaches the LLM.

The floor is **calibrated per embedding model**. Measured on bge-small:
irrelevant queries score ≈0.47–0.48 against this corpus, relevant ones
≥0.69 — the default 0.58 sits between with margin on both sides. If the
embedding model changes, re-measure and re-set `RAG_MIN_RELEVANCE`.

## Citations

Every retrieved chunk carries `[DOC-REF] Title (chunk N)` plus its scores
(semantic similarity, keyword rank, fused score). Downstream AI answers cite
these refs; the API exposes the chunks so users can inspect the exact
retrieved text.

## Poisoning defenses (layer 1 of 2)

`validate_document` runs before indexing: hard rejections (oversized, empty,
malformed ref) and soft flags (instruction-override phrases, system-prompt
probes, secret-exfiltration requests, role reassignment, direct model
addressing, encoded-payload hints, non-printable density). Flagged documents
are stored for inspection but never chunked, embedded, or retrieved. Layer 2
(Phase 8) treats all retrieved text as untrusted data inside delimited
context blocks at prompt-construction time.

## Retrieval logging

Every search writes a `RAGRetrieval` row (query, filters, top_k, scored
results, requesting user, optional incident linkage) — the raw material for
audit and the Phase 13 offline evaluation (Recall@K / Precision@K / MRR).

## Incident-driven retrieval

`POST /incidents/{id}/retrieve` builds the query from the incident's real
signals (title, alert titles, suspected origin, affected services), then runs
two filtered searches: similar historical incidents and relevant runbooks.
Verified behavior: a Scenario B (connection-exhaustion) incident retrieves
INC-HIST-001 and RB-DB-002 at the top.
