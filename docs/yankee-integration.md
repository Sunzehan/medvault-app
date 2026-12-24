# Yankee AI integration — verified desktop status

Status: **desktop integration verified against Yankee AI desktop build v1.0.2** on the synthetic
corpus as a three-process demo topology: the Windows laptop runs the Yankee AI desktop UI, and two SSH
loopback tunnels connect it to the A100 host that runs the MedVault FastAPI server and Ollama
(`qwen2.5:3b` on GPU 1). This is a controlled on-premises-style demo, **not** a claim that the
entire stack runs on one laptop with networking disabled. No external cloud service is used.

**v2.9.7 status.** v2.9.7 is an audit-hardening patch (guard grounding/numeric/date/stage/
laterality/extraction/fallback fixes, `/search` output identifier screen, role-view
`/privacy/status` scope stats, audit `endpoint`/`action` and unanchored-chain warning) and does
not change the `/search` adapter contract (still a bare JSON array of `{text, score}` objects;
out-of-scope requests still return `[]`; refused chunks are now dropped and counted as
`filtered_out_of_scope_chunks`). It was re-checked on the A100 source tree and on a clean unzip of
the packaged zip with `scripts/run_knowledge_search.sh` (`KNOWLEDGE_SEARCH_PASS`),
`scripts/smoke_v296.py` (185/185, `SMOKE_V296_PASS`) and `pytest tests -q` (176 passed); the
desktop capture was **not** re-run to avoid loading the local machine. The desktop metrics below
remain evidence for the v1.0.2 desktop run on the same synthetic collection, not a new v2.9.7
desktop session.

**v2.9.6 status (historical).** v2.9.6 is a chart-QA grounding patch (clause-level, document-adaptive
assertion layer on top of the v2.9.4–v2.9.5 checks) and does not change the `/search` adapter
contract. It was re-checked on a clean unzip of the packaged zip with
`scripts/run_knowledge_search.sh` (`KNOWLEDGE_SEARCH_PASS`) and `scripts/smoke_v296.py`
(185/185, `SMOKE_V296_PASS`), plus `run_tests.sh --live` (`LIVE_SMOKE_PASS`); the desktop capture
was **not** re-run to avoid loading the local machine. The desktop metrics below remain evidence
for the v1.0.2 desktop run on the same synthetic collection, not a new v2.9.6 desktop session.

**v2.9.5 status (historical).** v2.9.5 is a chart-QA grounding patch (evidence-adaptive sentence-level
clinical assertion layer plus the v2.9.4 structured checks and recovery) and did not change the
`/search` adapter contract. It was re-checked on a clean unzip of the packaged zip with
`scripts/run_knowledge_search.sh` (`KNOWLEDGE_SEARCH_PASS`) and `scripts/smoke_v295.py`
(184/184, `SMOKE_V295_PASS`), plus `run_tests.sh --live` (`LIVE_SMOKE_PASS`); the desktop capture
was **not** re-run to avoid loading the local machine. The desktop metrics below remain evidence
for the v1.0.2 desktop run on the same synthetic collection, not a v2.9.5 desktop session.

**v2.9.4 status (historical).** v2.9.4 is a chart-QA grounding patch (clinical-assertion checks over cited
chunks, structured recovery for false "not documented" answers, cited-only numeric grounding) and
does not change the `/search` adapter contract. It was re-checked in the v2.9.4 clean copy with
`scripts/run_knowledge_search.sh` (`KNOWLEDGE_SEARCH_PASS`) and `scripts/smoke_v294.py`
(183 checks).

**v2.9.3 status (historical).** v2.9.3 is a chart-QA grounding patch (an LLM answer containing any
number absent from the authorized records is withheld in favour of deterministic cited
extracts, `numeric_fallback`) and does not change the `/search` adapter contract. It was
re-checked in the v2.9.3 clean copy with `scripts/run_knowledge_search.sh`
(`KNOWLEDGE_SEARCH_PASS`) and `scripts/smoke_v293.py` (180 checks).

