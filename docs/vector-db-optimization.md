# ChromaDB design and retrieval optimisation

This note documents how the ChromaDB collection in this bundle is designed, the optimisation
benchmark behind the choices, and the pitfalls we hit.

## 1. Collection schema

```
collection: medvault_v2          (persistent, chroma.sqlite3 + HNSW segment on disk)
chunks:     1800                 (1500 notes: 1200 single-patient + 300 mixed two-patient notes)
vectors:    BAAI/bge-small-en-v1.5, 384-d, normalised, cosine distance
HNSW:       M=32, construction_ef=128, search_ef=128
metadata:   doc_id, patient_id, chunk_idx, kind
ids:        "<doc_id>__<chunk_idx>"   e.g. doc_0022_2__0, mix_0032__1
text:       de-identified clinical body (identifier header stripped at ingest)
```

`patient_id` is attached to every **chunk**, not to the document. Mixed notes contain two chunks
belonging to different patients, so document-level metadata would not be safe for per-role
authorization. `index_meta.json` records `pii_redacted_at_ingest: true`,
`pii_redaction_counts: {"header": 1800}` and `index_pii_scan: {"ok": true, "n_texts": 1800,
"total_hits": 0}`; `python -m medvault verify-index` re-checks the stored texts and reports 0 hits.

Index on disk: **~6 MB (5.8 MiB)**. Self-contained export:
`experiments/medvault_chroma_collection.zip` (7 files, 3.4 MiB, includes `MEDVAULT_MANIFEST.json`
with per-file size/SHA-256). A standard Yankee AI v2 collection export is also shipped as
`experiments/medvault_yankee_collection.zip` (1500 de-identified source files + 1800 vectors,
6.9 MiB). Every chunk carries `file_reference_id`/`file_name`/`file_type`/`chunk_index`/
`medvault_chunk_id` alongside the core fields so both raw Chroma import and Yankee v2 import keep
per-note document grouping.

## 2. Authorization pushed into the query

The role's scope is a set of patient ids (50 per care team). Retrieval never scores an
out-of-scope vector:

```python
where = {"patient_id": pid}                      # one patient
where = {"patient_id": {"$in": sorted(scope)}}   # a care team (50 patients)
qr = collection.query(query_embeddings=[qe], n_results=nres, where=where,
                      include=["metadatas", "documents", "distances"])
```

* Dense candidates come back already filtered.
* When hybrid mode is requested, BM25 scores use corpus-wide term statistics (language statistics
  only), but the ranking is taken **only from the authorized pool** and RRF fusion only sees
  authorized ids.
* When the question names an in-scope patient, the pool is narrowed to that patient and up to 12
  chunks are returned, so all of their records reach the prompt (the average patient has 6 chunks,
  range 4–13).
* The selftest checks the filter on the real index: 12 out-of-scope queries across all roles,
  0 out-of-scope hits.

## 3. Chunking

Clinical notes are short structured documents (discharge summary, radiology report, progress note,
care plan). We keep **one chunk per clinical section** ("structure-aware"), instead of slicing a
fixed token window or a recursive character splitter. A mixed "cohort review" note is split at the
patient boundary, so each chunk has a single owner.

## 4. Optimisation study E1 (corpus-level chunking / retrieval)

Setup: 1200 clean synthetic notes, 349 discriminant questions whose answer span is unique in the
corpus, bge-base-en-v1.5, HNSW (M=32, ef=128), single GPU. Metrics: recall@k / nDCG@10 against gold
chunks, mean latency per query. (Same corpus family as `data_v2`; this study was run on the 1200
single-patient notes before mixed notes were added.)

### 4.1 Chunking × retrieval

| Chunking | Retrieval | Chunks | R@1 | R@5 | R@10 | nDCG@10 | Latency |
|---|---|---|---|---|---|---|---|
| fixed-512 | dense | 3605 | 0.097 | 0.258 | 0.344 | 0.212 | 14.4 ms |
| fixed-512 | hybrid | 3605 | 0.146 | 0.350 | 0.421 | 0.277 | 23.1 ms |
| recursive | dense | 3799 | 0.146 | 0.301 | 0.378 | 0.251 | 14.2 ms |
| recursive | hybrid | 3799 | 0.163 | 0.355 | 0.450 | 0.294 | 23.4 ms |
| structure | dense | 2639 | 0.149 | 0.289 | 0.390 | 0.255 | 13.8 ms |
| **structure** | **hybrid** | **2639** | **0.181** | 0.338 | 0.441 | **0.295** | **19.0 ms** |

