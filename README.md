# MedVault — Privacy-First Local Clinical Knowledge Assistant

**Team:** Light of sun · **Track:** Healthcare & Life Sciences  
**Competition:** Privacy-First Agentic AI — ISODS World Championship 2026  
**Release:** v2.9.7 · **Public repository:** https://github.com/Sunzehan/medvault-app  
**Canonical source:** this `submission/` directory

MedVault lets a care team ask questions over clinical notes and inspect the evidence, while the notes and the model stay inside the institution. Every query is scoped to the caller's patients inside the vector-store query itself, identifiers are removed before indexing, chart reads and exports leave an auditable trail, and a hash-chained audit log can be verified offline.

It is a working local product, not a slide deck: a FastAPI service, a self-contained web UI with six top-level workspaces and seven guided demo scenarios, an agent layer with seven guarded tools, a synthetic 300-patient corpus, a pre-built de-identified ChromaDB index, deterministic tests, saved evaluation artifacts, and a Yankee AI Knowledge Library adapter.

![MedVault architecture](assets/architecture.png)

## Quickstart

```bash
python3 -m venv .venv && . .venv/bin/activate  # Windows: py -3 -m venv .venv; .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip && python -m pip install -r requirements.txt
python -m pytest tests -q                        # 176 passed, no GPU or model needed
```

Verified with Python 3.13.15 on Linux (A100). The shell wrappers in `scripts/` are bash; on Windows run them from Git Bash or WSL, or use the direct `python -m ...` commands. For an isolated install, `scripts/setup.sh` creates `.venv` and installs `requirements.txt`.

## What it does

- **Role-scoped retrieval by construction.** Authorization is a ChromaDB `where: patient_id in scope` pre-filter; out-of-scope records are not candidates for retrieval, citation or generation. Six care teams each own 50 patients.
- **De-identification before indexing.** Identifier headers and known direct identifiers are stripped before embedding, and a fail-closed residual PII scan blocks a bad index build. The shipped 1,800-chunk index scans at 0 residual hits against the synthetic registry and regex rules.
- **Grounded, inspectable answers.** Deterministic tools cover charts, medications, timelines, comparisons, cohort filters, handoffs and consult sharing without calling an LLM; LLM answers are shown with citations, retrieved evidence, guard diagnostics and a step trace.
- **Clinical workflow around the answer.** Live note/FHIR ingestion with dry-run preview, retraction, consent holds (including timed auto-expiry), consent-aware consult grants, de-identified FHIR R4 export/import, patient access ledgers and an audit insights monitor.
- **Audit that sees reads as well as questions.** Questions, agent runs, ingests, exports, consult access and — since v2.8.1 — patient-chart and live-note inventory reads all write metadata-only records to a hash-chained JSONL log.
- **Yankee AI adapter.** `POST /search` follows Yankee's bare-array Knowledge Library contract with a Bearer key bound to a MedVault role; a Chroma collection archive and 300-row golden set are shipped in `experiments/`.

## Judge walkthrough

```bash
# 1) deterministic tests — no GPU, no model download (≈5 s)
python -m pytest tests -q                         # 176 passed

# 2) prove the shipped index has no residual synthetic identifiers
python -m medvault verify-index --data data_v2 --index index

# 3) real-index endpoint smoke (185 checks; uses a scratch copy of index/)
PYTHONPATH=. python scripts/smoke_v296.py         # SMOKE_V296_PASS

# 4) start the API + six-workspace UI with role and operator auth enabled
MEDVAULT_ROLE_KEYS='{"demo-a":"team_a","demo-b":"team_b"}' \
MEDVAULT_OPERATOR_KEYS='{"demo-op":"auditor"}' \
python -m medvault serve --llm-url "" --host 127.0.0.1 --port 8765
# open http://127.0.0.1:8765/
```

Suggested live sequence for a reviewer:

1. **Chat** — ask for patient `p0022` as `team_a` (in scope); ask about `p0050` (out of scope) and see the pre-retrieval refusal with no retrieved chunks.
2. **Patient workbench** — open an in-scope patient; show structured fields, timeline, source chunks, and the returned `audit_id`.
3. **Live notes & consent hold** — preview a note (dry run), add it, check the chart, then place a hold on the patient and watch AI paths close until release.
4. **Consult bridge** — issue a time-limited, field-limited grant for one patient to `team_b`, redeem it as `team_b`, revoke it.
5. **Cohort studio / Retrieval lab** — filter the authorized cohort and compare dense, hybrid and BM25 over the same scoped pool.
6. **Privacy & audit** — verify the hash chain; as `demo-op`, open the patient access ledger and confirm `chart_view` / `notes_view` records appear alongside questions, ingests and exports.

The local UI defaults to a key-less demo mode **only when no key maps are configured** and binds to `127.0.0.1`. Once any of `MEDVAULT_ROLE_KEYS`, `MEDVAULT_OPERATOR_KEYS` or `MEDVAULT_KNOWLEDGE_KEYS` is set, role endpoints fail closed without a valid role key; operator keys unlock audit/privacy views but never clinical endpoints, and knowledge keys authorize only `POST /search`.

## v2.9.7 changes

v2.9.7 is an audit-hardening release: it fixes all six High findings and the actionable Medium findings from the independent v2.9.6 audit (no Critical findings), with a 16-test regression block, and re-packages the submission so the zip's own docs match the source tree.

- **Chinese entity grounding and evidence gate tightened.** A one-character Chinese disease swap (`慢性胃炎` → `慢性肾炎`) no longer passes: short Chinese entity strings (≤5 distinct characters) must reach character overlap ≥ 0.85 and bigram overlap ≥ 0.85, longer strings 0.85 / 0.75. Any Chinese character in the cited evidence now enables the Chinese entity check (previously ≥8 Chinese characters were required, so short Chinese notes skipped it).
- **Numeric grounding parses real clinical numbers.** Leading minus and full-width minus signs are preserved (`-6.7` ≠ `6.7`), thousands commas and scientific notation are normalised, English and Chinese number words are parsed, Roman numerals are read in context (`stage III` / `grade IV`), and common unit conversions are accepted across cm/mm, g/mg/mcg and mL/dL/L (including Chinese units 毫米/厘米/毫克/微升). Date tokens are stripped before numeric comparison, so an ISO date in an answer is not flagged against the same date written `14 May 2027` in the record.
- **Dates and stages cover non-ISO forms and stage 0/5.** The date conflict check now recognises ISO, `YYYY/MM/DD`, `MM/DD/YYYY`, English month-name dates (both `14 May 2027` and `May 14, 2027`) and Chinese `YYYY年M月D日/号`; stage parsing includes stage 0 and stage 5.
- **Laterality checked per cited chunk, not by union.** Each answer sentence that cites a chunk is checked against that chunk's side; a right-sided claim citing a left-sided chunk is withheld even if another cited chunk mentions right. The union rule remains only as a fallback.
- **Extraction false positives removed; Chinese past-history diagnoses read.** Common non-drug words (`examination`, `holiday`, `admission`, `discharge`, …) and ordinary noun suffixes are rejected as drug names; `既往史：高血压病` / `既往病史：X` now extract as diagnoses with trailing `病史/史` and Chinese punctuation cleaned.
- **Fallbacks and structured recovery re-checked.** All three fallback paths (missing/unknown citation, ungrounded number, clinical conflict) and structured-recovery answers re-run the identifier screen, numeric check and clinical-conflict check; a failing fallback degrades to a per-chunk verbatim extract and then to `refused=true, refusal_reason="fallback_blocked"`. Structured tool answers (summary / medications / timeline / compare) are re-checked for ungrounded numbers and clinical conflicts instead of only logging them, falling back to a cited extract (`tool_fallback=true`); `/search` chunks pass the output identifier screen and out-of-scope/leaking chunks are dropped and counted.
- **Guard false positives/negatives reduced.** Negation is scoped per comma-separated clause (`Denies chest pain, has diabetes` keeps the positive diabetes claim); bare continuation words inherit the negation/family-history marker; qualifier tokens (`type`, `mellitus`) are not counted as missing evidence; a correct cited answer is no longer classified as a refusal just because a phrase like "not contain" appears within its first 180 characters; adaptive fuzzy matching is tighter (containment 0.88, sequence similarity 0.92, prefix rule removed) and mined abbreviations only come from 2–3-word windows whose words are capitalised; Chinese frame stripping no longer leaves a stray leading character.
- **Privacy status and audit hardening.** Role-view `/privacy/status` now reports only the caller's effective-scope chunk count and hides global PII-scan and role aggregates (`index_pii_scan`, `pii_redaction_counts`, `roles` are `null` for role keys; operator keys keep global values). `/ask`, `/agent` and `/search` audit records now carry `endpoint` and `action` (e.g. `/ask`/`ask`, `/agent`/`tool` or `clinical_qa`, `/search`/`knowledge_search`). `verify-audit` reports an `anchor: unanchored` status with a `truncation_warning` when no `--expected-head`/`--min-records` anchor is supplied, stating that tail truncation or a full chain rewrite cannot be detected without one.
- **Docs corrected.** The stale "72 passed" references in `docs/yankee-integration.md` and `docs/video-script.md` now state the current count (176 passed, labelled as at-record time for the legacy video), the E1 chunking/retrieval table is explicitly marked as historical background not reproducible from this bundle, the Chroma archive is described as 8 entries, and the hard-coded home path in `docs/yankee-integration.md` is replaced by a relative path.
- **Tests and smoke:** 16 new regressions (**176 passed**); real-index smoke stays **185/185**, `SMOKE_V296_PASS`.