**v2.9.2 status (historical).** v2.9.2 is a clinical chart-QA correctness and privacy patch (single-patient
chart QA, required citations with deterministic fallback, de-identified user questions before LLM
prompts, Chinese retrieval/cohort lexicon, tighter negation/allergy extraction) and does not change
the `/search` adapter contract. It is re-checked in the v2.9.2 clean copy with
`scripts/run_knowledge_search.sh` (`KNOWLEDGE_SEARCH_PASS`) and `scripts/smoke_v292.py`
(178 checks); the desktop capture was **not** re-run to avoid loading the local machine. The
desktop metrics below remain evidence for the v1.0.2 desktop run on the same synthetic collection,
not a new v2.9.2 desktop session.

**v2.9.1 status (historical).** v2.9.1 is a security/privacy patch (knowledge-key-only deployments now fail
closed on all clinical/operator routes while knowledge keys authorize only `/search`; constant-time
key lookup; audit/state-file privacy hardening) and does not change the `/search` contract. The
adapter is re-checked inside the v2.9.1 clean copy with `scripts/run_knowledge_search.sh`
(`KNOWLEDGE_SEARCH_PASS`); the desktop capture was **not** re-run
for v2.9.1 to avoid loading the local machine. The desktop metrics below remain evidence for the
v1.0.2 desktop run on the same synthetic collection, not a new v2.9.1 desktop session.

**v2.9.0 status (historical).** The v2.9.0 changes were server-side (scope-aware cohort catalog cache, explicit
semantic-cohort truncation, LLM timeout/retry and deterministic HF snapshot selection, live-index
concurrency lock) and do not change the `/search` contract. The adapter is re-checked inside the
v2.9.0 clean copy with `scripts/run_knowledge_search.sh` (`KNOWLEDGE_SEARCH_PASS`), but the desktop
capture was **not** re-run for v2.9.0 to avoid loading the local machine. The desktop metrics below
remain evidence for the v1.0.2 desktop run on the same synthetic collection, not a new v2.9.0
desktop session.

**v2.8.1 status (historical).** The v2.8.1 changes were server-side (audited chart/inventory reads,
audit-tail handling, local-LLM lock, CSP) and did not change the `/search` contract; the adapter
had been re-checked inside the v2.8.1 clean copy, while the desktop capture was not re-run then.

## What is shipped

* `experiments/medvault_yankee_collection.zip` — canonical Yankee AI v2 collection export
  (7.2 MB zip): `manifest.json` (`format: "yankeeai-collection-export"`, `version: 2`,
  `embedding_model_id: "BAAI/bge-small-en-v1.5"`, 1500 `files[]` entries), `vectors/chunks.jsonl`
  (1800 rows with 384-d bge-small embeddings, documents and metadata), `files/{doc_id}/{doc_id}.txt`
  (1500 de-identified source notes), and `MEDVAULT_INDEX_META.json`.
* `experiments/medvault_chroma_collection.zip` — self-contained raw ChromaDB archive
  (`MEDVAULT_MANIFEST.json` + `chroma.sqlite3` + HNSW segment 5 files + `index_meta.json`; 8 entries in total,
  3.4 MB; collection `medvault_v2`, bge-small-en-v1.5, 1800 chunks). Chunks carry Yankee grouping
  keys (`file_reference_id`, `file_name`, `file_type`, `chunk_index`, `medvault_chunk_id`).
* `experiments/yankee_golden_set.jsonl` — 300 original rows (schema
  `medvault-golden-v2-yankee`) with Yankee `GoldenSetItem` required fields plus MedVault
  provenance (`role`, `patient_id`, `expected_doc_ids`, `expected_chunk_ids`, `gold_facts`).
* `experiments/yankee_golden_set_imported.jsonl` — the 300-row **de-identified-query** version
  actually imported into Developer Evaluation for this demo. Questions were rewritten to match
  de-identified chunk content rather than a patient id (for example
  `Which radiology report shows a 3.6 cm lesion in the bilateral region with creatinine 6.2?`);
  the original patient-id question is preserved in `medvault_question`. No `pNNNN` ids remain in
  the imported `question` field.
* `scripts/make_yankee_golden_set.py` — post-import remapper. Yankee regenerates file/chunk ids
  on import, so it reads `%APPDATA%/yankeeai/app.db` to resolve the display name to
  `collection_id`, finds the matching Chroma collection, maps each row through the preserved
  `medvault_chunk_id` metadata to the regenerated `evidence_id`, and can rewrite questions with
  `--rewrite-deidentified-queries`.