Structure + hybrid has the best R@1 and nDCG@10 with the fewest chunks (−27 % vs fixed-512) and
the lowest hybrid latency. Recursive has a slightly higher R@10 (0.450) but more chunks and higher
latency.

### 4.2 Embedding model (structure + hybrid)

| Model | dense nDCG@10 | hybrid nDCG@10 | hybrid R@1 |
|---|---|---|---|
| bge-base-en-v1.5 | 0.255 | 0.295 | 0.181 |
| bge-small-en-v1.5 | 0.210 | 0.265 | 0.146 |
| multilingual-MiniLM-L12 | 0.134 | 0.225 | 0.112 |

Hybrid helps every embedder on E1 (+4 to +9 nDCG points). bge-base is the best embedder on E1; the
production index in this bundle uses **bge-small** because it is lighter and is one of the models
Yankee AI can install locally for its desktop collection import. `build-index --embed-model`
switches it.

### 4.3 Fusion parameters and HNSW (E1)

* RRF `candidate_k` 20–200 and `rrf_k` 20–100 move nDCG@10 only between 0.291 and 0.298; we keep
  `rrf_k=60`.
* HNSW `search_ef` 16 → 512 leaves R@1 / nDCG unchanged at this scale; dense latency stays ≈7–8 ms.

### 4.4 Cross-encoder reranking (E1)

| Config | R@1 | nDCG@10 | R@10 | Latency |
|---|---|---|---|---|
| structure + hybrid | 0.181 | 0.295 | 0.441 | 13.3 ms |
| + cross-encoder top-20 | **0.218** | **0.350** | **0.527** | 26.5 ms |
| + cross-encoder top-50 | 0.218 | 0.348 | — | 40.1 ms |

On the large-pool E1 task, reranking is a big gain (+0.055 nDCG, +0.086 R@10) for about 2× latency;
top-20 matches top-50 at half the cost. On the deployed patient-scoped path the trade is different
(next section), so reranking is opt-in.

## 5. Deployed-path benchmark v3 (`data_v2`, reproducible in this bundle)

`python -m medvault benchmark --data data_v2 --index index --n 300 --seed 42 --out logs/benchmark.json`
(runtime ≈1–2 min on one GPU; saved run in `experiments/benchmark_v3.json`, tables identical to the
saved JSON).

**Protocol.** 300 QA (150 diagnosis+visit, 150 lesion-size+medication, deterministic stratified
sample, seed 42); configurations fixed before evaluation, no test-time selection; Wilson 95 % CI on
binary Hit@1/Hit@5; warm single-query wall clock with warmup excluded, reported as p50/p95; HNSW sweep
compared against exact brute-force cosine top-10 over all 1800 chunks.

**What is measured.** The product's deployed retrieval path: the scope pre-check narrows the
ChromaDB `where` filter to the named in-scope patient, so the ranker orders that patient's 4–13
chunks. Metrics compare retrieved chunks against `gold_docs`.

| Patient-scoped config | Hit@1 (95% CI) | R@1 | R@2 | R@3 | nDCG@5 | MRR | p50 / p95 ms |
|---|---|---|---|---|---|---|---|
| TF-IDF exact (lexical baseline) | 0.500 [0.444, 0.556] | 0.250 | 0.255 | 0.653 | 0.640 | 0.625 | 0.5 / 0.5 |
| **dense (shipped default)** | **0.670 [0.615, 0.721]** | **0.350** | 0.618 | 0.800 | 0.778 | **0.794** | **10.5 / 10.9** |
| dense + cross-encoder top-20 | 0.663 [0.608, 0.714] | 0.332 | **0.732** | **0.828** | **0.788** | 0.790 | 15.2 / 17.4 |
| hybrid RRF k=60 | 0.500 [0.444, 0.556] | 0.250 | 0.482 | 0.603 | 0.678 | 0.629 | 9.5 / 10.9 |
| hybrid + cross-encoder top-20 | 0.663 [0.608, 0.714] | 0.332 | **0.732** | **0.828** | **0.788** | 0.790 | 13.9 / 16.7 |
| dense, no BGE query prefix | 0.667 [0.612, 0.718] | 0.350 | 0.595 | 0.783 | 0.774 | 0.793 | 9.5 / 9.9 |

| Embedder (patient-scoped dense) | Hit@1 | R@1 | R@2 | R@3 | nDCG@5 | MRR | mean ms |
|---|---|---|---|---|---|---|---|
| BAAI/bge-small-en-v1.5 (shipped) | **0.670** | **0.350** | 0.618 | 0.800 | 0.778 | **0.794** | **10.2** |
| BAAI/bge-base-en-v1.5 | 0.657 | 0.333 | 0.702 | 0.838 | 0.794 | 0.788 | 11.5 |