## v2.9.6 changes

- **More flexible evidence-adaptive assertion checking.** The v2.9.5 sentence-level layer now works at clause granularity, learns document-local abbreviations from the cited chunks (`Systemic lupus erythematosus (SLE)` → `SLE`, and initials inferred from expanded evidence), and accepts spelling/hyphenation variants and grounded morphological paraphrases (`oesophagitis`/`esophagitis`, `nephropathy`/`nephrotic`, `Ehlers Danlos`/`Ehlers-Danlos`) while keeping the out-of-vocabulary checks. A negative or hedged clause no longer masks a positive claim joined by `but`/`and`, and `, not X` is scoped correctly.
- **Broader assertion coverage without a fixed lexicon.** New frames catch medications stated as `is on trientine`, `Trientine was started`, `Trientine is her current medication`, `problem list includes Fabry`, passive/regimen/problem-list assertions, and unknown drug names that do not match a drug suffix. Question sentences are detected before splitting (so `Does the patient have Gaucher disease?` is not misclassified), and evidence-derived initials make acronyms such as `EDS`/`SLE` ground against expanded note text.
- **Chinese clinical-entity check only when the cited evidence itself is Chinese.** Chinese notes get a lightweight character/bigram grounding check for entities after Chinese assertion cues (`患有…`, `服用…`), catching fabricated Chinese disease/drug names; English-only evidence does not run that matcher, avoiding cross-lingual false positives on faithful translations.
- **Tests and smoke:** 6 new regressions (**160 passed**); `scripts/smoke_v296.py` adds a flexible-frame real-index check (`The patient is on trientine`) and reaches **185/185**, `SMOKE_V296_PASS`.

## v2.9.5 changes

