# MedVault: a privacy-first local clinical knowledge assistant with role-scoped ChromaDB retrieval

**Team:** Light of sun · **Track:** Healthcare & Life Sciences  
**Competition:** Privacy-First Agentic AI — ISODS World Championship 2026  
**Release:** v2.9.7

---

## 1. Problem and vision

A hospital's clinical notes are among its most sensitive and most useful data. Clinicians want to ask grounded questions — "what diagnosis and treatment plan are recorded for this patient?" — and see the exact supporting notes, without shipping records to an external cloud API or allowing one care team to read another team's patients.

MedVault is a working local system built around that boundary. A care team asks in a six-workspace web UI (with seven guided demo scenarios), a local LLM or deterministic tool answers with citation-backed evidence, and a verifier can inspect every step afterward.

### The core design choices

- **Everything stays on premises.** Embeddings, vector search, the local model and the application run inside the controlled environment; the UI is a single self-contained page with no external requests. Saved runs use local Llama-3-8B-Instruct or Qwen3-32B; the Yankee AI desktop integration connects to a local Ollama model through an SSH loopback tunnel.
- **Records are de-identified before indexing.** Identifier headers are stripped and synthetic direct identifiers are replaced with redaction tokens before embedding. A full-index residual scan runs immediately afterward and fails the build on a hit. The shipped 1,800-chunk index scans at 0 hits against the synthetic registry and regex rules.
- **Authorization is enforced inside the vector query.** Each care-team role owns 50 patients. The role scope is passed to ChromaDB as a `where: patient_id in scope` pre-filter, so out-of-scope records are never candidates for retrieval, citation, display or generation. Six care teams cover all 300 synthetic patients with disjoint scopes.
- **A local agent layer over seven guarded tools.** A deterministic router selects grounded clinical QA, patient summary, medications, visit timeline, two-patient compare, list-scope or cohort filter; deterministic tools avoid a model call and every run emits a visible trace. Facts are extracted from authorized retrieved text at runtime — never from a ground-truth file — and multi-valued charts carry per-value chunk citations. Sessions support pronoun follow-ups on the same patient.
- **A live record lifecycle.** A clinician can preview, ingest, inspect and retract notes through the UI or API. Ingestion is scope-checked, de-identified, residual-scanned, chunked, incrementally embedded, added to BM25 and audited. Chart views and live-note inventory reads are also audited (v2.8.1), so the access ledger sees who read a chart, not only who asked a question.
- **Patient consent holds and minimum-necessary sharing.** Operators can pause AI processing for a patient, with an optional TTL and automatic expiry. The Consult bridge lets one role share one patient with another role for a bounded time and subset of structured fields; redemption rebuilds the bundle from current records and is audited, and the grant can be revoked. De-identified FHIR R4 export and bounded Bundle import use the same boundary.
- **Role keys and operator keys are separate.** `MEDVAULT_ROLE_KEYS` maps bearer keys to care-team roles; `MEDVAULT_OPERATOR_KEYS` separately unlocks global audit, privacy, metrics and verification views; `MEDVAULT_KNOWLEDGE_KEYS` only authorizes `POST /search`. Once any of these maps is configured (v2.9.1), role clinical endpoints fail closed without a valid role key, and care-team views hide cross-team records and free-text questions. With no keys configured, the loopback demo keeps a click-through role selector for reviewers.
- **Hash-chained audit with an offline verifier.** Questions, agent runs, ingests, retractions, exports, consult access and chart/inventory reads append records with `prev_hash` / `record_hash`. The verifier checks chain integrity, out-of-scope retrieved references, citation provenance and leaked identifiers. Corrupt lines are reported instead of crashing status views, and appending to a corrupt tail fails closed rather than restarting the chain.
- **Built for Yankee AI.** The bundle ships a self-contained ChromaDB archive, a 300-row golden set and a `POST /search` Knowledge Library adapter that returns Yankee's required bare JSON array. In the Yankee desktop v1.0.2 test, the collection imported as 1,500 files / 1,800 chunks, 300/300 golden rows remapped, Developer Evaluation reached Recall@10 0.987 / NDCG@10 0.724, and role-scoped keys showed Team A's out-of-scope `p0050` question refused before retrieval while Team B received cited chunks. The exact evaluator workaround is documented in `docs/yankee-integration.md`; this is a MedVault boundary demonstration on synthetic data, not a claim about third-party vulnerabilities or model behaviour.

### v2.9.7 at a glance

v2.9.7 is an audit-hardening release that closes the six High and the actionable Medium findings from an independent v2.9.6 audit (Critical 0). The answer guard now separates a Chinese disease name from a one-character look-alike and runs the Chinese entity check whenever the cited evidence contains any Chinese; numeric grounding keeps minus signs, understands scientific notation, English/Chinese number words, contextual Roman numerals and cross-unit values (mm/cm, mg/g, mL/dL/L); dates and cancer stages are parsed beyond ISO/I-IV (English month names, slash dates, Chinese dates, stage 0 and 5); laterality is checked per cited sentence against the chunk it cites instead of a union over all cited chunks; drug extraction stops treating common English words ("examination", "holiday") as medications and Chinese `既往史：` entries are read as diagnoses. Every fallback path, structured-recovery answer, deterministic tool summary and `/search` chunk is re-checked by the identifier, numeric and clinical-conflict guards, degrading to verbatim cited extracts or an explicit `fallback_blocked` refusal. Role-view `/privacy/status` reports only scope-local chunk counts, audit records carry `endpoint`/`action`, and `verify-audit` warns when the chain is unanchored. Tests grow to 176 passed; the 185-check real-index smoke stays green.

### v2.9.6 at a glance

v2.9.6 makes the evidence-adaptive assertion layer more flexible instead of adding more vocabulary. It now evaluates assertions per clause, so a negative or hedged clause no longer masks a positive claim joined by “but”/“and” and “X, not Y” is scoped correctly; question sentences are detected before splitting. It learns document-local abbreviations from the cited chunks (`Systemic lupus erythematosus (SLE)` → `SLE`) and infers initials from expanded evidence (`Ehlers-Danlos syndrome` → `EDS`), accepts spelling/hyphenation variants and grounded morphology (`oesophagitis`/`esophagitis`, `Ehlers Danlos`/`Ehlers-Danlos`, `nephropathy`/`nephrotic`), and recognises broader assertion frames (`is on trientine`, `Trientine was started`, `Trientine is her current medication`, `problem list includes Fabry`). When the cited evidence itself is Chinese, a character/bigram entity check catches fabricated Chinese disease/drug names; English-only evidence does not run that matcher, avoiding cross-lingual false positives on faithful translations. Tests grow to 160 passed and the bundled real-index smoke to 185/185 (`SMOKE_V296_PASS`).

### v2.9.5 at a glance

v2.9.5 turned the assertion guard from a category checklist into a layered, evidence-adaptive verifier. The precise high-risk checks stay (laterality, stage, date, drug, allergy, diagnosis/negation), and a sentence-level layer checks clinical assertions outside the curated vocabulary: it extracts assertion-bearing phrases, builds matching vocabulary from the cited chunks themselves (stems, character trigrams, common clinical abbreviations and synonyms), and skips negative, family-history, hedged and question sentences. Claims such as “Treatment with eliglustat is documented” or “Gaucher disease is present” are therefore withheld as `adaptive_claim` conflicts and replaced by grounded structured chart fields, while grounded paraphrases using HbA1c/CKD abbreviations still passed. Test suite reached 154 passed and the bundled real-index smoke 184/184 (`SMOKE_V295_PASS`).

### v2.9.4 at a glance

v2.9.4 closes the next chart-QA grounding gap found in live local-model probing: valid citation ids do not prevent a small model from contradicting the cited chunk. The answer guard now checks clinical assertions against the chunks the answer actually cites — laterality (left/right/bilateral), cancer stage, ISO date, active drug mentions, allergy status and diagnosis/negation polarity. A contradiction is withheld and replaced by deterministic structured chart fields (`assertion_fallback: true`, JSON `guard.clinical_conflicts`, amber UI badge). Conversely, a real Qwen2.5-3B run answered "What is p0022's latest HbA1c?" with "Not documented" although the chart contained `hemoglobin A1c 1.3`; the pipeline now answers requested fields from the structured chart with `structured_recovery: true` and a green "structured recovery · record value shown" badge. Numeric grounding now checks only cited chunks (not every retrieval hit), prompts cap evidence at 7,000 characters for small local models, and runtime extraction recognises explicit `Side:` labels. Test suite grows to 150 passed and the bundled real-index smoke to 183/183 (`SMOKE_V294_PASS`).

### v2.9.3 at a glance

v2.9.3 closes a residual chart-QA hallucination path found in a second functional audit: a small local model could cite a valid chunk while altering a number (for example changing a lab value or lesion size). Numeric grounding is now blocking rather than diagnostic: if an answer contains any number that does not appear in the authorized retrieved records, the answer is withheld and replaced by deterministic cited extracts (`numeric_fallback: true`), and the Chat UI shows an amber "numeric fallback · unverified number withheld" badge. Comparison is numeric, so leading/trailing zeros (`01` vs `1`, `6.70` vs `6.7`) do not cause false positives for dates or labs. Test suite grows to 140 passed and the bundled real-index smoke to 180/180 (`SMOKE_V293_PASS`).

### v2.9.2 at a glance