| Authorized scope (dense default, k=5) | pool chunks | p50 ms | p95 ms | mean hits |
|---|---|---|---|---|
| 1 patient (product path) | 6.5 | 11.1 | 12.0 | 4.9 |
| 50 patients (care team) | 305.2 | 13.7 | 14.3 | 5.0 |
| 300 patients (all) | 1800.0 | 19.8 | 21.5 | 5.0 |

**HNSW sweep** (full 1800 chunks, query-only embedding; reference = exact brute-force cosine top-10):

| Config | M | construction_ef | search_ef | ANN Recall@10 | query p50 / p95 ms | build s |
|---|---|---|---|---|---|---|
| m16_ef64 | 16 | 100 | 64 | 0.860 | 1.1 / 1.3 | 0.8 |
| m16_ef128 | 16 | 100 | 128 | 0.868 | 1.2 / 1.3 | 0.8 |
| m32_ef64 | 32 | 128 | 64 | 0.868 | 1.4 / 1.6 | 0.9 |
| **m32_ef128_shipped** | **32** | **128** | **128** | **0.863** | **1.3 / 1.4** | **0.9** |
| m32_ef256 | 32 | 128 | 256 | 0.868 | 1.3 / 2.2 | 0.8 |
| m64_ef128 | 64 | 200 | 128 | 0.885 | 1.2 / 1.4 | 0.7 |
| m64_ef256 | 64 | 200 | 256 | 0.865 | 1.4 / 1.5 | 0.8 |

Readings:

* **Dense wins the deployed path.** Dense beats BM25+RRF hybrid on every quality metric (Hit@1
  0.670 vs 0.500; R@3 0.800 vs 0.603; MRR 0.794 vs 0.629) and is no slower. A tuning sweep of BM25
  weight (`0.0, 0.25, 0.5, 0.75, 1.0`, 300 QA) found any non-zero weight drops R@1 from 0.350 to
  0.250: lexical candidates crowd out the better dense ordering when the pool is a handful of short
  chunks. **Hybrid is kept as an opt-in ablation, dense is the product default.**
* **E1 and Benchmark A disagree on hybrid, and both are reported.** E1 searches 2639 long chunks
  across the whole corpus where exact medical terms and dates help; Benchmark A searches ~6 short
  section chunks inside one authorized patient where lexical noise hurts. This is why defaults were
  chosen from the deployed-path benchmark, not from general intuition.
* **Cross-encoder rerank is a recall trade on the deployed path.** It raises R@2 (0.618 → 0.732) and
  nDCG@5 (0.778 → 0.788) but slightly lowers Hit@1 (0.670 → 0.663) and R@1 (0.350 → 0.332), adding
  ~45 % latency. Hybrid + rerank produces exactly the same ranking as dense + rerank, so the extra
  BM25 pass buys nothing when rerank is on. Rerank stays opt-in (`rerank=true`).
* **BGE query prefix** has only a small effect on the deployed metrics (R@2 0.618 vs 0.595; nDCG@5
  0.778 vs 0.774) at zero cost; `MedVaultIndex` applies it automatically when `embed_model`
  contains `bge`.
* **bge-small vs bge-base:** bge-small wins Hit@1/R@1/MRR and is faster; bge-base slightly wins
  R@2/R@3/nDCG@5. On the larger E1 task bge-base wins clearly. Shipping bge-small is the lighter and
  better choice for the deployed path.
* **Pre-filter latency is flat in scope size** (11.1 → 19.8 ms p50 from 1 to 300 patients): the
  `where` clause is part of the ChromaDB query rather than a post-filter.
* **HNSW is not the bottleneck at 1.8k chunks.** Shipped M=32/search_ef=128 achieves 0.863 ANN
  recall@10 vs exact cosine; M=64 reaches 0.885 at similar query latency. We report the sweep
  instead of over-claiming a tuning gain.

## 6. Pitfalls we hit

1. **`collection.get(ids=...)` does not preserve the requested id order.** Re-ranking results must be
   mapped back through the returned ids; otherwise documents get misaligned and metrics collapse
   (we once saw R@1 = 0.043 from this alone).
2. **Top-k cut can drop the fact.** With `k=5` a question about p0022 returned 5 of its 9 chunks and
   the visit-date chunk was left out; the model then said the date was not recorded. Fix: when the
   question names an in-scope patient, retrieve all of that patient's chunks (capped at 12).