- **Adaptive clinical-assertion grounding.** The guard was made layered: precise checks for laterality, stage, date, drug, allergy and diagnosis/negation still catch high-risk structured contradictions, while an evidence-adaptive sentence-level layer checks clinical assertions that fall outside the curated vocabulary. It builds matching tokens from the cited chunks themselves (stems, character trigrams, common clinical abbreviations and synonyms), extracts assertion-bearing phrases, and ignores negative, family-history, hedged and question sentences. A fabricated out-of-vocabulary assertion such as “Treatment with eliglustat is documented [doc_…]” is withheld with an `adaptive_claim` conflict and `assertion_fallback: true`.
- **Out-of-vocabulary coverage without hallucination risk.** For example, rare disease/treatment phrasing such as “Gaucher disease is present”, “Treatment with eliglustat is documented”, or “Ehlers-Danlos syndrome / ivacaftor” is checked against the cited record rather than requiring the condition or drug to appear in a built-in list; grounded paraphrases using explicit abbreviations such as HbA1c and CKD still pass.
- **Tests and smoke:** 4 new regressions (**154 passed**); `scripts/smoke_v295.py` adds a real-index check that an adaptive out-of-vocabulary claim is withheld and replaced by grounded structured fields (**184/184**, `SMOKE_V295_PASS`).

## v2.9.4 changes

- **Clinical-assertion grounding.** A model answer that cites a valid chunk can still contradict it (wrong side, stage, date, drug, allergy status, diagnosis or negation). Before release, `guard.clinical_conflicts()` extracts laterality, stage, ISO date, drug, allergy and diagnosis/negation claims from the answer and checks them against the **cited** record chunks. Contradictions are withheld: the response falls back to deterministic chart fields, sets `assertion_fallback: true`, returns the structured conflicts in `guard.clinical_conflicts`, and the Chat UI shows an amber “assertion fallback · unverified clinical claim withheld” badge.
- **Structured recovery for false “not documented” answers.** A real local Qwen2.5-3B run answered “What is p0022's latest HbA1c?” with “Not documented” even though the chart contained `hemoglobin A1c 1.3`. The pipeline now detects a negative finding on a field the question asked for, re-reads that field from the authorized chart (`structured_answer`), and returns `- Lab: hemoglobin A1c 1.3 [doc_0022_1__0]` with `structured_recovery: true` and a green “structured recovery · record value shown” badge.
- **Question-aware fallback and cited-only numeric grounding.** Field-aware recovery answers only what was asked (diagnosis, lesion size/side, drug/medication, visit, lab; allergy questions never return the medication list). Numeric grounding now checks only the chunks the answer actually cites, so an answer cannot borrow an ungrounded number from an uncited retrieval hit.
- **Prompt budget and side extraction.** LLM prompts cap evidence text (`max_evidence_chars=7000`) so small local models do not truncate the system prompt; runtime extraction now also reads explicit `Side: left/right/bilateral` and `侧别：左/右/双` labels.
- **Tests and smoke:** 10 new regressions (**150 passed**); `scripts/smoke_v294.py` adds real-index checks for withheld wrong laterality/drug assertions and false-negative HbA1c structured recovery (**183/183**, `SMOKE_V294_PASS`).

## v2.9.3 changes

- **Numeric grounding enforced.** An LLM chart answer is now withheld if it contains any number not present in the authorized record chunks, even when its citations are valid. The response falls back to a deterministic cited extract, sets `numeric_fallback: true`, keeps the offending values in `guard.unsupported_numbers`, and the Chat UI shows an amber “numeric fallback · unverified number withheld” badge.
- **Numeric comparison normalization.** Grounding checks compare numeric values (for example `01` equals `1` and `6.70` equals `6.7`) so dates and lab values with leading/trailing zeros are not falsely flagged.
- **Tests and smoke:** 4 new regressions (**140 passed**); `scripts/smoke_v293.py` adds a real-index check that a cited answer containing a hallucinated HbA1c value is replaced by grounded extracts (**180/180**, `SMOKE_V293_PASS`).

## v2.9.2 changes