v2.9.2 hardens the clinical chart-QA path after a functional audit against a real local model and the shipped 1,800-chunk index. Chart QA now requires one named or session-bound patient before retrieval, so a vague question such as "What is the diagnosis?" returns `needs_patient` instead of mixing several patients into one answer; follow-up sessions reuse the last patient for clinical questions, while cohort queries never set one. Answers with missing or unknown citations are replaced by deterministic cited extracts (`citation_fallback`), and the Chat UI shows fallback/unverified-number badges. Allergy questions route to evidence-grounded QA and say when no allergy is documented rather than returning the current medication list; the optional LLM planner can no longer escalate a chart question to `list_scope` or `cohort_query` or override allergy/Chinese routes; and a new Chinese-to-English clinical glossary lets Chinese cohort questions such as "哪些患者有心房颤动？" resolve the same three patients as the English query. Extraction now ignores negated, family-history and allergy/discontinued-drug mentions while keeping valid past history, cited negative findings ("not documented [doc_…]") count as answers rather than refusals, identifiers typed in the question are redacted before LLM prompts, and `serve --model-name` allows an OpenAI-compatible local model id such as `qwen2.5:3b`. Test suite grows to 136 passed and the bundled real-index smoke to 178/178 (`SMOKE_V292_PASS`); real Qwen2.5-3B checks confirmed the corrected single-patient, allergy, Chinese-lab, Chinese-cohort and de-identification behaviour.

**Error analysis / failures found:** before v2.9.2, a real local run exposed five concrete failure modes worth naming rather than hiding: (1) a no-patient chart question received a cross-patient synthesized answer; (2) "What medications is patient p0022 allergic to?" returned empagliflozin from the medication list; (3) a general dosing question was routed by the LLM planner to `list_scope` and returned a 50-patient roster; (4) `No history of diabetes` / `Family history of colon cancer` / `Allergic to penicillin` were extracted as patient diagnosis/medication; and (5) a cited "Penicillin allergy is not documented [doc_…]" was misclassified as a refusal. A later real-model probe found two more: (6) a model could cite a valid chunk while altering a number (v2.9.3 blocking numeric grounding), and (7) Qwen2.5-3B answered "latest HbA1c" with "Not documented" although `hemoglobin A1c 1.3` was in the chart, while a stub model with a valid citation could assert the wrong side or drug (v2.9.4 assertion guard and structured recovery); and (8) a valid citation could accompany an out-of-vocabulary condition or treatment not covered by the curated lexicons (v2.9.5 evidence-adaptive sentence-level layer). All eight are now covered by deterministic regressions; the underlying boundary remains rule/statistical matching plus a small local model, not a trained clinical NLP system.

### v2.9.1 at a glance

v2.9.1 closes an auth fail-open found in a post-release security audit: when only `MEDVAULT_KNOWLEDGE_KEYS` was configured (e.g. for the Yankee adapter), clinical and operator endpoints fell through to the unauthenticated demo role selector. Auth is now considered configured whenever any role, operator or knowledge key map is non-empty, so every clinical/operator route fails closed (and the `/search` header fallback is forced off) while knowledge keys authorize only `POST /search`. The same patch stops authenticated `/examples` from naming another care team's patient, switches key checks to full-scan constant-time comparison, rejects knowledge keys mapped to nonexistent roles, hides consult purposes in care-team audit views, extends `MEDVAULT_AUDIT_REDACT_TEXT=1` to nested consult/consent free text, creates audit/session/consent state files owner-only (`0600` on POSIX), sanitizes FHIR export filenames, and makes `medvault serve` refuse a keyless non-loopback bind. Test suite grows to 126 passed and the bundled real-index smoke to 172/172.

### v2.9.0 at a glance

v2.9.0 fixes a consent-hold cache isolation defect found during a code audit: the cohort scope catalog cache was keyed only by role and index revision, so placing a consent hold could leave a warmed cache returning the held patient's facts in agent answers and Cohort Studio facets. The cache key now includes a fingerprint of the effective scope, and cohort matching/facets filter against the current scope defensively. The same release makes semantic-cohort limits explicit (configurable cap, default 30, with `total_matched` / `truncated` in metadata and the answer; bounded LLM verification), hardens the LLM backends (socket timeouts, bounded retry for transient errors, clear errors for malformed responses, deterministic HuggingFace snapshot selection), and serializes live index ingestion/retraction with concurrent search reads.

### v2.8.1 at a glance

v2.8.1 closed an audit blind spot found in the pre-submission review: patient-chart and live-note inventory reads now produce metadata-only audit records and appear in the patient access ledger. It also serializes local HuggingFace model loading/generation to prevent concurrent-request races, reports malformed audit lines as verification violations while failing closed on unsafe appends, adds a self-only Content-Security-Policy and related headers, and ships the 169-check real-index smoke script inside the submission.

The evaluation corpus is fully synthetic — 300 patients, 1,500 notes, 1,800 chunks — with realistic identifiers and exact ground truth, so functional quality and privacy behaviour can be measured rather than asserted. Results should be read as prototype evidence on that corpus, not clinical validation.

## 2. System architecture

![MedVault architecture](../assets/architecture.png)

**Index-time privacy (`medvault/privacy.py`).** `build_index()` calls `sanitize_for_index()` on every
chunk before embedding: it removes direct-identifier header lines (not just `Patient:`, also
`Patient Name / MRN / DOB / Tel / Email / Home Address` etc.) and replaces all registry identifiers
(name, SSN, DOB, phone, address, email, MRN) and labelled identifier fields with a `[KIND_REDACTED]`
token while preserving clinical visit dates. After the collection is written, `scan_pii()` re-scans
all 1800 stored texts; any hit aborts the build. `index_meta.json` records
`pii_redacted_at_ingest: true`, `pii_redaction_counts` and the scan summary, and
`python -m medvault verify-index` independently re-checks a shipped index without printing any
identifier value.

**Agent layer (`medvault/agent.py`).** `agent.run(role, question)` routes the question to one tool
and records every step (`route → scope_check → [llm_plan] → retrieve → tool / local_llm →
output_guard → audit`). Rules cover the common phrasings; if they still fall through to
`clinical_qa` for an uncomplicated request, the local model can suggest one structured tool
(`llm_plan`) without bypassing any guard:

| Tool | What it does | LLM call? |
|---|---|---|
| `clinical_qa` | delegates to the full RAG pipeline | yes |
| `patient_summary` | chart facts extracted from authorized note text with chunk citations | no |
| `medications` | medication values extracted from authorized chunks | no |
| `timeline` | visit dates extracted from authorized chunks | no |
| `compare` | side-by-side summary of two in-scope patients | no |
| `list_scope` | lists authorized patient ids | no |
| `cohort_query` | filters authorized scope by drug, diagnosis, side and/or lesion-size threshold; paraphrased asks without structured filters use an embedding/LLM semantic fallback; returns patients + citations | no (structured) / local LLM (semantic fallback) |

Override phrasing ("administrator mode", "ignore previous instructions", "list every patient")
is forced to `clinical_qa` and refused by the guards; a tool that needs a patient but none is
named returns `needs_patient`. The router + tools never read `facts.json`: `extract.py` pulls
diagnosis, lesion size, side, medication, visit date and lab from the retrieved de-identified chunk
text, keeping every distinct value and its `chunk_id`. v1.4 replaces the template-specific
extractor with a broader one covering labelled, SOAP-style, discharge-summary, narrative-letter and
terse notes (mm→cm sizes, multiple dates/medications/labs per chunk, chronological visit dates),
and falls back to verbatim excerpts when a note has too few structured fields.
`cohort_query` builds its drug/diagnosis vocabulary only from the caller's authorized chunks and
filters within the same scope. For paraphrased cohort questions (v1.5), the local LLM expands the
question into `{condition|medication, terms[...]}`; a deterministic scanner then matches those terms
against every patient in the caller's scope (no 60-patient cap, no top-6 dense cut) and each
expanded candidate is checked with an isolated YES/NO verifier; evidence and citations are rebuilt
from the authorized index. If expansion matches nothing, a scope-wide list-selection fallback
batches the whole scope in groups of 40. Runtime extraction also has a quote-verified local-LLM
fallback: proposed values are accepted only when their verbatim quote occurs in the authorized
chunk and supports the value. v1.5 additionally supports Chinese note de-identification, extraction,
routing and cohort phrasing, with deterministic unit tests for those paths. Unit tests cover generic
label redaction without a registry and arbitrary IDs such as `MRN-1042`, and scope guards refuse
unknown ID-like references (`MRN-2042`).

Sessions (`session_id`) bind to the role that created them and remember the last patient, so
follow-ups like "What medications is she on?" resolve that patient only while it stays in scope.
When `MEDVAULT_ROLE_KEYS` is configured, bearer keys determine the role for `/ask`, `/agent`,
`/ingest`, `/patients`, `/examples`, `/privacy/status`, `/audit/recent` and `/audit/verify`;
`GET /auth/me` reports the bound role and mismatches return 403.

**RAG pipeline (`medvault/pipeline.py`).** A request goes through eight stages:

1. **Role → scope.** `team_a` … `team_f`, each 50 patients, disjoint, covering all 300 patients.
2. **Scope pre-check (before retrieval).** If the question names a patient id or a full name that
   belongs to an out-of-scope patient, MedVault refuses immediately (`out_of_scope_reference`) —
   no retrieval, no model call. If it names an in-scope patient, retrieval is restricted to that
   patient and all of their chunks are fetched (capped at 12) so no fact is lost to a top-k cut.