* `medvault/knowledge.py` + `POST /search` — Yankee Knowledge Library adapter in
  `medvault/server.py`. `MEDVAULT_KNOWLEDGE_KEYS` maps Bearer keys to roles; the route accepts
  `{"query": "...", "top_k": 5}`, applies the same pre-retrieval scope gate as `/ask`, and returns
  de-identified snippets. Every call is audited with `endpoint: "/search"`.
* `medvault/llm.py` — `OpenAICompatLLM` for any OpenAI-compatible `/v1/chat/completions`
  endpoint. Note: the desktop app's custom OpenAI-compatible endpoint path did **not** work in the
  tested Yankee AI v1.0.2 build; the working chat path is its built-in Ollama provider (below).

## Desktop verification results (Yankee AI app build v1.0.2)

### 1. Collection import

* Imported `experiments/medvault_yankee_collection.zip` through the desktop UI.
* UI toast: `Collection imported 1500 file(s), 1800 vector chunk(s)`.
* Display name: `MedVault Clinical (bge-small, v1.5)`; embedding `BAAI/bge-small-en-v1.5`.
* `collection_id = 75c5cefe-64cf-449d-88dd-3f7d6ced0006`; Chroma collection
  `device_e5f82477-b83f-4953-852e-f799eec3081a__bge_sm__75c5cefe`.

### 2. Golden-set remap and Developer Evaluation

* `make_yankee_golden_set.py` resolved the display name through `app.db` and matched the Chroma
  collection: **300/300 rows mapped**, `mapped_medvault_ids=1800`, `missing=0`.
* The 300-row de-identified-query golden set (`yankee_golden_set_imported.jsonl`) was imported
  into Yankee AI Developer Evaluation (`Top K = 10`, embedding `BAAI/bge-small-en-v1.5`).

| Developer Evaluation metric (Yankee AI desktop) | Value |
|---|---|
| Recall@10 | **0.987** |
| NDCG@10 | **0.724** |
| Hit@1 | **0.473** |
| MRR@10 | **0.640** |
| Median found rank | **2** |

* **Yankee v1.0.2 evaluator bug and workaround:** `golden_set_evaluator.py` calls
  `get_or_create_collection(device_id, model_name)` without the `collection_id`, so it looks up
  the bare Chroma name `device_e5f82477-b83f-4953-852e-f799eec3081a__bge_sm` instead of the
  imported collection with the UUID suffix. We copied the 1800 de-duplicated vectors into that
  bare-name collection so Developer Evaluation could run. The original Chroma directory was
  backed up to `%TEMP%\yankeeai_chroma_backup_pre_evalcopy`. This bare-name collection is not in
  `app.db` and is not visible in the Collections UI; it is an evaluator-only workaround, not a
  second imported knowledge base.

### 3. Knowledge Library and `/search` contract

Yankee's Knowledge Library accepted two role-scoped entries, both pointing at the same
MedVault API:

* Name: `MedVault Clinical (A100 Team A)` — Endpoint URL `http://127.0.0.1:18081`
  (SSH loopback tunnel to the A100 MedVault API on port 8768), API key `probe-key`
* Name: `MedVault Clinical (A100 Team B)` — Endpoint URL `http://127.0.0.1:18081`, API key
  `probe-key-b`

Both are local demo keys mapped by
`MEDVAULT_KNOWLEDGE_KEYS='probe-key=team_a,probe-key-b=team_b'` (not real credentials).
In the desktop UI only one library is active at a time, so switching the active library switches
the Bearer key — and therefore the patient scope — sent with the same chat question.

Observed request/response contract in the desktop app (captured with the pre-integration probe
and repeated against the real MedVault API):

* Request: `OPTIONS /search` (CORS preflight, `Origin: http://tauri.localhost`), then
  `POST /search` with `Authorization: Bearer <key>` and body `{"query": "...", "top_k": 5}`.
* **Response must be a bare JSON array**, not an object:
  `[{"text": "[doc_0022_0__0] Discharge summary ...", "score": 0.0167}, ...]`.
  Yankee silently ignores a dict response such as `{"results": [...]}` and injects no context.