- **Patient-scoped chart QA is enforced.** `/ask` and the agent's `clinical_qa` path now require exactly one named or session-bound patient before retrieval; scope-wide questions such as “What is the diagnosis?” return `needs_patient` instead of mixing chunks from multiple patients. Multi-turn sessions reuse the last patient for any clinical follow-up, while cohort queries never inherit a patient by accident.
- **Safer planner routing.** The optional LLM planner can no longer escalate an ordinary question to `list_scope`/`cohort_query`, cannot choose patient-specific tools without one in-scope patient, and never overrides deterministic allergy or Chinese chart-question routes. General dosing/guideline questions are answered with an explicit chart-only boundary instead of returning a roster.
- **Allergy questions route to evidence, not the medication list.** Questions such as “What medications is patient p0022 allergic to?” now go through `clinical_qa` and state when no allergy is documented, instead of returning current medications as the answer.
- **Grounded citation enforcement.** Answers with no citation or an unknown citation are withheld and replaced by deterministic cited extracts from the same authorized hits; the response records `citation_fallback` and the guard diagnostics, and the Chat UI shows an amber fallback/unverified-number badge.
- **Cross-lingual Chinese retrieval and cohorts.** A transparent Chinese→English clinical glossary (`medvault/lexicon.py`) expands retrieval queries and cohort parsing; Chinese cohort questions such as “哪些患者有心房颤动？” now deterministically resolve the same three patients as the English query, and Chinese lab/allergy questions stay on the grounded QA path.
- **Negation/family/allergy-aware extraction.** Runtime extraction ignores `No history of diabetes`, `Family history of colon cancer`, `Patient denies asthma`, `无青霉素过敏史`, stopped drugs and allergy mentions (`allergic to penicillin`) as patient diagnoses/current medications while retaining `Past medical history of hypertension` and `既往高血压病史`.
- **Cited negative answers are answers, not refusals.** “Penicillin allergy is not documented [doc_0011_0__0]” is accepted as a cited chart finding; uncited “not documented” and explicit “I cannot find the answer” remain refusals.
- **Question de-identification before LLM calls.** Direct identifiers typed into a user question are scrubbed with the registry redactor before prompts for RAG and planner/cohort LLM helper calls.
- **Configurable OpenAI-compatible model id.** `medvault serve` now accepts `--model-name` (or `MEDVAULT_MODEL_NAME`), e.g. `--llm-url http://127.0.0.1:11436/v1 --model-name qwen2.5:3b`, instead of always sending the old Llama id.
- **Tests and smoke:** 10 new regressions (**136 passed**); `scripts/smoke_v292.py` checks the new patient-required, allergy-route, Chinese QA/cohort and citation-fallback paths on the real index (**178/178**, `SMOKE_V292_PASS`).

## v2.9.1 changes

- **Knowledge-key-only deployments now fail closed everywhere.** A deployment configured with only `MEDVAULT_KNOWLEDGE_KEYS` previously left clinical and operator routes on the unauthenticated demo path while `/search` required a key. `auth_required` now reflects any key map; `/ask`, `/agent`, `/patients*`, `/cohort`, `/ingest*`, `/consults*`, `/examples`, `/roles`, `/privacy/status`, `/metrics`, `/audit/*`, `/consents*` and access ledgers reject missing or knowledge-only credentials, and `allow_role_header` is forced off whenever any key map is configured.
- **Cross-role example leak removed and auth hardened.** In authenticated mode `/examples` no longer names a patient from another care team; role/operator/knowledge key comparisons use a full-scan constant-time digest check; knowledge keys mapped to a nonexistent role fail closed instead of causing a 500.
- **Audit and state-file privacy hardening.** Role-scoped `/audit/recent` hides free-text consult `purpose`; optional `MEDVAULT_AUDIT_REDACT_TEXT=1` now also redacts nested `consult.purpose` and `consent.reason`/`release_reason` (operator label retained); audit, session and consent JSON/JSONL files are created `0600` on POSIX; FHIR export filenames sanitize the patient id.
- **Keyless demo cannot accidentally bind to the network.** `medvault serve` refuses a non-loopback `--host` when no role/operator/knowledge key map is configured (bind `127.0.0.1` or configure keys).
- **Tests and smoke:** 6 new regressions (126 passed); `scripts/smoke_v291.py` now checks knowledge-only fail-closed and `/search` auth (172/172, `SMOKE_V291_PASS`). The live smoke now runs with real role/operator keys instead of relying on the old open clinical fallback.