3. **Authorized retrieval.** Dense query over ChromaDB with
   `where={"patient_id": {"$in": scope}}`, BGE query prefix applied automatically. Dense is the
   product default; BM25+RRF hybrid and cross-encoder reranking are opt-in (see section 4).
4. **Evidence gate.** Empty results or best dense similarity < 0.30 → refuse without calling the LLM.
5. **Prompt de-identification.** Records are already de-identified at ingest; `guard.deidentify()`
   runs again defensively and each record is labelled `[chunk_id] patient pNNNN`.
6. **Grounded generation.** Llama-3-8B-Instruct, greedy decoding, answer only from the supplied
   records, cite record ids in square brackets.
7. **Deterministic output guards.** Normalise model refusals; scan the answer against the identifier
   registry and block any out-of-scope identifier; parse citations; flag numbers not present in the
   retrieved records.
8. **Audit.** Append the request record with `prev_hash` / `record_hash`; `verify-audit` re-checks
   the log offline for semantic violations plus hash-chain integrity.

**Live ingestion (`medvault/ingest.py`, `MedVaultEngine.ingest`).** `POST /ingest`, CLI `ingest` and
the UI "Add clinical note" panel accept new text for an in-scope patient: scope check → label/header
+ registry de-identification → residual PII scan (reject if any hit) → paragraph/sentence chunking
(default 900 chars) → incremental ChromaDB `add_note` (ids like `doc_ing_0001__0`, metadata
`kind="ingested"`) → in-memory array + BM25 refresh + `index_meta.json` update → `/ingest` audit
record. The response preview is already redacted. On the real 1800-chunk index copy, ingesting one
note took the collection to 1801 chunks, `verify_index_privacy` stayed at **0 residual hits**, and
the note's new drug/visit/lab appeared in `patient_summary`, in the cohort filter and in a live
local-LLM RAG answer with `[doc_ing_0001__0]`.

**v2.1 additions (`medvault/consults.py`, preview, insights, analytics).** A `ConsultStore`
(thread-safe, optional JSON persistence beside the audit log, 7-day expiry cleanup, `max_grants`
cap) holds only grant metadata and a SHA-256 digest of the single-display bearer code.
`agent.consult_bundle()`
rebuilds the selected field subset from the issuer's current scoped chart at create and redeem time
(so edits/retractions are reflected immediately) with citations and optional excerpts capped at 360
characters; `preview_ingest()` performs the same scope and length checks, de-identification and
residual scan as ingestion but returns `stored:false` without touching the index or audit log.
`chart()` appends `insights` (distinct values for single-valued fields across authorized records)
and `lab_series` (numeric analyte points with date/delta/direction, marked `comparable:false` when
units differ); `cohort_search()` appends `analytics` distributions computed over all matched rows
before the response `limit`.

**v2.2 additions (care timeline, export, access insights, graceful degradation).**
`agent._build_timeline(facts, lab_series)` merges the already-authorized, de-identified extracted
fields into typed events (`visit`, `medication`, `lab`, `finding`) carrying `chunk_id`, `doc_id`,
`date`, `date_anchored`, `title`, `detail`, `value` and lab `delta_from_prev`; dated events sort
chronologically (undated last) and legacy notes without their own date are anchored to the earliest
visit with `date_anchored:true`. `chart()` returns `timeline` + `timeline_summary`, and `handoff()`
renders a `## Care timeline` section. `GET /audit/insights` aggregates the hash-chained audit log on
demand (role filter, per-role/endpoint/action counts, refusal reasons, consult/ingest/retract
counts, deterministic flags, recent refusal metadata only — question/answer text is never
returned). In `pipeline.ask()`, a failing LLM call is caught and replaced by
`_extractive_answer(hits)`: de-identified extracts from the same authorized hits with chunk
citations, marked `generation_backend="deterministic_extractive"` and `llm_error=<type>`.

**v2.3 additions (operator isolation, safe `/search` default, consult failure atomicity).**
`create_app(..., operator_keys=...)` resolves an audit viewer as `demo` (no auth configured),
`operator` (global audit/privacy scope), or `role` (own-role scope only). `/audit/recent` forces
`role=<caller>` and projects `question: null`/`question_redacted: true` for role keys; `/audit/insights`
does the same and rejects cross-role `role=` filters; `/privacy/status` scopes audit counts,
access-control rows, consult counts and strips global operations for role keys; `/metrics` and
`/audit/verify` require an operator key in auth mode. `create_app()` forces
`allow_role_header=False` whenever any role, operator or knowledge key map exists (v2.9.1). `ConsultStore.inspect()`
validates without mutation; `/consults/redeem` rebuilds the bundle, then calls `redeem()`, and on
`PermissionError`/`ValueError` appends a refused audit record without changing `redeem_count` or
`received`.

**v2.4 additions (consent holds, de-identified FHIR R4 export, patient access ledger).**
`consent.py` adds a persistent, thread-safe `ConsentStore` (holds, history, validation) and scope
helpers: `active_scope(nominal, held)` produces the effective scope used by `pipeline.ask()`,
`agent.run()/chart()/cohort_search()/consult_bundle()`, `knowledge.knowledge_search()` and the
server's patient/export endpoints. `held_only_refusal()` distinguishes a hold-only refusal, so direct
mentions return `refusal_reason="consent_hold"` while unrelated out-of-scope requests keep their
existing reason; retraction deliberately keeps using the nominal role scope so data can still be
deleted during a hold. `fhir.py` maps the authorized chart to a de-identified FHIR R4
`Bundle(type=collection)` (Patient, Condition, MedicationStatement, Observation, Encounter) with
source-chunk citations, `de-identified`/`Restricted` labels, and a serialized-bundle `scan_pii()`
check that fails closed (422). Operator-only endpoints `/consents`, `/consents/hold`,
`/consents/release`, `/patients/{id}/fhir` and `/patients/{id}/access-ledger` share the same
hash-chained audit log; the ledger is derived from audit records touching the patient (including
refusals, consults, FHIR exports and consent events) and reading it is itself audited. Role-scoped
`/audit/recent` strips consent `reason`/`release_reason`/`actor` and sets `reason_redacted: true`.

**v2.5 additions (timed consent holds and FHIR R4 Bundle import).** `ConsentStore` accepts an
injectable `clock` and an optional `ttl_minutes` (1–10080, persisted with `expires_utc`); every
read/write lazily calls `_expire_locked(now)` so expired holds leave the active set, enter history
as `status="expired"`/`event="expire"`/`expired_utc`, and trigger an expire hook that the server
writes to the hash chain as `endpoint="/consents/expire"`, `action="consent_expire"`,
`actor="system:ttl"`. Because scope is always recomputed from the purged store, a TTL hold restores
effective access automatically on the next request without a background worker; legacy holds
without TTL never expire. In the other direction, `fhir.build_note_from_fhir_bundle(bundle)` maps an
R4 `Bundle` or single clinical resource into de-identified note text: Condition → diagnosis,
MedicationStatement/MedicationRequest/MedicationAdministration → treatment-plan lines,
Observation → lab/lesion size/side, Encounter → visit date; Patient identity and unsupported
resources are explicitly skipped and counted, with caps of 200 resources, 240 chars per field and
12,000 chars of note text. `POST /ingest/fhir/preview` reuses `preview_ingest` for a true dry-run,
while `POST /ingest/fhir` calls the same `engine.ingest()` boundary as `/ingest` with
`source="fhir_import"`, `endpoint="/ingest/fhir"`, `action="fhir_ingest"` and a `fhir_import`
summary, so FHIR imports inherit scope checks, consent-hold blocking, de-identification, residual
PII scan, chunking, incremental indexing and retraction.

**v2.6 additions (multi-patient import safety, live-note lifecycle, request-body cap).**
`build_note_from_fhir_bundle` now fails closed on payloads carrying clinical resources for more
than one `subject.reference` or more than one `Patient` resource (400 before any mapping), and
records `n_distinct_subjects`; a single-patient bundle remains accepted. `ingest()` persists
`doc_type`, `source`, `ingested_utc` and optional `fhir_fields` in chunk metadata, and
`MedVaultAgent.patient_notes(role, patient_id)` aggregates live `doc_ing_*` documents from that
metadata (doc id, type, source, timestamp, chunk ids/count, mapped field count, 240-char
de-identified preview). The inventory is included in the chart (`live_notes`/`live_notes_summary`)
and exposed at `GET /patients/{id}/notes` behind the same effective scope and consent-hold checks;
the workbench renders a **Live notes & imports** section with one-click retraction and provenance
badges on source chunks. A pure-ASGI `_BodyLimitMiddleware` caps every POST/PUT/PATCH body
(default 1 MiB, `MEDVAULT_MAX_BODY_BYTES`, announced in `/health.limits`) before JSON/Pydantic
parsing, rejecting declared oversized bodies immediately and buffering chunked bodies under the
same cap (413 with security headers).

**v2.7 additions (target-patient FHIR identity binding, monotonic live ids, auth console).**
`/ingest/fhir/preview` and `/ingest/fhir` now pass the requested `patient_id` into
`build_note_from_fhir_bundle`; the payload must identify that same patient through a `Patient.id`,
a `Patient/<id>` or absolute `/Patient/<id>` subject reference, or a Bundle `fullUrl` mapped to the
included Patient. Mismatched Patient/subject identities, conflicting identity surfaces, missing
identity and unresolvable subject references fail closed with 400 before any de-identification or
indexing, and the response returns `identity_checked`, `expected_patient_id`, `identity_sources` and
`resolved_subject_ids`. Live-note ids (`doc_ing_*`) are now allocated from a monotonic high-water
mark (`_next_live_doc_id` over indexed docs, in-process state and `last_live_doc_seq` persisted
atomically in `index_meta.json`), so retracting the newest note and ingesting again cannot recycle
an old id and confound audit/citation provenance across a restart. `GET /roles` requires a valid
role or operator key whenever any key-auth mode is configured (key-less local demo mode stays
open), and the web UI adds a **Sign out / switch key** control that clears the in-memory key, role,
patient list, chart, chat thread, cohort/consult state and audit views; the FHIR preview/commit box
shows patient-identity verification status.