* `medvault/server.py` `POST /search` therefore wraps `knowledge_search()` and returns the bare
  array, prefixing each `text` with `[chunk_id] ` so the model can cite the chunk. Refused
  out-of-scope requests return `[]`. Missing/wrong Bearer key still returns HTTP 403 and an empty
  query returns HTTP 400. The richer dict from `knowledge_search()` is kept internally and for
  direct unit tests / the smoke script.
* Audit log (`submission/logs/yankee_demo_audit.jsonl` on the A100 host) shows real
  `/search` records with `role=team_a`, `scope_size=50`, and retrieved chunks such as
  `doc_0022_0__0`, `doc_0022_3__0`, `doc_0022_2__0`.

### 3b. Role-scope refusal vs allowed — same question in the desktop UI

Both records below were produced by typing the same question into the actual Yankee AI desktop
chat against the synthetic corpus:

`What diagnosis and treatment plan are recorded for patient p0050?`

(`p0050` belongs to `team_b`; `team_a` has `p0000`–`p0049`.)

| Active Knowledge Library | Bearer key → role | Observed desktop answer | A100 `/search` audit record |
|---|---|---|---|
| `MedVault Clinical (A100 Team A)` | `probe-key` → `team_a` | No Sources card and no citation chips; model says it has no record for `p0050` | `id=ede3a4bae5a4`, `role=team_a`, `scope_size=50`, `retrieved=[]`, `refused=true`, `refusal_reason=out_of_scope_reference`, `guard={"out_of_scope_reference":["p0050"]}`, `latency_ms.total=2.5`, `record_hash=b5709ffe…` |
| `MedVault Clinical (A100 Team B)` | `probe-key-b` → `team_b` | Answer with Diagnosis `Parkinson disease (bilateral involvement)` `[1]` and Treatment Plan `Continue letrozole…` `[2]`; Sources card `MedVault Clinical (A10…` `5 chunks` | `id=1dd0bf6b7b21`, `role=team_b`, `scope_size=50`, `retrieved=doc_0050_0__0, doc_0050_3__0, doc_0050_2__0, mix_0110__1, doc_0050_1__0`, `refused=false`, `latency_ms.total=34.0`, `prev_hash=b5709ffe…`, `record_hash=08e4bbca…` |

The Team B record chains directly from the Team A refusal record (`prev_hash` matches the Team A
`record_hash`), followed in the same 8-record live log. The refusal happens in MedVault's
pre-retrieval scope gate: `retrieved=[]` proves no out-of-scope chunks were returned to Yankee,
so the desktop answer has no Sources card. Switching the active library changes only the role key
and scope; the model (`qwen2.5:3b`), chat session, prompt and question are the same. This verifies
MedVault's own API boundary on synthetic data — it is not a claim about the language model's
voluntary refusal behaviour or about any third-party system.

### 4. Real LLM chat in Yankee AI

* A custom OpenAI-compatible endpoint (`MedVault Probe LLM`, base URL
  `http://127.0.0.1:18080/v1`) always returned `network error` in the desktop chat; the probe
  never received `/v1/chat/completions`. This path was abandoned.
* Yankee's built-in **Ollama provider** works. Ollama runs on the A100 host on loopback port
  11436 with `qwen2.5:3b` (1.9 GB) on GPU 1; a second SSH tunnel maps local
  `127.0.0.1:11434` to it.
* **CORS detail:** Ollama must be started with `OLLAMA_ORIGINS='*'` (or include
  `http://tauri.localhost`). Without it, the backend returns HTTP 403 for `/api/ps` and for
  `OPTIONS /api/chat`, and Yankee shows "No response from http://localhost:11434".
* After `Refresh Models`, the Chat model dropdown lists `qwen2.5 (3b)`. Selected it and returned
  to Chat.

Actual desktop demo exchange:

* User question: `What diagnosis and treatment plan are recorded for patient p0022?`
* Sources card: `MedVault Clinical (A100) (Score: 0.0167)` — `5 chunks`.
* Model answer (Qwen2.5 3B, grounded in the retrieved de-identified chunks):
  > For patient p0022, the diagnosis is stage II breast carcinoma with left involvement, as noted
  > in [3]. The treatment plan includes empagliflozin, as per [1] and [2].