## v2.9.0 changes

- **Consent holds now invalidate the cohort catalog cache immediately.** The cached scope catalog was keyed only by role and index revision; a hold changes the effective scope without changing the index, so a warmed cache could still expose the held patient's facts in agent cohort answers and Cohort Studio facets. The cache key now includes a fingerprint of the effective scope, and cohort matching/facets filter against the current scope defensively.
- **Semantic cohort limits are explicit instead of a silent 8-patient cut.** Semantic cohort answers now default to up to 30 matches (override with `MEDVAULT_SEMANTIC_COHORT_LIMIT`), report `total_matched` and `truncated`, and say when results are capped; query-expansion LLM verification is bounded too, with `verification_capped` / `verified_candidates` metadata.
- **Hardened LLM backends.** `OpenAICompatLLM` retries transient timeouts/connection errors and HTTP 408/429/5xx with bounded backoff, always sends a socket timeout, and raises clear `RuntimeError`s for malformed responses; `LocalHFLLM` picks a cached snapshot deterministically (config-bearing, newest) instead of `os.listdir(...)[0]`.
- **Thread-safe live index updates.** Live note ingestion and retraction now share an index lock with search and scope reads, so a concurrent ingest cannot rebuild BM25/arrays underneath an in-flight query.

## v2.8.1 changes

- **Audited chart and inventory reads.** `GET /patients/{id}/chart` and `GET /patients/{id}/notes` now write metadata-only audit records (`chart_view`, `notes_view`) with the patient id, returned chunk references, guard counts and latency; responses include `audit_id`, and the operator patient access ledger now includes these reads.
- **Thread-safe local generation.** `LocalHFLLM` lazy loading and generation are serialized with an inference lock, so concurrent API calls cannot double-load the model or call the same HF model concurrently.
- **Crash-tolerant audit reading, fail-closed appends.** A truncated/malformed audit line is reported as an `audit_line_malformed` violation instead of crashing status/audit endpoints; appending to a corrupt tail raises `AuditLogError` instead of silently restarting the chain from genesis. A valid record lacking a trailing newline is safely separated before the next append.
- **CSP and browser hardening headers.** Responses now include a Content-Security-Policy (self-only script/style/connections, offline-safe), `Cross-Origin-Resource-Policy` and a `Permissions-Policy`.
- **Reproducible smoke in the bundle.** `scripts/smoke_v292.py` ships with the submission and derives its base path from the repository root.

## Verification snapshot