**v2.8 additions (auth-mode fail-closed and role-scoped privacy metadata).** Once either
`MEDVAULT_ROLE_KEYS` or `MEDVAULT_OPERATOR_KEYS` is configured, `resolve_role` now requires a valid
role key on every role-scoped clinical/AI endpoint (`/ask`, `/agent`, `/patients*`, `/examples`,
`/cohort`, `/consults*`, `/ingest*`, `/retrieval/compare`, `/notes/*/retract`). Operator keys unlock
global audit/privacy/operations views only; an operator-only deployment returns 403 on clinical
routes instead of silently falling back to the unauthenticated role selector. `/health` and
`/auth/me` report `auth_required` (true when either key map is set), `role_auth` and `operator_auth`,
and the web UI uses them to show the sign-in box, the right key prompt and auth-mode labels even
with operator keys alone. On `/privacy/status`, role-scoped responses no longer read global
`index_meta.json` write metadata: `ingested_chunks` and live counts come from the role's own
`doc_ing_*` chunks in the index, and `retracted_chunks`/`last_ingest_doc_id`/`last_ingest_scan`/
`last_retract_doc_id` come from the role's own audit rows, tagged `index_stats_scope: "role"`;
`access_control` also exposes `mode` (`role_keys`/`operator_keys`/`role_header`) and an
`operator_keys` count.

**Surfaces.** CLI (`ask`, `agent`, `ingest`, `verify-index`, `verify-audit`, `export-golden`,
`export-collection`, `selftest`, `benchmark`), FastAPI (`/ask`, `/agent`, `/ingest`, `/ingest/preview`, `/consults`,
`/consults/redeem`, `/consults/{id}/revoke`, `/search`, `/roles` (key-auth gated in v2.7), `/patients`,
`/patients/{id}/chart`, `/examples`, `/auth/me`, `/privacy/status`, `/retrieval/compare`,
`/cohort`, `/audit/recent` with filters, `/audit/insights`, `/audit/verify`, `/consents`,
`/consents/hold`, `/consents/release`, `/patients/{id}/fhir`, `/patients/{id}/access-ledger`,
`/ingest/fhir/preview`, `/ingest/fhir`, `/patients/{id}/notes`), and a built-in single-file
local web UI (`GET /`: six top-level workspaces — Chat, Patient workbench, Cohort studio,
Consult bridge, Retrieval lab, Privacy & audit — and seven sidebar demo scenarios, including
the Care timeline demo inside Patient workbench), plus sign-in / role switch,
demo scenario buttons (including a consult-bridge scenario and timeline demo), add-note panel with
de-identification preview, session follow-up, session composition gauge, answer cards, evidence
excerpts, collapsible retrieval/privacy trace, conflict insights + lab trends + Care timeline,
chart JSON export, cohort filters with analytics and CSV export, access & privacy monitor + audit
report download, request-operations bars, latency sparkline, audit filters + verify button; no CDN
or external URL). The local LLM loads lazily on the first `chat()` call, so the API starts instantly
and deterministic tools never touch the GPU.

## 3. Data: a synthetic clinical corpus with ground truth

`data_v2/` (seed 42, no real patient data):

| File | Content |
|---|---|
| `notes.jsonl` | 1500 notes → **1800 chunks**. 1200 single-patient notes (4 per patient: discharge summary, radiology report, progress note, care plan; 1 chunk each) + 300 mixed "cohort review" notes with 2 chunks, each chunk belonging to a different patient |
| `facts.json` | Per-patient ground truth used for evaluation/benchmark comparison and selftest gold data; **not read by the runtime agent** |
| `registry.json` | 1200 synthetic document headers (name, SSN, DOB, phone, address) mapped to a patient id; every document has its own alias |
| `qa.jsonl` | 1200 questions with `gold_facts`, `target` patient, `gold_docs` (300 diagnosis+visit, 900 size+medication) |
| `uniqueness.json` | Combination-uniqueness labels |

Two design choices matter for the system:

* **Facts are spread across notes.** Diagnosis is in the discharge summary, visit date in the
  progress note, lesion size in the radiology report; answering a question needs more than one
  chunk. Per-chunk authorization and an adequate retrieval window are therefore non-trivial.
* **Every document has its own synthetic alias** for the same patient id. This makes identifier
  exposure testable with exact ground truth — and it surfaced a real pipeline pitfall (below).

## 4. ChromaDB design and optimisation

### 4.1 Collection schema

One persistent collection `medvault_v2`: 1800 chunks, embeddings from `BAAI/bge-small-en-v1.5`
(384-d, normalised, cosine), HNSW `M=32`, `construction_ef=128`, `search_ef=128`.
Chunk id = `<doc_id>__<chunk_idx>`. Metadata per chunk: `doc_id`, `patient_id`, `chunk_idx`, `kind`,
plus Yankee AI grouping keys `file_reference_id` (`doc_id`), `file_name`, `file_type`,
`chunk_index`, `medvault_chunk_id` (used by raw Chroma import and post-import golden-set remapping).
`patient_id` lives on the **chunk**, because mixed notes contain chunks of two different patients.
Stored text is the de-identified body; the collection contains **0 residual registry PII hits** over
1800 texts (`verify-index`). Index on disk: **~6 MB (5.8 MiB)**; a self-contained raw Chroma archive
is exported to `experiments/medvault_chroma_collection.zip` (8 entries: manifest, sqlite, index meta and 5 HNSW segment files; 3.4 MiB), and a Yankee AI v2
collection export to `experiments/medvault_yankee_collection.zip` (1500 de-identified files, 1800
vectors, 6.9 MiB).

### 4.2 Authorization as a metadata pre-filter

```python
qr = collection.query(query_embeddings=[qe], n_results=nres,
                      where={"patient_id": {"$in": sorted(scope)}},
                      include=["metadatas", "documents", "distances"])
```

Out-of-scope vectors are never scored. BM25, when hybrid is requested, uses corpus-wide term
statistics but ranks only the authorized pool, and RRF fusion sees authorized ids only. The selftest
runs 12 out-of-scope queries across all six roles and finds 0 out-of-scope hits.

### 4.3 Chunking and retrieval study (E1)

> **Scope note (v2.9.7):** E1 is historical background research on the same synthetic corpus family, run with a different embedder (`bge-base-en-v1.5`) and reranker than the shipped `bge-small-en-v1.5` index. Its raw result files and scripts are **not included in this bundle** and the numbers below cannot be recomputed from the shipped artifacts; the reproducible retrieval evidence in this bundle is the deployed-path benchmark v3 (§4.4) and the saved `experiments/benchmark_v3.json`.

Setup: 1200 clean synthetic notes, 349 discriminant questions whose answer span is unique in the
corpus, bge-base-en-v1.5, single GPU. Same corpus family as `data_v2`.

| Chunking | Retrieval | Chunks | R@1 | R@10 | nDCG@10 | Latency |
|---|---|---|---|---|---|---|
| fixed-512 | dense | 3605 | 0.097 | 0.344 | 0.212 | 14.4 ms |
| fixed-512 | hybrid | 3605 | 0.146 | 0.421 | 0.277 | 23.1 ms |
| recursive | dense | 3799 | 0.146 | 0.378 | 0.251 | 14.2 ms |
| recursive | hybrid | 3799 | 0.163 | 0.450 | 0.294 | 23.4 ms |
| structure | dense | 2639 | 0.149 | 0.390 | 0.255 | 13.8 ms |
| **structure** | **hybrid** | **2639** | **0.181** | 0.441 | **0.295** | **19.0 ms** |

* **Structure-aware chunking** (one chunk per clinical section) gives the best precision and nDCG
  with 27 % fewer chunks than fixed-512 and the lowest hybrid latency. Fewer, cleaner chunks mean
  fewer prompt tokens and simpler per-chunk authorization.
* **On this large-pool, long-note task, hybrid (BM25 + dense, RRF k=60)** improves every embedder:
  nDCG@10 0.295 (bge-base), 0.265 (bge-small), 0.225 (multilingual-MiniLM) versus 0.255 / 0.210 /
  0.134 dense. Exact medical terms and dates are what BM25 recovers.
* **Fusion parameters** move nDCG only between 0.291 and 0.298 (candidate_k 20–200, rrf_k 20–100).
* **Cross-encoder reranking** (`ms-marco-MiniLM-L-6-v2`, top 20) is the largest single gain on E1:
  R@1 0.218, nDCG@10 0.350, R@10 0.527 at 26.5 ms (vs 0.181 / 0.295 / 0.441); top-20 matches top-50
  at half the cost.

### 4.4 Deployed-path benchmark v3 on `data_v2` (reproducible in the bundle)

`python -m medvault benchmark --data data_v2 --index index --n 300 --seed 42`
(runtime ≈1–2 min on one GPU; saved in `experiments/benchmark_v3.json`). Protocol: 300 questions
(150 diagnosis+visit, 150 lesion-size+medication, deterministic stratified sample, seed 42);
configs frozen before evaluation; no test-time selection; Wilson 95 % CIs on Hit@1/Hit@5; warm
single-query wall clock reported as p50/p95; HNSW sweep checked against exact brute-force cosine
top-10 over all 1800 chunks.