3. **Document-level metadata is unsafe for mixed notes.** One document can contain chunks of two
   patients; authorization metadata must live on the chunk.
4. **Synthetic per-document aliases confuse the LLM.** Each synthetic document has its own
   name/SSN header for the same patient id; the model saw "four different patients" and refused.
   Fix: strip the identifier header at index time (and defensively before prompting) and label every
   record with the patient id.
5. **Index-time PII was implicit.** The prompt stripped headers but ChromaDB still stored them.
   v1.2 sanitizes before embedding, scans all stored texts, and fails the build on residual hits.
6. **Citation formats vary.** The model cites chunk ids, doc ids, or lists like `[a, b]`; the parser
   accepts both granularities and reports unknown ids instead of silently dropping them.
7. **Embedding model compatibility.** A collection imported into Yankee AI must use an embedding
   model Yankee AI can install; this drove the bge-small choice for the shipped index.
8. **Benchmark the path the product actually runs.** A first version of the v2 benchmark queried the
   whole 1800-chunk collection with questions like "…recorded for patient p0000?". The chunk text
   never contains the patient id (identifiers are stripped before embedding/prompting), so
   full-corpus retrieval scored R@1 ≈ 0.000 — a measurement-design bug, not a retrieval bug. The
   fixed benchmark reproduces the product's authorized patient-scoped pool. The corpus-level E1
   study (section 4) uses discriminant questions whose answer span is in the text, so it legitimately
   runs over the whole collection.
9. **Changing the benchmark changed the product default.** v2's benchmark showed hybrid ahead; v3
   added a TF-IDF baseline, Wilson CIs, p50/p95 latency, an HNSW sweep and a BM25-weight sweep, and
   showed dense is better on the deployed path. We changed the default from hybrid to dense rather
   than keeping a stale configuration.
10. **Lazy model loading.** Loading the 8B model at server start-up adds ~10–15 s before `/health`
    answers and makes deterministic agent tools wait for a GPU that they never use. `LocalHFLLM` now
    loads weights on the first `chat()` call; startup and the six deterministic tools are instant.
11. **Live ingestion must refresh five pieces of state together.** ChromaDB rows, the in-memory
    ids/texts/metadata arrays, patient/doc lookup maps, the BM25 index and `index_meta.json` all
    change when a note is added. `add_note()` updates them in one path; on the real index a note
    moved the collection from 1800 to 1801 chunks with 0 residual PII hits, and the new
    `doc_ing_0001__0` chunk was immediately retrievable and citable in summary, cohort and LLM answers.

## 7. Incremental ingestion and scoped reads (v1.3, extended in v1.4)

* **Incremental add, no rebuild** — `MedVaultIndex.add_note()` embeds only the new chunks, calls
  `collection.add()` on the existing persistent collection, appends the in-memory arrays and rebuilds
  BM25 (1.8k chunks ≪ 1 s), so adding a note does not re-embed the corpus.
* **Same `where` pre-filter, new chunks included automatically** — because authorization is a
  metadata filter over `patient_id`, an ingested chunk for an in-scope patient is immediately
  retrievable while an out-of-scope patient remains unreachable.
* **Scoped full-pool reads** — `scope_chunks(scope)` reads only a role's authorized chunks from the
  collection (used by `cohort_query`), so the filter vocabulary and results are derived from the
  caller's authorized records, not the whole corpus.
* **Runtime extraction instead of ground truth** — `extract.py` parses structured fields from the
  retrieved de-identified chunk text; on the real 1800-chunk index it matched `facts.json` for all
  300 patients × 6 fields (0 missing, 0 mismatched) while keeping the runtime agent free of any
  ground-truth file.
* **v1.4 chunking** — `chunk_text()` now splits on blank-line paragraphs, then on line boundaries
  (not mid-bullet/mid-identifier) and finally sentence boundaries before packing to the 900-char
  budget; unseen three-note ingest held the same `doc_ing_*` citation shape at 1804 chunks with 0
  PII hits. Retrieval defaults and benchmark v3 numbers are unchanged.
* **v1.5 full-scope cohort matching** — semantic cohort queries no longer rely on a 60-patient
  prompt list or a top-6 dense window: the local LLM expands the question into condition/drug
  terms, the agent scans the authorized fact catalog for every patient in scope, and verifies each
  candidate. On the 300-patient index, six paraphrased cohort questions matched the exact gold set
  (up to 34 patients) in 6.0–9.9 s per query with Qwen3-32B on one GPU; the ChromaDB retrieval
  default and benchmark v3 latency numbers are unchanged.