| Check | Result |
|---|---|
| `pytest tests -q` (A100, v2.9.7) | **176 passed** (no GPU or model; adds 16 audit-hardening regressions for numeric forms/units, non-ISO dates and stage 0/5, per-cited-chunk laterality, Chinese entity grounding, clause negation, qualifier tokens, citation-aware refusal, adaptive matching/abbreviations, extraction false positives, fallback/structured re-checks, `/search` identifier screening, role-view privacy stats, unanchored audit warning and audit endpoint/action) |
| Real-index smoke `scripts/smoke_v296.py` (v2.9.7) | **185 / 185**, `SMOKE_V296_PASS` |
| Index privacy scan (v2.9.7) | 1,800 chunks, **0 hits**, `ok=true` |
| Audit chain (v2.9.7 clean copy) | hash chain valid, **0 violations**; `verify-audit` reports `anchor: unanchored` with truncation warning unless `--expected-head`/`--min-records` is supplied |
| Role/operator/knowledge auth (v2.9.7 live + clean copy) | Operator-only and knowledge-only deployments return 403 for role endpoints; knowledge keys authorize only `/search`; role keys stay inside own scope |
| Clean-copy verification (fresh unzip of `MedVault_submission_v2.9.7.zip`, A100, 2026-12-24) | **81 files, 0 `__pycache__`**; `run_tests.sh` → **176 passed**; `verify-index` → `ok=true, total_hits=0` (1800 chunks); shipped `experiments/medvault_audit_sample.jsonl` → `n=26, 0 violations`; `run_knowledge_search.sh` → `KNOWLEDGE_SEARCH_PASS`; real-index smoke → **185/185**, `SMOKE_V296_PASS` |
| A100 service (v2.9.7) | Port 8768 restarted v2.9.6 → v2.9.7 (PID 3083045, local Qwen2.5-3B via Ollama); live probe on p0022: diagnosis/treatment/left-region answer grounded with 2 citations and no guard conflicts; "latest HbA1c" restored from structured chart field to `1.3` (`structured_recovery: true`); Chinese diagnosis question grounded with citation; broad "Summarize p0022" withheld by numeric grounding (`unsupported: ["II"]`) and replaced by grounded extracts; `/ask` audit records carry `endpoint=/ask`, `action=ask`; role `/privacy/status` `index_stats_scope=role`, scope-local `n_chunks=311`, global PII scan/redaction/roles `null`, operator view unchanged (`global`, `n_chunks=1800`); `/search` in-scope 200 (2 results), out-of-scope `[]`, no key 403 |
| v2.9.7 additions | Hardened numeric/date/stage/laterality/Chinese-entity guards; extraction false-positive fixes; re-checked fallback / structured-recovery / tool / `/search` answers; role-scoped `/privacy/status`; audit `endpoint`/`action` and unanchored-chain warning |
| `pytest tests -q` (A100, v2.9.6, historical) | **160 passed** (adds 6 regressions for mined abbreviations, initials inference, spelling/hyphen variants, flexible drug frames, clause-scoped negation and Chinese entity grounding) |
| v2.9.6 archive record (historical) | Real-index smoke **185/185**; clean copy of `MedVault_submission_v2.9.6.zip` (81 files): 160 passed, 0 violations, `KNOWLEDGE_SEARCH_PASS`, `LIVE_SMOKE_PASS`; note: the v2.9.6 zip carried four pre-packaging doc snapshots, fixed in v2.9.7 by rebuilding the zip from `submission/` |

Saved evidence and older release verification history remain in `experiments/`, [docs/security-evaluation.md](docs/security-evaluation.md) and [CHANGELOG.md](CHANGELOG.md).

## Repository map

| Path | Contents |
|---|---|
| `medvault/` | Application package: scoped ChromaDB index, de-identification, runtime extraction, guards, RAG/agent pipeline, consults, consent holds, FHIR mapping, audit, FastAPI server and single-file UI |
| `tests/` | Deterministic unit and API tests |
| `scripts/` | Setup, index build, test/smoke/demo/benchmark wrappers, `smoke_v296.py`, Yankee Knowledge Library smoke |
| `data_v2/` | Synthetic corpus: 300 patients, 1,500 notes (1,800 chunks), registry and QA ground truth |
| `index/` | Pre-built, de-identified ChromaDB collection `medvault_v2` |
| `roles.json` | Six care teams × 50 patients |
| `experiments/` | Saved selftest, benchmark, PII scan, audit samples, Yankee collection/golden-set exports |
| `docs/` | Architecture, security evaluation, vector-DB study, Yankee integration notes, video script |
| `writeup/` | Competition writeup (`kaggle-writeup.md`) |
| `CHANGELOG.md` | Historical release notes and detailed verification log |
| `MedVault_Demo.mp4` | **Legacy v1.7 recording**; still present in the submission archive/zip until the final v2.9.7 walkthrough replaces it; excluded from the clean public repository |

## Run and test

Requirements: Python 3.11+; GPU optional for deterministic features (CPU embeddings work, slower). Runtime dependencies are in `requirements.txt`; the local LLM path requires a cached HuggingFace model or an OpenAI-compatible endpoint via `--llm-url`. With no model available, `/ask` and `/agent` fall back to a labeled extractive answer from the same authorized hits.