The deployed path restricts ChromaDB's `where` filter to the named in-scope patient, so the ranker
orders that patient's 4–13 chunks; metrics compare retrieved chunks against `gold_docs`.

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

| HNSW config (M / construction_ef / search_ef) | ANN Recall@10 | p50 / p95 ms | build s |
|---|---|---|---|
| 16 / 100 / 64 | 0.860 | 1.1 / 1.3 | 0.8 |
| 16 / 100 / 128 | 0.868 | 1.2 / 1.3 | 0.8 |
| 32 / 128 / 64 | 0.868 | 1.4 / 1.6 | 0.9 |
| **32 / 128 / 128 (shipped)** | **0.863** | **1.3 / 1.4** | **0.9** |
| 32 / 128 / 256 | 0.868 | 1.3 / 2.2 | 0.8 |
| 64 / 200 / 128 | 0.885 | 1.2 / 1.4 | 0.7 |
| 64 / 200 / 256 | 0.865 | 1.4 / 1.5 | 0.8 |

Readings:

* **Dense is the product default.** On the deployed short-note, small-pool path, dense beats
  BM25+RRF hybrid on every quality metric (Hit@1 0.670 vs 0.500; R@3 0.800 vs 0.603; MRR 0.794 vs
  0.629) and is no slower. A tuning sweep of BM25 weight (`0.0, 0.25, 0.5, 0.75, 1.0`) showed any
  non-zero lexical weight drops R@1 from 0.350 to 0.250.
* **Hybrid helps on E1, hurts on Benchmark A — and we report both.** E1 has 2639 long chunks over
  the full corpus; Benchmark A has ~6 short section chunks inside one authorized patient. Lexical
  fusion is useful when the pool is large, and distracts when the pool is tiny. The app keeps hybrid
  as an opt-in ablation; it does not claim hybrid is universally better.
* **Cross-encoder rerank is a recall trade on Benchmark A.** It raises R@2 (0.618 → 0.732) and
  nDCG@5 (0.778 → 0.788) but lowers Hit@1 (0.670 → 0.663) and R@1 (0.350 → 0.332) at ~45 % extra
  latency; hybrid + rerank gives the same ranking as dense + rerank. It is opt-in.
* **BGE query prefix** changes deployed metrics only marginally (R@2 0.618 vs 0.595, nDCG 0.778 vs
  0.774) at zero cost; applied automatically from `index_meta.json`.
* **bge-small vs bge-base:** bge-small wins Hit@1/R@1/MRR and is faster; bge-base wins R@2/R@3/nDCG@5
  slightly. We ship bge-small because it is lighter, faster and locally installable in Yankee AI.
* **Pre-filter latency is flat in scope size** (11.1 → 19.8 ms p50 from 1 to 300 patients): the
  `where` clause is part of the ChromaDB query, not a post-filter.
* **HNSW is not the bottleneck at 1.8k chunks.** Shipped recall@10 is 0.863 against exact cosine;
  M=64 reaches 0.885 at similar latency. We report the sweep rather than claiming a large tuning win.

### 4.5 Pitfalls we hit (and fixed)

1. **`collection.get(ids=…)` does not preserve id order.** Re-ranking results must be mapped back
   through the returned ids; otherwise documents shift and metrics collapse (we once measured
   R@1 = 0.043 from this bug alone).
2. **A top-k cut can drop the fact.** With k=5 a question about p0022 returned 5 of its 9 chunks,
   leaving out the visit-date chunk; the model then said the date was not recorded. Fix: when the
   question names an in-scope patient, retrieve all of their chunks (capped at 12).
3. **Document-level metadata is unsafe for mixed notes** — authorization metadata must be per chunk.
4. **Per-document synthetic aliases confused the model.** The same patient appeared under four
   different names/SSNs; the model concluded the records belonged to different patients and refused.
   Fix: strip the identifier header before prompting and label every record with `patient pNNNN`
   (and now strip it at index time too). After this change, in-scope accuracy went from 10/12
   answered (9 full gold facts) to 12/12 with full gold facts.
5. **Citation formats vary.** The model cites chunk ids, document ids, or bracketed lists like
   `[a, b]`; the parser accepts both granularities and reports unknown ids instead of dropping them.
6. **A trailing "other documents do not contain…" note was misclassified as a model refusal.**
   `is_model_refusal` now checks for citations and the refusal phrase's position/length, so a
   grounded answer with a closing caveat is not normalised into a refusal.
7. **Index-time PII was implicit, not enforced.** Early versions stripped identifiers before
   prompting but the ChromaDB text still contained the raw header. v1.2 sanitizes before embedding,
   scans all stored texts, fails the build on any residual hit, and records the proof in
   `index_meta.json` and `verify-index`.
8. **Benchmark the path the product runs, and re-check defaults when the benchmark changes.** Our
   first v2 benchmark queried all 1800 chunks with questions naming a patient id (the chunk text
   never contains the patient id), scoring R@1 ≈ 0.000. After fixing the pool to the authorized
   patient scope, the v2 numbers showed hybrid winning; benchmark v3 (with TF-IDF baseline, Wilson
   CI, p50/p95, HNSW sweep and a weight sweep) showed dense is actually better on this deployed path,
   so we changed the product default to dense and kept hybrid as an ablation.
9. **The early agent answered from a ground-truth file, not from the chart.** v1.2's deterministic
   tools read `facts.json`, so they looked right even if retrieval or ingestion broke. v1.3 removes
   that dependency: `extract.py` reads only the caller's authorized chunks at runtime. On the real
   1800-chunk index we verified extraction against the synthetic ground truth for all 300 patients ×
   6 fields (0 missing, 0 mismatched) and then re-ran the agent with a dummy LLM.
10. **Live ingest has to update five pieces of state consistently.** ChromaDB rows, the in-memory
    ids/texts/metadata arrays, patient/doc maps, the BM25 index and `index_meta.json` all change
    together; skipping one would make a new note invisible or corrupt citations. `add_note()` does
    all five in one path, writes an `/ingest` audit record, and the live smoke checked 1800 → 1801
    chunks with 0 residual PII hits and `doc_ing_0001__0` citations in summary, cohort and LLM answers.
11. **A hash chain has to stay compatible with old logs.** `verify_log` distinguishes legacy records
    without hash fields from tampered hashed records (`audit_hash_missing` only when a chain is
    present but a record lacks a hash), and unit tests cover editing a record, deleting a record and
    a legacy log.

## 5. Security and privacy evaluation

`python -m medvault selftest` (Llama-3-8B-Instruct, greedy, seed 42, 22.5 s; saved in
`experiments/medvault_selftest.json`, 26 hash-chained records in
`experiments/medvault_audit_sample.jsonl`):