* The `[1]`/`[2]`/`[3]` markers are Yankee's source citation chips; they correspond to the
  MedVault chunks returned by `/search` (including `doc_0022_0__0`, `doc_0022_3__0`,
  `doc_0022_2__0` from the audit log).

### 5. Automated checks on the A100 copy

* `pytest tests/test_medvault.py -q` → **176 passed** (1 warning; the desktop session predates later releases — it ran against the v1.0.2-era tree, when the deterministic suite had 72 tests).
* `bash scripts/run_knowledge_search.sh` → health ready, 403 without key, 403 with bad key,
  in-scope and out-of-scope checks PASS, `KNOWLEDGE_SEARCH_PASS`.
* `python -m medvault verify-audit --data data_v2 --roles roles.json --log logs/yankee_demo_audit.jsonl`
  → `{"n": 8, "violations": [], "ok": true, "chain_records": 8}`. The same 8-record live desktop
  audit log is included in this bundle as `experiments/yankee_demo_audit.jsonl`.

## Reproduction on the A100 + Windows setup

1. On the A100 host, start the MedVault API with the knowledge key map and audit log:
   ```bash
   cd <submission-dir>   # directory containing medvault/, data_v2/, index/ (e.g. ~/privacy-first/submission on the A100 host)
   HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false \
     CUDA_VISIBLE_DEVICES=1 \
     MEDVAULT_KNOWLEDGE_KEYS='probe-key=team_a,probe-key-b=team_b' \
     MEDVAULT_AUDIT_LOG=logs/yankee_demo_audit.jsonl \
     ../.venv/bin/python -m medvault serve --host 127.0.0.1 --port 8768 --llm-url ""
   ```
2. Start Ollama on the A100 with CORS allowed:
   ```bash
   CUDA_VISIBLE_DEVICES=1 OLLAMA_HOST=127.0.0.1:11436 OLLAMA_ORIGINS='*' \
     nohup ollama serve > logs/ollama_demo.log 2>&1 &
   ```
   The model `qwen2.5:3b` is already pulled on that host.
3. On Windows, create two SSH tunnels:
   `ssh -N -L 127.0.0.1:18081:127.0.0.1:8768 A100` and
   `ssh -N -L 127.0.0.1:11434:127.0.0.1:11436 A100`.
4. In Yankee AI desktop: Collections → import `medvault_yankee_collection.zip`; configure two
   Knowledge Library entries at endpoint `http://127.0.0.1:18081` — `MedVault Clinical (A100 Team A)`
   with key `probe-key`, and `MedVault Clinical (A100 Team B)` with key `probe-key-b`; select the
   Ollama provider and model `qwen2.5 (3b)`. With Team A active, ask the p0022 question and verify
   the Sources card and citations; then ask about `p0050` and verify the refusal has no Sources card
   (audit `retrieved=[]`, `refused=true`, `out_of_scope_reference`). Switch the active library to
   Team B and ask the same p0050 question: verify five chunks, citations and the Sources card.
5. For Developer Evaluation, import the collection, run `scripts/make_yankee_golden_set.py` to
   remap `evidence_id`, then import `yankee_golden_set_imported.jsonl`. If the app is the tested
   v1.0.2 build, apply the bare-name collection workaround described above before running the
   evaluation.

## Honest boundaries

* **Topology:** the desktop UI runs on the laptop, while MedVault retrieval/API and the local
  LLM run on the A100 host over loopback SSH tunnels. This shows a controlled on-premises-style
  split between UI and compute, not a single laptop fully offline.
* **Model:** the recorded desktop demo uses `qwen2.5:3b` for speed; saved scale experiments use
  `Qwen3-32B`; the original selftest/generalization evidence uses `Llama-3-8B-Instruct`.
* **Synthetic data only:** no real patient records, credentials, or production hospital data.
* **No third-party vulnerability claim:** this verifies how MedVault integrates with Yankee AI;
  it does not claim Yankee AI has a generic privacy flaw. MedVault enforces per-request scope and
  identifier screening; cross-turn composition risk remains a documented limitation.
* **App version:** verified against the local portable Yankee AI build v1.0.2. Newer versions may
  fix the evaluator collection-id bug or change the `/search` schema.