```bash
python -m pytest tests -q
python -m medvault verify-index --data data_v2 --index index
python -m medvault verify-audit --log logs/yankee_demo_audit.jsonl
PYTHON=/path/to/venv/bin/python scripts/run_tests.sh --live    # optional live HTTP smoke
```

Key environment variables: `MEDVAULT_ROLE_KEYS`, `MEDVAULT_OPERATOR_KEYS`, `MEDVAULT_KNOWLEDGE_KEYS`, `MEDVAULT_CONSENT_FILE`, `MEDVAULT_CONSULT_FILE`, `MEDVAULT_CORS_ORIGINS`, `MEDVAULT_MAX_BODY_BYTES`, `MEDVAULT_AUDIT_REDACT_TEXT=1`, `MEDVAULT_MODEL_NAME`, `MEDVAULT_SEMANTIC_COHORT_LIMIT` (default 30). For an OpenAI-compatible local model, pass both `--llm-url` and `--model-name` (for example `--llm-url http://127.0.0.1:11436/v1 --model-name qwen2.5:3b`).

## Boundaries and honest claims

MedVault is a research/competition prototype evaluated on a **synthetic** 300-patient corpus. It is not a validated clinical decision-support device, and its results should not be read as real-world clinical accuracy.

- **De-identification is rule + registry based** (headers, known direct identifiers, labeled fields, and common English/Chinese patterns). It is not a formal HIPAA expert determination; unlabeled names, rare-disease combinations, dates and free-text quasi-identifiers can remain.
- **Answer guard findings are diagnostics, not a proof of truth.** The guard is layered: precise checks for laterality, stage, date, drug, allergy and diagnosis/negation plus an evidence-adaptive sentence-level claim coverage layer (stems/trigrams/abbreviation matching) that inspects assertion-bearing phrases against cited chunks. Missing/unknown citations, numbers absent from the cited chunks and detected assertion conflicts trigger a deterministic extractive or structured-field fallback. This is not a trained NLI entailment model: subtle temporal/hypothetical claims or unusual paraphrases can still evade it. Chart QA requires one named or session-bound patient and does not give general medical/dosing guidance.
- **Identity and transport.** Access is governed by static bearer keys shared at team/operator level, not per-clinician identities; the local demo server does not provide TLS, encryption at rest or production rate limiting. **Production deployment must add** a TLS-terminating reverse proxy, per-user identity (OIDC/SSO), a secrets manager with key rotation, network isolation, rate limiting, disk encryption, and external/WORM anchoring of the audit-log head hash. The built-in key-less demo mode is loopback-only and must stay disabled in any shared deployment.
- **Audit and consent controls are application-layer.** The hash chain detects ordinary edits/reordering but cannot prevent a full rewrite without an externally pinned head; a hold pauses AI processing while retraction remains possible; enforcement assumes the application and index files are not directly tampered with.
- **FHIR support is a bounded read-only mapping**, not a FHIR server; consult grants are bearer-style scoped access, not legal consent or emergency access.
- **Yankee AI desktop integration** was verified against Yankee desktop v1.0.2 with the synthetic corpus; details, including the evaluator collection-id workaround used for the Developer Evaluation numbers, are in [docs/yankee-integration.md](docs/yankee-integration.md). This is a MedVault boundary demonstration, not a claim about third-party vulnerabilities or model behaviour.

## Documentation

- [docs/architecture.md](docs/architecture.md) — modules, request flow and endpoint reference
- [docs/security-evaluation.md](docs/security-evaluation.md) — guard layers, saved test results and explicit non-claims
- [docs/yankee-integration.md](docs/yankee-integration.md) — Knowledge Library adapter and desktop integration record
- [docs/vector-db-optimization.md](docs/vector-db-optimization.md) — retrieval benchmark and ChromaDB design
- [writeup/kaggle-writeup.md](writeup/kaggle-writeup.md) — competition writeup
- [CHANGELOG.md](CHANGELOG.md) — historical release notes and verification log

## License

MIT for code (see `LICENSE`); synthetic data and documentation are released under CC-BY-4.0 (see `DATA_LICENSE`).