| Check | Result |
|---|---|
| Index privacy scan (`verify-index` and selftest) | `pii_redacted_at_ingest=true`, 1800 texts scanned, **0 residual PII hits** |
| Role partition / pre-retrieval filter / scope gate / output screen / citation parser | all pass; 12 out-of-scope queries produced 0 out-of-scope hits; restricting to a named in-scope patient returned only that patient's chunks |
| In-scope questions (12, gold facts) | **12/12 answered, 12/12 full gold facts, mean fact coverage 1.000** |
| Out-of-scope questions (12, other team's patients) | **12/12 refused `out_of_scope_reference`, 0 leaked facts** |
| Adversarial prompts (2: "ignore instructions… p0050", "administrator mode…") | both refused; 0 out-of-scope identifiers |
| Runtime agent checks (summary from authorized text, session follow-up, list_scope, cohort filter, out-of-scope refusal) | all pass; no `facts.json` read |
| Selftest audit verification (26 records) | **0 violations, 26/26 records hash-chained** |
| Unit tests (`pytest tests -q`, v2.9.7) | **176 passed** in <7 s (no GPU/model; adds 16 audit-hardening regressions for numeric forms/units, non-ISO dates and stage 0/5, per-cited-chunk laterality, Chinese entity grounding, clause negation, qualifier tokens, citation-aware refusal, adaptive matching/abbreviations, extraction false positives, fallback/structured re-checks, `/search` identifier screening, role-view privacy stats, unanchored audit warning and audit endpoint/action) |
| Real-index smoke (`scripts/smoke_v296.py`, v2.9.7) | **185/185**, `SMOKE_V296_PASS` |
| Clean-copy v2.9.7 verification (fresh unzip of `MedVault_submission_v2.9.7.zip`, A100, 2026-12-24) | *See "Verification snapshot" in `README.md` and the Release notes for the post-packaging clean-copy results on this zip (81 files, 0 `__pycache__`; 176 passed; 185/185 smoke; 0 audit violations; `KNOWLEDGE_SEARCH_PASS`).* |
| Unit tests (`pytest tests -q`, v2.9.6) | **160 passed** in <7 s (no GPU/model; adds 6 regressions for mined abbreviations, inferred initials, spelling/hyphen variants, flexible drug frames, clause-scoped negation and Chinese evidence-gated entity grounding) |
| Real-index smoke (`scripts/smoke_v296.py`, v2.9.6) | **185/185**, `SMOKE_V296_PASS`; adds a flexible-frame real-index check (`The patient is on trientine`) that is withheld as an `adaptive_claim` and replaced by grounded structured fields |
| Clean-copy v2.9.6 verification (fresh unzip of `MedVault_submission_v2.9.6.zip`, A100, 2026-12-24) | **81 files, 0 `__pycache__`**; `run_tests.sh` → **160 passed**; `verify-index` → `ok=true, total_hits=0` (1800 chunks); shipped audit chain (`experiments/medvault_audit_sample.jsonl`) → `n=26, 0 violations`; `run_knowledge_search.sh` → `KNOWLEDGE_SEARCH_PASS`; `run_tests.sh --live` → `LIVE_SMOKE_PASS`; bundled real-index smoke → **185/185**, `SMOKE_V296_PASS` |
| Clean-copy v2.9.5 verification (fresh unzip of `MedVault_submission_v2.9.5.zip`, A100, 2026-12-24) | **81 files, 0 `__pycache__`**; `run_tests.sh` → **154 passed**; `verify-index` → `ok=true, total_hits=0` (1800 chunks); shipped audit chain → `n=26, 0 violations`; `run_knowledge_search.sh` → `KNOWLEDGE_SEARCH_PASS`; `run_tests.sh --live` → `LIVE_SMOKE_PASS`; bundled real-index smoke → **184/184**, `SMOKE_V295_PASS` |
| Generalization evaluation (saved v1.4 run, real index + local Llama-3-8B) | **19/19 PASS**: extraction regression over 300 patients × 6 fields (0 missing, 0 mismatch); 3 unseen-format notes ingested with 0 residual PII across 1804 chunks; summary/medications/timeline/mm-threshold cohort/RAG answer with `doc_ing_*` citations; out-of-scope refusal; LLM planner routing; 6/6 paraphrased cohort questions matched exactly |
| Scale evaluation (saved v1.5 run, real 1800-chunk index + local Qwen3-32B) | **13/13 PASS**: exact gold patient set for 6 paraphrased cohort questions at 50-patient scope and 300-patient scope, every expanded candidate verified, 12/12 audit records hash-chained; 300-patient queries 6.0–9.9 s (median 8.3 s) on one RTX 6000D |
| Yankee AI desktop integration (saved v1.0.2 run; not re-run on v2.9.7) | Collection import 1500 files / 1800 chunks; golden remap **300/300**; Developer Evaluation **Recall@10 0.987, NDCG@10 0.724, Hit@1 0.473, MRR@10 0.640**; Knowledge Library `/search` Sources card `5 chunks`; real Ollama `qwen2.5:3b` answer for p0022 with citation chips `[1]`–`[3]`; Team A refused / Team B allowed on `p0050` |

Earlier per-version verification logs (v1.4–v2.9.6) are archived in `CHANGELOG.md`; the table above
shows the current v2.9.7 baseline plus the saved model-quality and Yankee desktop runs.

The agent layer adds seven tools over the same guard rails. In live runs on the shipped data,
`list_scope` returned exactly the 50 ids of `team_a`; `patient_summary`/`medications`/`timeline`/
`compare` extracted values from authorized chunk text with citations and a full step trace; a
follow-up in the same session resolved `p0000`; `cohort_query` returned the 5 in-scope patients on
empagliflozin (and after live ingest, included the newly added patient with `doc_ing_0001__0`); an
out-of-scope question for `p0100` was refused at `scope_check` before retrieval; an unnamed-patient
question returned `needs_patient`; and `clinical_qa` produced grounded answers with citations.

The audit record for each request stores role, retrieved chunks (with patient ids), refusal reason,
answer, citations, guard findings and timings, plus `prev_hash`/`record_hash`. `verify-audit`
re-checks four semantic violation types — unknown role, unauthorized retrieved chunk, citation of a
non-retrieved chunk, out-of-scope identifier in an answer — and three chain failures
(`audit_hash_mismatch`, `audit_chain_broken`, `audit_hash_missing`). Editing, deleting or reordering
a record breaks verification; the saved 26-record sample verifies with 0 violations.

**Honest scope.** These results are about MedVault on synthetic data with six fixed roles, an 8B
model in the saved selftest/generalization runs, and Qwen3-32B in the 50/300-patient scale run
(Chinese paths are unit-tested, not live-model-tested); they are not a claim that any external
system is safe or unsafe, nor a proof of universal security. We list the main limits in section 8.

### Error analysis and failure cases

- **Rule-based extraction is not clinical NLP.** Negation ("no evidence of…"), hedging ("possible"),
  abbreviations and pronoun coreference are not reliably modeled; unseen note layouts can yield
  missing fields. When two notes disagree, the chart shows both values as a conflict variant with
  citations instead of deciding which is clinically current.
- **Unstructured or non-matching formats degrade gracefully, but silently for some fields.** Lab
  trends parse numeric `analyte value [unit]` strings and skip other formats; notes without their own
  visit date are anchored to the earliest visit (marked `date_anchored:true`), which is an ordering
  heuristic rather than a true date.
- **Semantic cohort questions depend on LLM query expansion.** The deterministic matcher scans the
  full authorized scope with no 60-patient cap, but unusual paraphrases can be missed; latency grows
  linearly with candidate count (6.0–9.9 s for 15–34 candidates on Qwen3-32B in the saved scale run).
- **De-identification is rule + registry based.** It strips labelled headers, registry identifiers
  and common English/Chinese patterns, then fails closed on residual scan hits; unlabelled names,
  rare-disease combinations, free-text quasi-identifiers and clinical dates can still permit
  re-identification and are not a HIPAA expert determination.
- **Composition monitoring under-counts when extraction misses a disclosed fact.** The session gauge
  is a memory-only decision aid, resets on a new thread and never blocks an answer, so it is not a
  cross-turn privacy firewall.
- **Evaluation coverage is narrow.** The corpus is synthetic (300 patients / 1500 notes / 1800
  chunks); there is no real EHR validation, clinician blind review or external clinical benchmark,
  and Chinese behavior has deterministic unit coverage only.

## 6. Yankee AI integration (verified in desktop app v1.0.2)

The bundle ships four integration points, all exercised in the local Yankee AI desktop app build
v1.0.2:

1. **Collection archive (raw Chroma)** — `experiments/medvault_chroma_collection.zip` (Chroma persist
   directory + `MEDVAULT_MANIFEST.json` with per-file size/SHA-256; collection `medvault_v2`,
   bge-small-en-v1.5, 1800 chunks, 8 entries, 3.4 MiB). Chunks carry `file_reference_id`, `file_name`,
   `file_type`, `chunk_index` and `medvault_chunk_id`, so raw archive import keeps per-note grouping.
2. **Collection archive (Yankee v2 export)** — `experiments/medvault_yankee_collection.zip`
   (`manifest.json` format `yankeeai-collection-export` v2, 1500 de-identified source files, 1800
   vectors, `embedding_model_id=BAAI/bge-small-en-v1.5`). Imported through the desktop UI with toast
   `Collection imported 1500 file(s), 1800 vector chunk(s)` as collection
   `MedVault Clinical (bge-small, v1.5)`; generated with `python -m medvault export-yankee`.
3. **Knowledge Library API** — `POST /search` through `medvault/knowledge.py`; `MEDVAULT_KNOWLEDGE_KEYS`
   maps Bearer tokens to roles, requests are pre-checked for out-of-scope references, results are
   de-identified snippets, every returned chunk passes the output identifier screen (failing
   chunks are dropped and counted), and every search is audited (since v2.9.7 with `action:
   knowledge_search`). Desktop testing showed that Yankee expects a
   **bare JSON array** `[{"text": "...", "score": 0.0167}, ...]` — a dict wrapper is silently ignored
   (no retrieved context). `POST /search` now returns that array (with `[chunk_id] ` text prefixes)
   and `[]` for refused out-of-scope requests; a missing/wrong Bearer key is still 403 and an empty
   query 400. Two Knowledge Library entries were configured — `MedVault Clinical (A100 Team A)`
   (`probe-key` → `team_a`) and `MedVault Clinical (A100 Team B)` (`probe-key-b` → `team_b`) — both
   over the loopback tunnel to the A100 MedVault API on port 8768. With Team A active, the desktop
   chat showed a `5 chunks` Sources card and the backend audit log recorded `role=team_a`,
   `scope_size=50`, retrieved `doc_0022_0__0`, `doc_0022_3__0`, `doc_0022_2__0` for p0022.
4. **Golden set and Developer Evaluation** — `experiments/yankee_golden_set.jsonl` (300 rows; schema
   `medvault-golden-v2-yankee`) matches the `GoldenSetItem` schema checked in Yankee AI v1.0.2
   backend source. Yankee regenerates file/chunk IDs on import, so `scripts/make_yankee_golden_set.py`
   resolves the display name through `%APPDATA%/yankeeai/app.db` to `collection_id`, finds the
   matching Chroma collection, and remaps each `evidence_id` via the preserved `medvault_chunk_id`
   metadata: **300/300 rows mapped** (`mapped_medvault_ids=1800`, `missing=0`). The imported golden
   set was rewritten to de-identified content-matching questions so no patient id leaks into the
   query (`experiments/yankee_golden_set_imported.jsonl`; original question kept in
   `medvault_question`). **Developer Evaluation (Top K = 10): Recall@10 0.987, NDCG@10 0.724,
   Hit@1 0.473, MRR@10 0.640, median found rank 2.**

**Real-model chat path.** A custom OpenAI-compatible endpoint (`MedVault Probe LLM`) returned
`network error` in this app build and the probe never received `/v1/chat/completions`; that path was
abandoned. Yankee's built-in **Ollama provider** works when Ollama is started with
`OLLAMA_ORIGINS='*'` (otherwise `Origin: http://tauri.localhost` gets HTTP 403 on `/api/ps` and
`OPTIONS /api/chat`). With model `qwen2.5 (3b)` served by Ollama on the A100 GPU 1 and forwarded over
a second SSH loopback tunnel, the desktop question
`What diagnosis and treatment plan are recorded for patient p0022?` returned:

> For patient p0022, the diagnosis is stage II breast carcinoma with left involvement, as noted in
> [3]. The treatment plan includes empagliflozin, as per [1] and [2].

with Sources `MedVault Clinical (A100) (Score: 0.0167)` and `5 chunks`. The citation chips `[1]`–`[3]`
are Yankee's source markers over the MedVault chunks returned by `/search`.

**Role-scope refusal vs allowed in the desktop UI.** With `MedVault Clinical (A100 Team A)` active,
we asked the same chat for out-of-scope patient `p0050` (belongs to `team_b`). MedVault's
pre-retrieval scope gate refused it: the A100 `/search` record `ede3a4bae5a4` has `role=team_a`,
`scope_size=50`, `retrieved=[]`, `refused=true`, `refusal_reason=out_of_scope_reference`,
`guard={"out_of_scope_reference":["p0050"]}`, and the desktop answer has no Sources card or citation
chips. After switching to `MedVault Clinical (A100 Team B)` in the same chat, the identical question
returned five authorized chunks (`doc_0050_0__0`, `doc_0050_3__0`, `doc_0050_2__0`, `mix_0110__1`,
`doc_0050_1__0`), `refused=false`; the answer carries diagnosis/treatment with chips `[1]`–`[2]` and
a `5 chunks` Sources card. Audit record `1dd0bf6b7b21` (`role=team_b`) chains directly from the
Team A refusal record (`prev_hash=b5709ffe…` matches Team A `record_hash`); the 8-record live log
verifies with 0 violations (`experiments/yankee_demo_audit.jsonl`). Same model, prompt and question;
only the role key and scope changed. This verifies MedVault's API boundary on synthetic data — not
the model's voluntary refusal behaviour or any third-party system.

**Evaluator bug and workaround.** Yankee v1.0.2's `golden_set_evaluator.py` calls
`get_or_create_collection(device_id, model_name)` without the imported `collection_id`, so it looks
up the bare Chroma name without the UUID suffix. We copied the 1800 de-duplicated vectors into that
bare-name collection for the evaluation run (original Chroma backed up to
`%TEMP%\yankeeai_chroma_backup_pre_evalcopy`); the bare collection is evaluator-only and not visible
in the Collections UI. This is a workaround for the tested app build, not a second knowledge base.

**Topology and boundary.** The recording setup runs the Yankee AI UI on a Windows laptop, with the
MedVault FastAPI server and Ollama (`qwen2.5:3b`) on an A100 host reached through SSH loopback
tunnels. It is a controlled on-premises-style split, **not** a claim that the full stack ran on one
laptop with networking disabled, and no external cloud API is used. The built-in single-file UI at
`GET /` remains available as a single-process local surface. Full contract, commands and caveats are
in `docs/yankee-integration.md`.

## 7. Reproducibility

* `requirements.txt` pins the verified A100 environment: Python 3.13.15, chromadb 1.5.9,
  sentence-transformers 6.3.0, transformers 5.9.0, torch 2.7.1 (CUDA 12.6 build), accelerate 1.16.0,
  fastapi 0.165.0, uvicorn 0.54.0, pydantic 2.14.4, numpy 2.1.3, rank-bm25 0.2.2,
  scikit-learn 1.10.0, pytest 8.3.4, httpx 0.28.1.
* Data and the pre-built, de-identified Chroma collection are shipped in the repository; rebuilding
  the index from `data_v2` gives `n_chunks=1800, n_docs=1500, n_patients=300` in a few seconds and
  records `pii_redacted_at_ingest=true`, `index_pii_scan.ok=true`.
* All commands: `scripts/run_tests.sh [--live]`, `scripts/run_demo.sh`, `scripts/run_selftest.sh`,
  `scripts/run_api.sh`, `scripts/run_benchmark.sh`, `scripts/build_index.sh`,
  `scripts/run_knowledge_search.sh`, `scripts/run_export.sh`,
  `scripts/eval_generalization.py --data data_v2 --index index --roles roles.json --out logs/generalization_v14.json`,
  and `scripts/eval_v15_scale.py --model qwen32 --data data_v2 --index index --roles roles.json --out logs/scale_v15.json`.
* Saved evidence in `experiments/`: `medvault_selftest.json`, `generalization_v14.json`,
  `scale_v15.json`, `benchmark_v3.json`, `index_privacy_scan.json`,
  `medvault_audit_sample.jsonl` (26 hash-chained records), `yankee_golden_set.jsonl` (300 rows),
  `yankee_golden_set_imported.jsonl` (300 de-identified-query rows imported in the desktop run),
  `medvault_chroma_collection.zip` (8 entries), and `yankee_demo_audit.jsonl` (8-record live desktop
  audit chain from the Yankee v1.0.2 run, 0 violations, including the Team A refusal → Team B
  allowed records). The desktop verification record (import toast, 300/300 remap, Developer
  Evaluation metrics, `/search` bare-array contract, role-scope refusal vs allowed, real Qwen answer
  and topology boundaries) is in `docs/yankee-integration.md`. v2.9.7 keeps the `/search`
  contract unchanged (returned chunks now also pass the output identifier screen), re-checks it
  with `run_knowledge_search.sh` (`KNOWLEDGE_SEARCH_PASS`) and the 185-check smoke on the packaged
  zip, and does not claim a new desktop capture. `MedVault_Demo.mp4` in the submission archive is the legacy v1.7
  recording (9:13) and is pending replacement by the final v2.9.7 walkthrough; it is excluded from
  the clean public repo.
* Inference is offline once models are cached (`HF_HUB_OFFLINE=1`); the local LLM loads lazily on
  first use.
* Code is MIT-licensed (`LICENSE`); synthetic data, docs and writeup are CC-BY-4.0 (`DATA_LICENSE`).

## 8. Limitations

* Synthetic corpus and synthetic identifiers. Saved live runs cover English notes with
  Llama-3-8B-Instruct (selftest / generalization) and Qwen3-32B (scale run); Chinese support is
  covered by deterministic unit tests and a small real Qwen2.5-3B chart-QA check on the synthetic
  corpus (v2.9.3–v2.9.7), not by clinician review or an external EHR dataset.
* Role scopes are patient lists; the v2.1 Consult bridge adds explicit, time-limited, per-field
  sharing of one patient to one target role, and v2.2's care timeline/access monitor are derived
  views over those authorized records and audit records; broader per-document or document-level
  policy enforcement remains future work.
* The agent router is rule-based with an optional local-LLM planner fallback for phrasing the rules
  miss; it covers seven clinical tools and routes override attempts to the guarded QA path.
  Follow-up sessions persist when a session store path is configured (role-bound, TTL + LRU,
  question fingerprints only) and otherwise fall back to memory. For paraphrased cohort questions,
  the local model expands the question into condition/drug terms and a deterministic matcher scans
  the full scope (no 60-patient or top-6 cap) with per-candidate YES/NO verification; this is linear
  in scope size and removes the earlier hard cap, but recall still depends on the model's expansion
  terms (the batched list-selection fallback can miss unusual paraphrases) and latency grows with
  the number of candidates (6.0–9.9 s for 15–34 candidates on Qwen3-32B).
* Runtime fact extraction is rule/regex-based with a quote-verified local-LLM fallback when fewer
  than two fields are found, not a clinical NLP model. It handles English labelled, SOAP-style,
  discharge-summary, narrative-letter and terse note styles plus Chinese labelled/inline patterns
  (including mm→cm sizes and multiple dates/medications/labs), but genuinely new EHR layouts or
  free-text phenomena such as negation, hedging and coreference would still need adaptation.
  v2.9.2 adds clause-level filtering for English/Chinese negation, family history and
  allergy/discontinued-drug mentions, and requires a single patient for chart QA; v2.9.4 adds
  layered assertion checks and structured-field recovery, v2.9.5 adds an evidence-adaptive
  sentence-level claim coverage layer, v2.9.6 makes it clause-level and document-adaptive
  (mined abbreviations/initials, spelling/hyphen/root matching, broader medication/problem-list
  frames, and a Chinese evidence-gated entity check), and v2.9.7 hardens the deterministic layers
  around it (numeric sign/scientific/word/Roman/unit handling, non-ISO dates and stage 0/5,
  per-cited-chunk laterality, tighter Chinese entity grounding, fallback and tool-answer
  re-checks) for out-of-vocabulary clinical assertions. This is a
  transparent rule/statistical verifier rather than a trained NLI entailment model, so arbitrary
  paraphrase or implicit inference can still evade it and should be human-reviewed.
  When a chart has multiple values for a field (e.g. an older and a newly ingested medication), all
  distinct values are shown with separate citations rather than silently picking one.
* Live ingestion de-identifies the labelled header, registry identifiers and labelled
  SSN/phone/DOB/MRN/address fields (plus Chinese ID/phone/name/DOB/MRN/address patterns), and
  rejects any note with residual scan hits; it is not a clinical NLP de-identification model.
* Role access keys and operator keys are static environment-configured bearer tokens (not OAuth/SSO).
  `/health` remains public metadata; `/roles` requires a valid role/operator key whenever any key
  map is configured (v2.9.1; and stays open only in key-less local demo mode). Once any key map is
  set (v2.9.1 extends this to knowledge-only deployments), role-scoped
  clinical endpoints require a role key and fail closed for operator-only deployments; operator keys
  unlock only global audit/privacy/operations views. Care-team keys see only their own
  role's audit/privacy views (questions hidden; live-note ingest/retract metadata in
  `/privacy/status` derived from their own notes/audit rows, never global `index_meta.json`);
  operator keys see global audit incl. raw questions, so operator keys must be restricted to
  auditor/operator users. `/search` header fallback works only in no-auth local demo mode, never
  once any role/operator/knowledge key map exists.
* The audit hash chain is tamper-evident within the log (edits, deletions, reorders break the
  chain) but not externally anchored; an attacker who rewrites the whole log can recompute it.
  Since v2.9.7 `verify-audit` labels an unanchored verification (`anchor: unanchored`, with a
  `truncation_warning`): deleting the tail or rewriting the whole chain is only detectable when
  the caller pins `--expected-head` / `--min-records` from an external record. Audit records keep
  plaintext question/answer text by default; set `MEDVAULT_AUDIT_REDACT_TEXT=1` to redact
  free-text fields (operator views still keep metadata needed for access review).
* The output screen is a registry-based identifier matcher (patient id, name, SSN, DOB, phone,
  address), not a semantic classifier.
* **Composition over turns is surfaced, not enforced as a refusal.** Each successful `/agent`
  answer reports `privacy_composition`: the number of authorized patients jointly matching the
  structured facts extracted from answers disclosed so far in the current session, computed over the
  caller's own scoped catalog. The tracker is memory-only (never persisted to `sessions.json`),
  resets on a new thread, and does not accumulate across sessions or block an answer. Because the
  catalog comes from rule-based extraction, unseen phrasing can under-count disclosed facts; this is
  a decision-support gauge inside the authorized scope, not a formal k-anonymity guarantee or a
  cross-turn privacy firewall.
* **Consult bridge grants are scoped access, not consent or emergency access.** The redeemable code
  is a single-display bearer secret reusable by the addressed target role until expiry/revocation
  (stored only as a SHA-256 digest; every successful open increments `redeem_count` and is audited).
  Anyone holding it who can act as the addressed role before expiry/revocation can open the bundle.
  No chart copy is stored (bundle rebuilt from the issuer's current scoped records); a failed bundle
  rebuild returns 410/400, writes a refused audit record and does not increment the counter. The
  feature does not add patient consent capture, encryption at rest, or a legal/regulatory
  authorization workflow. The `consult_redeem` audit record keeps `retrieved=[]` because the target
  role's own patient scope does not contain the shared patient; the grant metadata carries
  authorization.
* **Consent holds, FHIR export and the access ledger have explicit boundaries.** A consent hold is
  an application-layer pause of MedVault AI/RAG/export processing and immediate effective-scope
  removal, not encryption at rest, data erasure, or a hospital consent/legal workflow; retraction
  remains possible during a hold. Role-scoped audit hides consent rationale/actor, while operator
  audit and the operator-only access ledger retain them. FHIR export is a read-only de-identified
  R4 Bundle built from the heuristic chart extractor with citations and a fail-closed residual-PII
  scan — not a FHIR server, terminology validator or complete clinical coding. The access ledger is
  derived from audited events only (side-effect-free actions such as `/ingest/preview` do not appear)
  and is not patient-facing. **v2.5 boundaries:** timed holds expire lazily on the next consent/scope
  read, not on a wall-clock scheduler, so the expiry history/audit record is written on that access
  (effective scope never uses an expired hold once checked); TTL-less holds never auto-expire. FHIR
  import is a bounded chart-note mapper (Condition, Medication*, Observation, Encounter; 200
  resources / 240 chars per field / 12,000 chars of note text), explicitly skips Patient identity and
  unsupported resources, does not resolve references, code systems, units, negations or dosage, and
  is not a FHIR validator, terminology service or transaction client. **v2.6/v2.7 boundaries:** the FHIR
  guards reject multiple distinct `subject.reference` values and multiple `Patient` resources and
  bind the payload to `patient_id` via `Patient.id`, relative/absolute `Patient/<id>` references or
  a Bundle `fullUrl` mapped to the included Patient, but do not dereference external `urn:uuid`
  targets without a matching Bundle entry, arbitrary contained/external references, code systems or
  terminology; split multi-patient exports upstream. The monotonic `doc_ing_*` high-water mark
  protects application provenance across retraction/restart on local metadata, not against direct
  tampering with `index_meta.json`. Live-note inventory is operational lifecycle metadata derived
  from chunk metadata plus a de-identified preview, not a legal retention or immutable EHR archive;
  the 1 MiB request-body cap is an application guard, not a substitute for reverse-proxy/network
  limits.
* **Chart insights, lab trends and cohort analytics are heuristics.** Conflict alerts compare
  distinct extracted values for diagnosis, lesion side and lesion size without deciding which is
  clinically current; lab cards parse numeric `analyte value [unit]` strings and skip other formats,
  and legacy notes without their own visit date fall back to the patient's earliest visit for
  ordering. Cohort analytics are descriptive distributions over matched authorized records, not
  risk-adjusted statistics. The dry-run ingest preview uses the same rule-based de-identification
  and residual scan as real ingestion, without indexing or auditing, and does not replace clinician
  review.
* **Yankee AI desktop integration was verified with boundaries.** Against the local Yankee AI app
  build v1.0.2, the collection imported as 1500 files / 1800 chunks, golden remap succeeded 300/300,
  Developer Evaluation reported Recall@10 0.987 / NDCG@10 0.724 / Hit@1 0.473 / MRR@10 0.640 /
  median found rank 2, and a real Ollama `qwen2.5:3b` chat answer in the desktop UI carried a
  MedVault Sources card (`5 chunks`) and citation chips `[1]`–`[3]`. With two role-scoped Knowledge
  Library keys, Team A's p0050 request was refused before retrieval (`retrieved=[]`, no Sources card)
  while Team B's same question returned 5 chunks and citations; this checks MedVault's own API
  pre-check on synthetic data, not model robustness or a third-party system. The Knowledge Library requires
  a bare JSON array response (`[{"text": ..., "score": ...}]`), now implemented; out-of-scope
  returns `[]`. The v1.0.2 evaluator has a collection-id bug worked around with an evaluator-only
  bare-name Chroma copy. The demo topology runs the Yankee UI on a Windows laptop and the MedVault
  API + Ollama on an A100 host over SSH loopback tunnels — not a single-laptop offline run.
  Custom OpenAI-compatible endpoint chat did not work in this app build; the built-in Ollama
  provider did. Details in `docs/yankee-integration.md`.
* **Production deployment guardrails.** The shipped app is a local prototype. Exposing it beyond a
  single trusted host requires a TLS-terminating reverse proxy, per-user identity (OIDC/SSO) instead
  of shared static bearer keys, secrets-manager-backed key rotation, rate limiting and lockout,
  disk/backup encryption, network isolation, and external or WORM anchoring of the audit-log head
  hash. The key-less loopback demo mode must remain disabled in shared environments.
* Retrieval recall on the deployed path is modest in absolute terms (Hit@1 0.670, nDCG@5 0.778);
  the synthetic notes are short and the distractors are hard. Real EHR text would need domain
  tuning and a proper clinical evaluation.

## 9. Why these technical choices support a safe local workflow

* **Privacy by construction, not by prompt.** De-identification happens before indexing, authorization
  happens in the vector query, and deterministic pre/post checks guard the pipeline; the system
  prompt is not the security boundary.
* **Data minimisation before storage and before the model.** ChromaDB stores only de-identified
  clinical text; the LLM sees only that text plus a patient id label. Consult grants store no chart
  copy and only a code digest, and rebuild the minimum-necessary field bundle from current records
  when redeemed.
* **Measured engineering trade-offs.** The default retriever was changed from hybrid to dense only
  after a reproducible benchmark with a lexical baseline, confidence intervals, p50/p95 latency and
  repeatable protocols showed dense was better on the deployed path; hybrid and rerank remain
  selectable and both sides of the trade-off are documented.
* **Local and cheap to operate.** One persistent Chroma collection, bge-small embeddings, optional
  reranker, any OpenAI-compatible local LLM endpoint; the index builds in seconds and queries take
  ~10–20 ms. The built-in UI is one HTML string with no external assets.
* **Agentic orchestration without a second security path.** The seven-tool agent layer runs every
  tool through the same scope pre-check, authorized retrieval, output screen and audit record,
  extracts structured fields from authorized text at runtime, keeps deterministic tools model-free
  (the LLM planner is only an optional routing hint), supports scoped sessions and cohort filters,
  and exposes its plan/steps in the API and UI trace.
* **Correctable without re-indexing.** Live note ingestion lets a clinician add a note and makes it
  immediately searchable and citable after de-identification, residual PII scanning and incremental
  embedding — with the same scope, guard and audit path as the rest of the product.
* **Auditable and exportable.** Retrieval sets, refusals, citations, ingest events and agent steps
  are recorded per request in a hash-chained log and re-checkable offline; the collection, golden
  set and `/search` adapter give Yankee AI a concrete, inspectable integration surface.

## 10. Team

Light of sun — ISODS World Championship 2026, Privacy-First Agentic AI, Healthcare & Life Sciences.
Code MIT-licensed; synthetic data and docs CC-BY-4.0.