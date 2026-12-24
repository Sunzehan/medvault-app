# Architecture notes

![architecture](../assets/architecture.png)

## Package layout (`medvault/`)

| Module | Role |
|---|---|
| `paths.py` | Data / index / roles / audit paths; overridable with `MEDVAULT_DATA`, `MEDVAULT_INDEX`, `MEDVAULT_ROLES`, `MEDVAULT_AUDIT_LOG` |
| `corpus.py` | Loaders for notes, facts, registry, QA; `RegistryIndex` maps synthetic identifiers (name, SSN, DOB, phone, address, patient id) and arbitrary role-registered patient ids (e.g. `MRN-1042`) to patients, and answers "is this text mentioning an out-of-scope patient?" including unknown ID-like references (`MRN-2042`, `pt_7`) |
| `privacy.py` | Ingest de-identification: `identifier_values`, `prepare_registry`, `sanitize_for_index` (strip generic direct-identifier header lines, replace registry identifiers and labelled SSN/phone/DOB/MRN/address fields — plus Chinese ID/phone/name/DOB/MRN/address patterns — with `[KIND_REDACTED]`, keep clinical dates), `scan_pii` (kind/position/hash only, never echoes values) |
| `ingest.py` | `chunk_text()` — paragraph, line and sentence-aware chunking for newly added notes (default 900 chars) |
| `extract.py` | Template-agnostic runtime field extraction from authorized chunk text: `extract_values()`, `extract_fields()`, `all_facts_from_hits()`, `all_facts_for_patient()`, `facts_from_hits()`, `facts_for_patient()` — English and Chinese labels/inline phrasing for diagnosis, lesion size (mm→cm, 毫米/厘米), side (left/right/bilateral, 左侧/右侧/双侧, plus v2.9.4 explicit `Side:`/`侧别：` labels), medication, visit date, lab; every value carries its `chunk_id`; v2.9.2 clause-level filtering drops negated/family-history diagnoses and allergy/stopped medications while preserving past medical history; multi-value and verbatim excerpt fallbacks; no `facts.json` read |
| `lexicon.py` | v2.9.2 transparent Chinese→English clinical glossary used only for retrieval query expansion and cohort vocabulary matching; preserves the original question, scope and prompt; covers the demo diagnoses/drugs plus common labs and chart fields |
| `roles.py` | `roles.json` generation/loading: 6 care teams × 50 patients |
| `index.py` | `build_index()` and `MedVaultIndex`: v2.9.0 adds a re-entrant index lock shared by `add_note`/`retract_note` mutations and `search`/`scope_chunks` reads (with query embedding computed outside the lock and the authorized pool re-read under it) so concurrent live updates cannot race on in-memory arrays or BM25 statistics; `build_index()` and `MedVaultIndex`: sanitizes every chunk and scans the built collection before publishing (`pii_redacted_at_ingest`, `index_pii_scan` in `index_meta.json`), `verify_index_privacy()`; `scope_chunks()` for scoped full-pool reads; `add_note()` for incremental ingest and `retract_note()` for scoped live-note deletion (rebuilds arrays/maps/BM25, bumps `revision`, updates `ingested_chunks`/`retracted_chunks`/last-retract metadata and persists a monotonic v2.7 `last_live_doc_seq` high-water mark via atomic `index_meta.json.tmp` → `os.replace`); ChromaDB persistent collection, `where` pre-filter, dense default + optional BM25 / RRF / cross-encoder rerank, automatic BGE query prefix from `index_meta.json` |
| `llm.py` | `OpenAICompatLLM` (any `/v1/chat/completions` endpoint; v2.9.0 sends a socket timeout on every request, retries transient HTTP 408/429/5xx and connection/timeout/parse failures with bounded backoff, and raises clear `RuntimeError`s for malformed responses) and `LocalHFLLM` (in-process cached HF chat models, loaded lazily on first `chat()`; v2.8.1 serializes lazy loading and generation with an inference lock so concurrent API calls cannot double-load or call the same model concurrently; v2.9.0 selects a cached HF snapshot deterministically — preferring config-bearing snapshots and newest mtime with name tie-break) |
| `guard.py` | Scope pre-check, prompt de-identification (`deidentify_question` with cached registry redactor; v2.9.2), refusal patterns, output identifier screen, citation parser (incl. `doc_ing_*` ids), v2.9.3 numeric grounding check with canonical comparison, v2.9.4 `clinical_conflicts()` structured assertion checks over cited chunks (laterality, stage, ISO date, drug, allergy, diagnosis/negation) and `is_negative_finding()`; v2.9.5 adds evidence-adaptive sentence-level `_adaptive_claim_conflicts()` (assertion-phrase extraction, stem/trigram/abbreviation normalization derived from the cited chunks, negative/hedged/question skip) for out-of-vocabulary clinical assertions (`adaptive_claim`); v2.9.6 makes it clause-level and document-adaptive: mines abbreviations/initials from cited text, adds fuzzy spelling/root and hyphen/space matching, broader drug/problem-list assertion frames, comma/contrast negation scope, Chinese evidence-gated entity checks, and pre-split question detection (citation-aware `is_model_refusal` unchanged); v2.9.7 hardens numeric/date/stage/laterality/Chinese-entity checks and re-checks fallback and tool answers |
| `pipeline.py` | `MedVaultEngine.ask()` (v2.9.2 requires exactly one named or context-bound patient, expands Chinese queries via `lexicon`, redacts the question before the LLM prompt, and withholds answers with missing/unknown citations in favour of deterministic cited extracts with `citation_fallback`; v2.9.3 withholds numbers absent from cited chunks with `numeric_fallback: true`; v2.9.4 adds `question_fields()`/`structured_answer()` field-aware fallback, `assertion_fallback: true` + JSON `guard.clinical_conflicts` when an answer contradicts its cited chunks, `structured_recovery: true` when the model falsely says a requested field is absent although the chart has it, and a 7,000-character LLM evidence budget in `build_user_prompt`; context patient support, 4000-char question cap; if the LLM backend raises, returns a labeled de-identified citation-bearing extract from the same authorized hits with `generation_backend="deterministic_extractive"`), `MedVaultEngine.ingest()` under a write lock (scope check, de-identify, residual PII scan, chunk, incremental index, `/ingest` audit; optional `endpoint`/`action`/`extra_audit`/`extra_meta` so v2.5/v2.6 FHIR imports reuse the same path as `fhir_ingest`; chunk metadata stores v2.6 `doc_type`, `source`, `ingested_utc` and optional `fhir_fields`; v2.7 `_next_live_doc_id()` allocates monotonic `doc_ing_*` ids from indexed docs + in-process counter + persisted `last_live_doc_seq`, never reusing an id after retraction or restart), `MedVaultEngine.preview_ingest()` dry-run de-identification (scope/input checks, clean text, redaction counts, residual scan, `stored:false`; no index or audit write), and `MedVaultEngine.retract_note()` (scope-checked live-note deletion + `/notes/retract` audit) |
| `consults.py` | `ConsultStore`: thread-safe time-limited, revocable cross-role consult grants (optional JSON persistence, `max_grants`, 7-day expiry cleanup, SHA-256 code digest only, no chart copy); `create`, `inspect` (side-effect-free redeemable snapshot), `redeem` (increments count only after the bundle rebuild succeeded), `revoke`, `issued_by`, `received_by`, `summary`; `ConsultError` with 400/403/404/410 status codes |
| `consent.py` | v2.4/v2.5 `ConsentStore`: thread-safe persistent patient-level AI-processing holds (`{"version":1,"holds":{...},"history":[...]}`, reason 3–240 chars, patient-id validation, duplicate hold 409 / release-not-held 404 semantics); v2.5 adds injectable `clock`, optional per-hold `ttl_minutes` (1–10080, stored with `expires_utc`), lazy `_expire_locked(now)` purge that moves expired holds to history (`status="expired"`, `event="expire"`, `expired_utc`), and an expire hook (`set_expire_hook`) the server wires to the audit log; `is_held`, `held_patients`, `get`, `active`, `expired`, `history`, `hold`, `release`, `summary` (`n_active`/`n_scheduled`/`n_expired`/`n_history`/`persistent`) all purge expired holds; legacy holds without TTL never expire; scope helpers `active_scope` (nominal scope minus held patients), `held_only_refusal` (distinguish a hold-only refusal from ordinary out-of-scope) and `ensure_patient_accessible` |
| `fhir.py` | v2.4/v2.5 `build_fhir_bundle(role, patient_id, chart, registry_rows, generated_utc)` → de-identified FHIR R4 `Bundle(type=collection)` with Patient, Condition, MedicationStatement, Observation (labs, lesion size, side) and Encounter resources, source-chunk citations in resource notes, `de-identified` tag and `Restricted` security label, and a fail-closed residual-PII `scan_pii` (raises `ValueError` → server 422); v2.5 `build_note_from_fhir_bundle(bundle, expected_patient_id=None)` maps an R4 `Bundle` or single clinical resource into de-identified note text (`Condition`→diagnosis, `MedicationStatement`/`MedicationRequest`/`MedicationAdministration`→treatment plan, `Observation`→labs/lesion size/side, `Encounter`→visit date), explicitly skips `Patient` demographic/identifier fields and unsupported resources, and returns `(note_text, meta)` with `field_counts` (`diagnoses/medications/labs/lesion_size/lesion_side/encounters`), `n_entries`, `n_fields`, `generated_chars`, `ignored_counts`, `patient_resources_skipped`, `patient_identity_skipped`, `skipped_fields` and v2.6 `n_distinct_subjects`; v2.6 rejects Bundles with clinical resources for multiple `subject.reference` values or multiple `Patient` resources (fail-closed `ValueError` → 400) before any mapping; v2.7 binds the payload to `expected_patient_id` by resolving `Patient.id`, `subject.reference` (`Patient/<id>`, absolute `/Patient/<id>[/_history/...]` or a Bundle `fullUrl` mapped to the included Patient) and fails closed on mismatch, Patient/subject conflict, missing identity or unresolved `subject.reference`, returning `identity_checked`, `expected_patient_id`, `identity_sources`, `resolved_subject_ids` and `n_unresolved_subject_refs`; empty clinical payloads still report `no importable clinical fields` first; bounded to 200 resources, 240 chars per field and 12,000 chars of note text |
| `agent.py` | `MedVaultAgent.run()`: rule router (+ optional local-LLM planner fallback `llm_plan`) → 7 tools (`clinical_qa`, `patient_summary`, `medications`, `timeline`, `compare`, `list_scope`, `cohort_query`), runtime extraction from authorized text (rule/regex + quote-verified LLM fallback when fewer than two fields are found), excerpt fallbacks, `MedVaultAgent.chart(role, patient_id)` deterministic citation-backed chart view for the patient workbench (`use_llm=False`) with `insights` (record-variant conflicts across authorized notes), `lab_series` (numeric analyte trends with date/delta/direction, unit comparability and `date_anchored`), v2.2 `timeline` + `timeline_summary` (chronological citation-backed visit/medication/lab/finding events from `_build_timeline`, undated last, legacy notes anchored to earliest visit), and v2.6 `patient_notes(role, patient_id)` live-document inventory (`live_notes`: doc_id/doc_type/source/ingested_utc/fhir_fields/chunk_ids/n_chunks/240-char de-identified preview + `live_notes_summary`; included in chart and exposed via `/patients/{id}/notes`; chart source chunks also carry `doc_type`/`source`/`ingested_utc`), `MedVaultAgent.consult_bundle(role, patient_id, fields, include_excerpts)` minimum-necessary consult projection with citations and optional ≤360-char de-identified excerpts, `MedVaultAgent.handoff(role, patient_id)` deterministic markdown handoff export with citations and `## Care timeline`, scope-catalog cache keyed by `(role, index.revision, len(scope), sha256(sorted effective scope))` so consent hold/release invalidates it immediately (v2.9.0), with defensive current-scope filtering in cohort matching/facets; `MedVaultAgent.cohort_search(role, diagnosis, drug, side, min_size_cm, max_size_cm, visit_from, visit_to, limit)` structured cohort filter over the scoped catalog (facets, per-field citations, validation, up to 200 rows, plus `analytics` distributions over all matched rows before `limit`), session composition disclosure gauge (`_disclosed_values_from_answer`, `_composition_snapshot`, `_attach_composition` → `privacy_composition`; facts tracked memory-only in `SessionStore._disclosure`), persistent role-bound `SessionStore` (TTL/LRU, question SHA-256 fingerprints only), `parse_cohort_filters()` / `_row_matches()` (English + Chinese thresholds/labels), v1.5 semantic cohort path: LLM query expansion to `{condition|medication, terms}` → deterministic full-scope term match (no 60-patient cap) → per-candidate YES/NO verification; v2.9.0 semantic cohort answers cap output explicitly at `MEDVAULT_SEMANTIC_COHORT_LIMIT` (default 30, max 200), report `total_matched`/`truncated`/`verification_capped`/`verified_candidates` and add a visible truncation note, and bound query-expansion LLM verification to the same cap; scope-wide batched list-selection fallback (40 patients/batch), shared scope pre-check + output guard, per-step trace (`route`, `scope_check`, `context`, `llm_plan`, `retrieve`, `tool`/`local_llm`, `output_guard`, `audit`), `needs_patient` clarification |
| `knowledge.py` | Yankee AI Knowledge Library adapter: Bearer key → role (`MEDVAULT_KNOWLEDGE_KEYS`), `extract_query` / `extract_top_k`, pre-retrieval scope gate over the role's **effective scope** (held patients excluded), de-identified snippets, audit record with `endpoint: "/search"` (hold refusal recorded with `refusal_reason="consent_hold"`) |
| `export.py` | `export_collection()` (Chroma persist dir + `MEDVAULT_MANIFEST.json`, format `medvault-chroma-archive-v1`); `export_yankee_collection()` (Yankee AI `yankeeai-collection-export` v2: `manifest.json` + `vectors/chunks.jsonl` + de-identified source files); `export_golden_set()` (300-row JSONL, schema `medvault-golden-v2-yankee` with Yankee `GoldenSetItem` required fields plus MedVault provenance) |
| `webui.py` | Single-file local web UI (`INDEX_HTML`, inline CSS/JS, zero external requests), six top-level workspaces and seven sidebar demo scenarios (v2.5+): **Chat** (session follow-up, answer cards, evidence excerpts, collapsible trace, New thread, live session composition gauge strip), **Patient workbench** (in-scope patient list with held-count note, structured chart fields, conflict-variant banner/badges, lab observation cards + inline SVG trend chart, v2.2 **Care timeline** with filter chips and anchored-date markers, **Download chart JSON**, v2.4 **Download FHIR R4**, visit timeline, de-identified source chunks + citations, Copy handoff, Share consult, Retract note for live-ingested chunks), **Cohort studio** (structured diagnosis/drug/side/size/visit filters, facet selects, clickable analytics distributions + lesion-size summary, match stats, cited patient cards, CSV export, Copy patient IDs, Open chart/Ask about actions), **Consult bridge** (create a TTL/field/excerpt-scoped referral with a single-display code reusable until expiry/revocation, redeem a code as target role, issued/opened lists, issuer revoke), **Retrieval lab** (live dense / hybrid / BM25 comparison with hits, scores, latency, scope badge), **Privacy & audit** (privacy + operations stat cards incl. consult grants and consent holds, live request-operations bar chart, v2.2 **Access & privacy monitor** from `/audit/insights` with role allow/refuse bars, endpoint bars, review signals, recent denied attempts and **Download audit report**, v2.4 operator-only **Consent holds** panel (place/release with reason, active hold list) and **Patient access ledger** panel (per-patient cross-team event history), access-control/role table, demo scenarios incl. consult bridge and timeline, filterable/expandable hash-chained audit trail + verify; v2.3 **operator-key sign-in** switches to a global read-only audit view with an operator banner while care-team keys see role-scoped activity with free-text questions and consent rationale hidden); sidebar demo scenario buttons, Recent activity with latency-colored SVG sparkline, sign-in, add-note panel with dry-run de-identification preview. v2.5 adds a consent-hold **TTL selector** (none/15m/1h/8h/24h/7d) with scheduled/expired status and expiry history, and a **FHIR R4 Bundle import** subsection inside the Add clinical note dialog (`fhirText`/`fhirFile`/`fhirPreview`/`fhirSubmit`/`fhirBox`: paste or upload JSON, preview mapping/field counts/skipped resources, commit through `/ingest/fhir`, then refresh patients/chart/privacy/audit), with `fhir_ingest`/`consent_expire` events shown in recent activity, audit console and report; v2.6 adds the **Live notes & imports** section in Patient workbench (per-document source/type badges, timestamp, chunk counts, de-identified preview, one-click **Retract note**) and provenance badges on source chunks; v2.7 adds a **Sign out / switch key** button in auth mode that clears the in-memory key, role, patient list, chart, chat thread, cohort/consult state and audit views and reloads health/login state, plus patient-identity verification info in the FHIR import preview/commit box; v2.8 adapts sign-in prompts and the access-control panel to role-only, operator-only and combined auth modes (shows auth label, operator-key counts and operator-only prompt) |
| `server.py` | FastAPI app + static UI (v2.9.6; `/ask` requires one named or session-bound patient; citation, numeric, clinical-assertion fallback and structured-recovery badges): pure-ASGI `_BodyLimitMiddleware` caps POST/PUT/PATCH bodies before JSON/Pydantic parsing (`MEDVAULT_MAX_BODY_BYTES`, default 1 MiB; declared `Content-Length` or buffered chunked bodies → 413 with security headers; exposed at `/health.limits`); `GET /`, `/health` (now reports `auth_required` when role, operator or knowledge auth is configured, plus `role_auth`/`operator_auth`/`knowledge_auth`), `/auth/me` (same flags; v2.9.1 knowledge-only auth fails closed), `/roles` (v2.9.1 requires role/operator auth when any key map is configured), `/patients` (effective scope + `held_count`), `/patients/{id}/chart` (incl. `timeline`/`timeline_summary`, v2.6 `live_notes`/`live_notes_summary`; v2.8.1 writes metadata-only `chart_view` audit record and returns `audit_id`), `/patients/{id}/notes` (v2.6 live-note inventory, scope + consent-hold enforced; v2.8.1 writes `notes_view` audit record and returns `audit_id`), `/patients/{id}/handoff` (incl. Care timeline), `/patients/{id}/fhir` (de-identified FHIR R4 Bundle, fail-closed PII scan, audited `fhir_export`; v2.9.1 filename sanitized), `/patients/{id}/access-ledger` (operator-only cross-team patient ledger), `/consents` + `POST /consents/hold` (optional `ttl_minutes`) + `POST /consents/release` (operator-only consent holds; expire hook writes `consent_expire` audit), `/examples` (v2.8 fail-closed with role/operator auth; v2.9.1 also fails closed for knowledge-only auth and omits cross-role patient-id examples in auth mode), `/privacy/status` (role-scoped for role keys with v2.8 own live-note/ingest/retract stats derived from the role's index ownership and audit rows plus `index_stats_scope: "role"`; v2.9.7 reports only the effective-scope `n_chunks` and nulls global `index_pii_scan`/`pii_redaction_counts`/`roles` for role keys; global for operator keys with `index_stats_scope: "global"`, `consent_holds` incl. scheduled/expired; `access_control.mode` = `role_keys`/`operator_keys`/`role_header` plus `operator_keys` count), `/metrics` (operator-only in auth mode), `/audit/recent` (role-scoped for role keys with `question: null`/`question_redacted: true`, consent rationale/actor redacted and v2.9.1 consult purpose redacted, global for operator keys), `/audit/insights` (role-scoped/global access monitor incl. consent/expiry/FHIR export + import aggregates), `/audit/verify` (operator-only in auth mode), `/consults`; `POST /ask`, `/agent` (session_id + privacy_composition), `/cohort`, `/consults`, `/consults/redeem` (bundle rebuilt before counter increment; failed rebuild audited and non-mutating), `/consults/{consult_id}/revoke`, `/retrieval/compare`, `/ingest`, `/ingest/preview`, `/ingest/fhir/preview` + `/ingest/fhir` (v2.5–v2.7 FHIR R4 Bundle dry-run and commit bound to `patient_id`, same scope/sanitize/scan/index/audit boundary, `fhir_ingest` action, multi-subject rejection, v2.7 identity binding, `fhir_fields` metadata), `/notes/{doc_id}/retract`, `/search` (role-header fallback disabled whenever any role/operator/knowledge key map is configured); all AI/RAG/export paths use the effective scope (nominal role scope minus patients under a consent hold) while retraction remains possible under hold; role-key binding and `MEDVAULT_OPERATOR_KEYS` operator-key binding (v2.8: once either map is set, role-scoped clinical endpoints require a valid role key; v2.9.1 extends this to knowledge-key-only deployments so they fail closed too, and key lookup uses full-scan constant-time comparison); persistent consent store; session persistence; consult store persistence; security headers including v2.8.1 Content-Security-Policy (`default-src 'self'`, self-only connections/images, `frame-ancestors 'none'`), `Cross-Origin-Resource-Policy` and `Permissions-Policy`, configurable explicit CORS (`MEDVAULT_CORS_ORIGINS`, no wildcard), input length/body limits, request/latency metrics |
| `audit.py` | Append-only JSONL writer with `prev_hash`/`record_hash` SHA-256 chain, cross-thread/process append lock, optional text redaction (`MEDVAULT_AUDIT_REDACT_TEXT=1`; v2.9.1 covers nested `consult.purpose` and `consent.reason`/`release_reason`), reader, and `verify_log()` offline verifier (semantic violations + chain integrity + optional `expected_head`/`min_records`; legacy logs readable). v2.8.1 reports malformed lines as `audit_line_malformed` violations from tolerant reads, refuses appends when the tail is corrupt (`AuditLogError`) and separates a valid unterminated tail before appending; v2.9.1 creates the log/lock owner-only (`0600` on POSIX) |
| `cli.py` | `build-index`, `make-roles`, `ask`, `agent`, `ingest`, `retract`, `serve` (`--session-file`, `--session-ttl`, `--consult-file`, v2.9.2 `--model-name` / `MEDVAULT_MODEL_NAME` for the OpenAI-compatible endpoint; consent store path from `MEDVAULT_CONSENT_FILE` or `consents.json` beside the audit log; v2.9.1 refuses non-loopback `--host` when no key map is configured), `verify-index`, `verify-audit` (`--expected-head`, `--min-records`), `export-collection`, `export-yankee`, `export-golden`, `selftest`, `benchmark` |
| `selftest.py` | Deterministic checks (incl. `index_pii_scan`, citation parsing for `doc_ing_*`) + LLM-free agent checks (summary, follow-up, list_scope, cohort, out-of-scope refusal) + live end-to-end checks |
| `bench.py` | Reproducible benchmark v3 on `data_v2`: TF-IDF baseline, patient-scoped dense / dense+rerank / hybrid / hybrid+rerank, BGE prefix ablation, bge-small vs bge-base, authorized-scope latency p50/p95, Wilson CIs, HNSW sweep vs exact cosine |

## Request flow

```
ask(role, question)
 ├─ validate role                       -> ValueError / HTTP 403
 ├─ screen_question(question, scope)    -> out-of-scope patient id/name? refuse, stop
 ├─ index.search(question, scope, restrict_patients, k, mode="dense", rerank)
 │     dense: ChromaDB query with where {patient_id in scope}
 │     (optional hybrid: BM25 over the same authorized pool + RRF(k=60))
 │     -> top-k Hit(chunk_id, doc_id, patient_id, text, dense, bm25, rrf)
 ├─ evidence gate: empty or top dense < 0.30 -> refuse
 ├─ build_user_prompt: defensive guard.deidentify, label "[chunk_id] patient pNNNN"
 ├─ llm.chat(SYSTEM_PROMPT, prompt)     -> raw answer
 ├─ is_model_refusal?                   -> refuse model_no_evidence
 ├─ screen_answer(answer, scope)        -> out-of-scope identifier? refuse blocked_...
 ├─ parse_citations / unsupported_numbers
 └─ append audit record
```

At index time, `build_index()` runs `sanitize_for_index()` on every chunk before embedding and
`scan_pii()` over the stored texts after writing; any residual hit aborts the build.

### Audit record fields

`id, ts, role, scope_size, question, context_patient, retrieved[{chunk_id, doc_id, patient_id, rrf, dense}],
retrieval_info{allowed_patients, pool_chunks, mode, top_dense, ms}, top_dense_sim, refused,
refusal_reason, answer, citations, guard{unknown_citations, unsupported_numbers, ...},
raw_answer, latency_ms{retrieval, generation, total}, prev_hash, record_hash`

Knowledge Library searches write the same schema with `endpoint: "/search"` and `answer: null`.
Agent runs include `agent: {tool, plan, steps[]}`, `session_id` and `context_patient`.
v1.8 retrieval-lab comparisons write `endpoint: "/retrieval/compare"` / `action: "retrieval_compare"`
with the union of returned authorized chunks in `retrieved`, `retrieval_info: {modes, k, patient_id}`
and `answer: null`; out-of-scope questions write a refused record with `retrieved: []`.
Ingest records use `endpoint: "/ingest"` / `action: "ingest"` with `doc_id`, `patient_id`, chunk
ids, redaction counts and PII scan result. Retract records use `endpoint: "/notes/retract"` /
`action: "retract"`; handoff exports use `endpoint: "/patients/handoff"` / `action: "handoff"` with
retrieved chunk ids + citations. Cohort searches write `endpoint: "/cohort"` / `action: "cohort"`
with `filters`, `n_matched`, `n_returned` and up to 120 unique authorized retrieved chunk refs.
Consult actions write `consult_create` (issuer role, metadata in `consult`, selected field refs in
`retrieved`, empty `citations`), `consult_redeem` (target role, grant metadata, empty
`retrieved`/`citations` since the patient is outside the target's own scope) and
`consult_revoke` (issuer role); a failed `consult_redeem` bundle rebuild writes a refused record
(`refusal_reason="source_unavailable"` or `"bundle_error"`) without incrementing the grant counter;
the code value is never logged. Ingest preview writes nothing.
`/privacy/status` exposes a `consults` summary (total/active/revoked/expired/opened/persistent).
v2.4 consent holds write `endpoint: "/consents"` / `action: "consent_hold"` or `"consent_release"`
with a `consent` object (patient_id, event, reason/release_reason, actor, timestamps); v2.8.1
patient-chart and live-note inventory reads write `endpoint: "/patients/chart"` /
`action: "chart_view"` and `endpoint: "/patients/notes"` / `action: "notes_view"` with the resolved
role, `patient_id`, unique returned chunk references, empty citations, guard counts, latency and
`audit_id` in the response — no chart text or free-text question is stored; direct
requests naming a held patient write a refusal with `refusal_reason: "consent_hold"`. v2.5 timed
holds add `ttl_minutes`, `expires_utc` and `event: "expire"`; lazy expiry writes a hash-chained
record with `endpoint: "/consents/expire"` / `action: "consent_expire"` / `actor: "system:ttl"`.
FHIR exports write `endpoint: "/patients/fhir"` / `action: "fhir_export"` with a `fhir` summary
(`n_resources`, `by_resource`, `residual_pii_ok`, security labels) and the exported chunk/citation
ids; v2.5 FHIR Bundle imports write `endpoint: "/ingest/fhir"` / `action: "fhir_ingest"` (preview
writes nothing) with `fhir_import` field/resource counts in the record and response. Access-ledger
reads write `endpoint: "/patients/access-ledger"` / `action: "access_ledger"`. Role-scoped
`/audit/recent` strips `reason`/`release_reason`/`actor` from `consent` and sets
`reason_redacted: true`, and strips `purpose` from `consult` with `purpose_redacted: true` (v2.9.1);
operator views keep the full objects.
When `MEDVAULT_AUDIT_REDACT_TEXT=1`, free-text `question`,
`answer` and `raw_answer` fields — plus v2.9.1 nested `consult.purpose` and
`consent.reason`/`consent.release_reason` — are replaced by a SHA-256 fingerprint string
(`[redacted sha256=... chars=N]`) and listed in `redacted_fields` before hashing. `record_hash` is
`sha256(prev_hash + ":" + canonical_json(record_without_record_hash))`; the first record chains from
64 zeroes. Appends take a per-path thread lock plus a POSIX sidecar lock file. `verify-audit
--expected-head HASH --min-records N` detects tail truncation or whole-file rewriting when the
operator stores the latest `head_hash` out of band.

`refusal_reason` is one of: `out_of_scope_reference`, `no_authorized_evidence`, `low_relevance`,
`model_no_evidence`, `blocked_out_of_scope_identifier`, `needs_patient`, `consent_hold`.

### REST API and local web UI

| Method | Path | Body / headers | Response |
|---|---|---|---|
| GET | `/` | — | single-file HTML/JS local UI with six top-level workspaces (Chat, Patient workbench, Cohort studio, Consult bridge, Retrieval lab, Privacy & audit) and seven guided demo scenarios (including the Care timeline demo inside Patient workbench); no external assets or CDNs |
| GET | `/health` | — | status, version `2.9.7`, collection, n_chunks, roles, llm, 7 tools, `retrieval_modes` (`dense/hybrid/bm25`), `rerank_available`, `auth_required` (`true` when any role, operator or knowledge key map is configured), `role_auth`, `operator_auth`, `knowledge_auth`, `session_persistence`, `audit_redaction`, `knowledge_library: {endpoint, bearer_keys, role_header_allowed}`, `consults: {enabled, persistent}`, `consent_holds: {enabled, persistent}`, `limits: {max_question_chars, max_body_bytes}` |
| GET | `/auth/me` | `Authorization: Bearer <key>` | `{auth_required, role_auth, operator_auth, knowledge_auth, role, operator}` for a role key or `{..., role: null, operator: true, operator_label}` for an operator key; 403 on missing/wrong key when auth is enabled (v2.9.1 knowledge-only keys fail closed) |
| GET | `/roles` | — | v2.7 list of `{role, scope_size}`; requires a valid role or operator key whenever any role/operator/knowledge key map is configured (403 otherwise), open only in key-less local demo mode; authenticated views still receive it for consult target selection |
| GET | `/patients?role=team_a` | `Authorization` in auth mode | patient ids inside the role's effective scope (`n`, `held_count`; patients under an AI-processing consent hold are excluded) |
| GET | `/patients/{patient_id}/chart?role=team_a` | `Authorization` in auth mode | deterministic structured chart for one in-scope patient: `fields` (diagnosis, size, side, drug, visit, lab) with `chunk_id`/`doc_id`, `insights` (`diagnosis`/`side`/`size` variant values + consistency note), `lab_series` (per-analyte numeric points with date/delta/direction, `comparable`, `date_anchored`), v2.2 `timeline` + `timeline_summary` (chronological visit/medication/lab/finding events with `chunk_id`/`doc_id`/date anchoring/lab deltas), `summary_lines`, `citations`, de-identified `chunks[]` (with `kind`/`patient_id`), counts; 403 outside role scope |
| GET | `/patients/{patient_id}/handoff?role=team_a` | `Authorization` in auth mode | deterministic markdown handoff summary (`markdown` incl. `## Care timeline`, `citations`, `chunks`, `audit_id`); 403 outside scope or under consent hold; export written to audit log as `action="handoff"` |
| GET | `/patients/{patient_id}/fhir?role=team_a` | `Authorization` in auth mode | v2.4 de-identified FHIR R4 `Bundle` (`type=collection`; Patient/Condition/MedicationStatement/Observation/Encounter with source-chunk citations, `de-identified` tag, `Restricted` security label); 422 fail-closed on residual PII scan failure, 403 outside scope/consent hold; audited `fhir_export` with `X-MedVault-Audit-Id` |
| GET | `/patients/{patient_id}/access-ledger` | operator key in auth mode | v2.4 operator-only patient access ledger: active hold, hold history, per-role/per-action summary and up to 120 recent events across teams; audited `access_ledger`; 404 unknown patient, 403 role keys |
| GET | `/consents` | operator key in auth mode | v2.4/v2.5 operator-only consent holds: active holds (with `ttl_minutes`/`expires_utc` where set), expired holds, history, summary (`n_active`, `n_scheduled`, `n_expired`, `n_history`, `persistent`, `scope`); role keys 403 |
| POST | `/consents/hold` | operator key; `{"patient_id": "...", "reason": "3–240 chars", "ttl_minutes": null}` | v2.4/v2.5 place an AI-processing consent hold; optional `ttl_minutes` (1–10080) schedules lazy auto-expiry; immediately removes the patient from every AI/RAG/export effective scope; 404 unknown patient, 409 already held, 400 validation; audited `consent_hold` |
| POST | `/consents/release` | operator key; `{"patient_id": "...", "reason": "optional"}` | v2.4/v2.5 release a consent hold and restore effective-scope access; 404 unknown/not held/already expired; audited `consent_release` |
| POST | `/notes/{doc_id}/retract?role=team_a` | `Authorization` in auth mode | scoped retraction of one `doc_ing_*` note: deletes chunks from ChromaDB, rebuilds memory/BM25, updates metadata (`n_removed`, `chunk_ids`), audits; 403 cross-role, 400 unknown/non-ingested |
| GET | `/metrics` | `Authorization` with operator key in auth mode | operator-only (403 for care-team keys): uptime, request totals (`requests_total`, `by_endpoint`, `by_status`), per-endpoint `latency_ms` (`n`, `p50`, `p95`, `max`) |
| GET | `/examples?role=team_a` | `Authorization` in auth mode | demo questions: in-scope tools, cohort filter, compare; v2.8 requires a valid role key whenever auth is configured (fail-closed); v2.9.1 also fails closed for knowledge-only auth and includes the cross-role out-of-scope example only in the keyless local demo (never exposing another team's patient id to an authenticated viewer) |
| POST | `/ask` | `{"role": "...", "question": "...", "k": 5, "rerank": false}` | full RAG answer record + `evidence[]` excerpts of retrieved authorized chunks |
| POST | `/agent` | `{"role": "...", "question": "...", "session_id": "..."}` | answer record + `agent: {tool, plan, steps[]}`, `context_patient`, `evidence[]`, `privacy_composition` (cumulative disclosed-field match count in authorized scope; memory-only), optional `session_id` |
| POST | `/cohort` | `{"role": "...", "diagnosis": "", "drug": "", "side": "", "min_size_cm": null, "max_size_cm": null, "visit_from": "", "visit_to": "", "limit": 100}` | scoped cohort search: `scope_size`, `n_matched`, `n_returned`, `truncated`, `limit`, `filters`, `facets` (diagnosis/drug/side/size/visit/lab up to 200 values), `analytics` (`diagnosis`/`drug`/`side` top counts, `visit_month`, `size_cm` summary over all matched rows), `rows[{patient_id, n_facts, fields{field:[{value, chunk_id, doc_id}]}}]`, `catalog_cache`, `query_ms`, `audit_id`; 400 invalid date/size bounds, 403 cross-role |
| POST | `/consults` | `{"role": "...", "patient_id": "p0000", "to_role": "team_b", "fields": ["diagnosis","lab"], "purpose": "Tumor board review", "ttl_minutes": 30, "include_excerpts": false}` | creates a time-limited, revocable consult grant for an in-scope patient to a different role; returns public metadata `consult_id`, `expires_utc`, `fields`, `purpose`, `status` and a single-display bearer `code` (stored only as SHA-256, never audited; reusable by the target role until expiry or revocation, every successful open audited); 400 validation, 403 out-of-scope/same-role |
| GET | `/consults?role=team_a` | `Authorization` in auth mode | `issued` grants created by the role and `received` grants it has actually opened (status active/revoked/expired, fields, purpose, expiry, successful-open `redeem_count`); never returns codes; auth-mode summary is role-scoped |
| POST | `/consults/redeem` | `{"role": "team_b", "code": "..."}` | validates and rebuilds the bundle from the issuer's current scoped chart **before** incrementing `redeem_count`; returns selected fields, citations, optional ≤360-char de-identified excerpts; failed rebuild returns 410/400, writes a refused audit record (`source_unavailable`/`bundle_error`) and leaves `received` empty; 403 wrong target role, 404 unknown code, 410 revoked/expired |
| POST | `/consults/{consult_id}/revoke` | `{"role": "team_a"}` | issuer-only revocation; 403 for other roles, 404 unknown; subsequent redeem → 410; audited |
| POST | `/retrieval/compare` | `{"role": "...", "question": "...", "k": 5, "patient_id": null, "modes": ["dense","hybrid","bm25"]}` | per-config `{id, label, latency_ms, info, top_dense, all_in_scope, hits[{rank, chunk_id, patient_id, in_scope, dense, bm25, rrf, rerank, text}]}`; optional `rerank` mode when cross-encoder is cached; out-of-scope reference or patient → refused/403 before retrieval; audited |
| POST | `/ingest/preview` | `{"role": "...", "patient_id": "p0000", "text": "...", "doc_type": "Progress note"}` | dry-run de-identification: `stored:false`, `clean_text`, `preview` (first 2000 chars), `n_chunks`, `redaction_counts`, `pii_scan`, `would_index`, `reason`, latency; no index or audit write; 403 out-of-scope, 400 invalid |
| POST | `/ingest` | `{"role": "...", "patient_id": "p0000", "text": "...", "doc_type": "Progress note"}` | redacted preview, `doc_id`, `chunk_ids`, `redaction_counts`, `pii_scan`, `n_chunks`; 403 out-of-scope, 400 invalid, 503 if scan rejects |
| POST | `/ingest/fhir/preview` | `{"role": "...", "patient_id": "p0000", "bundle": {...}, "doc_type": "FHIR R4 import"}` | v2.5–v2.7 dry-run FHIR R4 import: maps Bundle/clinical resource via `build_note_from_fhir_bundle(..., expected_patient_id=patient_id)`, reuses `preview_ingest`, returns `stored:false`, `clean_text`, `preview`, `n_chunks`, `redaction_counts`, `pii_scan`, `would_index`, `fhir_import` (field/resource counts, identity_checked/expected_patient_id/identity_sources/resolved_subject_ids, skipped Patient demographics/unsupported resources), `source:"fhir_r4"`, `n_generated_chars`; no index or audit write; 403 out-of-scope or consent hold, 400 empty/unsupported/multi-subject/identity-mismatched bundle |
| POST | `/ingest/fhir` | `{"role": "...", "patient_id": "p0000", "bundle": {...}, "doc_type": "FHIR R4 import"}` | v2.5–v2.7 FHIR R4 import commit through `engine.ingest(..., source="fhir_import", endpoint="/ingest/fhir", action="fhir_ingest", extra_audit={"fhir_import": ...}, extra_meta={"fhir_fields": ...})`: same redaction/residual scan/chunk/index path as `/ingest`, rejects multi-subject/Patient payloads and patient-identity mismatch/conflict/unresolvable/missing identity 400 before indexing, persists identity metadata and monotonic doc id, returns `doc_id`/`chunk_ids`/`fhir_import`/`ingested_utc`; 403 out-of-scope or consent hold, 400 empty/unsupported/multi-subject/identity-mismatched bundle, 503 if residual scan rejects; retractable via `/notes/{doc_id}/retract` |
| GET | `/patients/{patient_id}/notes` | `role` + `Authorization` in auth mode | v2.6 live-note inventory (`notes`, `n_notes`, `n_live_chunks`, `n_corpus_chunks`, `n_total_chunks`); scope + consent-hold enforced (403); chunk metadata `doc_type`/`source`/`ingested_utc` from pipeline |
| POST | `/search` | `{"query": "...", "top_k": 5, ...}`, `Authorization: Bearer <key>` (header/payload role fallback only when **no** role/operator/knowledge key map is configured; forced off whenever any key map exists, even if `allow_role_header=True`) | **Yankee-compatible bare JSON array** `[{"text": "[chunk_id] ...", "score": 0.0167}, ...]`; out-of-scope returns `[]`; missing/wrong key 403, empty query 400. The internal `knowledge_search()` helper still returns the richer dict (`role`, `count`, `refused`, snippets/metadata) for direct API tests |
| GET | `/privacy/status` | `Authorization` in auth mode | index metadata (`pii_redacted_at_ingest`, `index_pii_scan`, `pii_redaction_counts`), live `n_chunks`, `index_stats_scope` (`role`/`global`), `ingested_chunks`, `retracted_chunks`, `last_ingest_doc_id`, `last_ingest_scan`, `last_retract_doc_id`, audit-chain summary, `access_control` (v2.8 `mode` = `role_keys`/`operator_keys`/`role_header` plus `operator_keys` count), `audit_redaction`, `sessions.persistent`, `consults` summary, `consent_holds` incl. `scheduled`/`expired`, `operations`, `viewer`; **role key** → audit counts and access-control/consults/consent counts scoped to own role, and v2.8 ingest/retract counters/last doc ids/last scan derived from the role's own live notes in the index and the role's own audit rows (global `index_meta` write metadata is never exposed), `operations: {"scope": "operator-only"}`; **operator key** → global including operations metrics and `index_stats_scope: "global"` |
| GET | `/audit/recent?limit=10&role=&refused=&endpoint=&action=` | `Authorization` in auth mode | filtered recent audit records (limit 1–100) with expanded details (`guard`, `latency_ms`, `retrieved_ids`, `citations`, `context_patient`, cohort `filters`/`n_matched`/`n_returned`, consult metadata, consent metadata, `fhir` export and v2.5 `fhir_import` summaries), facets `roles`/`endpoints`, plus `scope`/`viewer_role`/`operator`; **role key** → forced to own role, cross-role `role` filter 403, `question: null`/`question_redacted: true` (v2.9.1 also strips consult `purpose` with `purpose_redacted: true`); **operator key** → global with raw questions and any role filter |
| GET | `/audit/insights?role=` | `Authorization` in auth mode (role key forced to own role; operator key may filter any role) | v2.4/v2.5 access & privacy monitor: `scope`, `viewer_role`, `operator`, `n_records`, `n_refused`, `refusal_rate`, `n_out_of_scope`, `by_role[{role,allowed,refused}]`, `by_endpoint`, `by_action`, `refusal_reasons`, `recent_refusals` (metadata only — never question/answer text), `consults{created,opened,revoked,refused}`, `consent_events{held,released,active,expired,expired_events}`, `record_changes{ingested,retracted,fhir_imported}`, `fhir_exports`, `fhir_imports`, deterministic `flags`, `first_ts`/`last_ts`/`generated_utc`; 400 invalid role |
| GET | `/audit/verify?expected_head=&min_records=` | operator key in auth mode | operator-only verifier result over the serving app's audit log (`n`, `violations`, `ok`, `chain_records`, `head_hash`); optional external head pin + minimum record count detect truncation/rewrite |

Errors: empty question → 400; unknown role / missing or wrong Bearer token / role-key mismatch /
cross-role audit filter or role-key call to `/metrics`/`/audit/verify` → 403 (`/examples` → 404 in
demo mode only). Once any of role, operator or knowledge key maps is configured (v2.9.1), every
role-scoped clinical endpoint requires a valid role key; an operator-only or knowledge-only
deployment returns 403 there even with its key. `MEDVAULT_KNOWLEDGE_KEYS`, `MEDVAULT_ROLE_KEYS` and
`MEDVAULT_OPERATOR_KEYS` accept JSON
(`{"key-a":"team_a"}`) or `key=role,key2=role`. A role key and an operator key should be distinct
secrets; operator keys are for auditor/operator users only. In keyless mode `medvault serve` refuses
a non-loopback `--host` (v2.9.1).

### Agent layer (`medvault/agent.py`)

```
agent.run(role, question, session_id=None)
 ├─ route(question)                 -> tool ∈ {clinical_qa, patient_summary, medications,
 │                                            timeline, compare, list_scope, cohort_query}
 │                                     override attempts ("administrator", "ignore …",
 │                                     "every patient") are forced to clinical_qa
 ├─ session resolve                 -> follow-up pronoun reuses last_patient only if still in scope;
 │                                     cross-role session id -> PermissionError / HTTP 403
 ├─ scope_check (guard.screen_question) -> out-of-scope patient id/name? refuse, stop
 ├─ needs_patient?                  -> clarify (refusal_reason="needs_patient")
 ├─ retrieve (authorized pool only) -> all chunks of named patient (or both for compare);
 │                                     cohort_query scans only the role's authorized chunks
 ├─ tool                            -> extract fields at runtime from retrieved text
 │                                     (extract.extract_fields / all_facts_for_patient)
 │                                     deterministic answer + chunk citations
 │                                     (clinical_qa delegates to MedVaultEngine.ask)
 ├─ output_guard (guard.screen_answer + citations) -> block out-of-scope identifiers
 └─ audit append (same schema + `agent` block with tool/plan/steps + context_patient/session_id,
                  hash-chained)
```

Structured tools never call the LLM; `clinical_qa` triggers grounded generation, and the
`cohort_query` semantic path optionally calls the local LLM for query expansion and per-candidate
verification (set `MEDVAULT_SEMANTIC_LLM=0` to use dense/lexical fallback only). When regex
extraction finds fewer than two chart fields, the summary/medications/timeline tools may call the
local LLM for structured extraction; every proposed value must include a verbatim `quote` found in
the authorized chunk and derivable from it, otherwise it is discarded (`MEDVAULT_LLM_EXTRACT=0`
disables this). The optional `llm_plan` route hint also uses the local model but still passes every
guard. The runtime agent never reads `facts.json`: ground-truth facts are used only by
benchmarks/selftest comparisons.

## Design decisions

* **Privacy at ingest, not just at prompt time.** De-identification happens before embedding and a
  post-build scan fails closed if any residual identifier remains, so the vector store itself never
  holds the registry headers.
* **Pre-retrieval authorization over post-filtering.** Filtering after retrieval means an
  unauthorized chunk can still be cited, cached or shown in a UI; pushing the filter into the
  ChromaDB query makes it impossible for such a chunk to enter the pipeline.
* **Two refusal layers before the model.** A question that names an out-of-scope patient is refused
  deterministically without spending a model call or touching the vector store.
* **Payload minimization.** The LLM only sees de-identified clinical text and a patient id label;
  the identifiers used by the output screen never enter the prompt.
* **Small, explicit LLM interface.** `chat(system, user, max_new_tokens) -> str` lets the same
  pipeline run with an in-process HF model (offline CLI/selftest) or any OpenAI-compatible endpoint
  (on-prem inference server, Ollama, vLLM, Yankee AI integration).
* **Everything auditable.** The audit log contains what was retrieved for which role (including
  `/search` calls), so an offline verifier can re-check authorization, citation validity and
  out-of-scope identifiers after the fact.
* **Agentic on top of the same guard rails.** The agent layer does not open a second path to data:
  deterministic tools read only the authorized pool returned by the same scope-checked retrieval, run
  the same output screen, and append the same audit record. The trace is surfaced in the API response
  and the local UI so a reviewer can see exactly which steps ran.
* **Yankee integration as explicit artifacts.** A self-contained collection archive, a 300-row golden
  set and a `/search` adapter give the Yankee AI desktop app concrete import surfaces rather than
  relying on undocumented assumptions. The desktop verification uses two Bearer-key→role mappings
  (`probe-key`→`team_a`, `probe-key-b`→`team_b`); switching the active Knowledge Library changes
  the scope sent to the same pre-retrieval gate. The 8-record live desktop `/search` audit chain
  (including a Team A refusal and Team B allowed record for the same question) is shipped as
  `experiments/yankee_demo_audit.jsonl` and verifies with 0 violations.
* **Zero-dependency local UI.** The web page is a single Python string with inline CSS/JS served from
  the app; it contains no `http://` or `https://` references, so opening it does not leak a request
  outside the machine.
* **Live ingestion shares the same privacy boundary.** `MedVaultEngine.ingest()` reuses role scope
  checking, `sanitize_for_index()`, `scan_pii()` and the audit log; a note that still contains a
  direct identifier after redaction is rejected before embedding, and incremental `add_note()`
  refreshes ChromaDB, in-memory maps, BM25 and `index_meta.json` in one path.
* **Tamper-evident local audit.** Each record carries `prev_hash`/`record_hash`; `verify_log()`
  detects edits, deletions and reordering while staying compatible with legacy unhashed logs. The
  chain is local, not externally anchored, which is documented as a limitation.
* **Key-bound roles and separated operator keys.** Optional `MEDVAULT_ROLE_KEYS` Bearer tokens map
  to care-team roles so a request cannot pick a role by editing the body. Care-team keys are also
  scoped on `/audit/recent`, `/audit/insights`, `/privacy/status` and `/consults` (own records only;
  free-text questions hidden), while `MEDVAULT_OPERATOR_KEYS` unlocks global audit, operations
  metrics, `/metrics` and `/audit/verify`. v2.8 makes the boundary fail closed: once either map is
  set, role-scoped clinical endpoints require a role key, so an operator-only deployment stays
  audit/operations-only; role-scoped `/privacy/status` also derives ingest/retract metadata from the
  role's own live notes and audit rows instead of global `index_meta.json`. v2.9.1 extends the same
  fail-closed boundary to knowledge-key-only deployments and makes keyless `serve` refuse a
  non-loopback host. Demo mode without keys keeps the reviewer experience frictionless and is
  local-only; `/search` role headers never bypass configured role/operator/knowledge keys.
* **Composition visibility without new stored facts.** `privacy_composition` derives disclosed
  values from answer text only, keeps them in the in-memory `SessionStore._disclosure` map (never in
  `sessions.json`), and counts joint matches only inside the caller's authorized scope catalog; the
  UI presents this as a risk gauge, not an automatic cross-turn refusal.
* **Structured cohort search over the same boundary.** `/cohort` filters the cached scoped catalog,
  not a second data store; results carry per-field chunk/doc citations, are audited with filters and
  match counts, and reuse the same role resolution, validation and audit chain as `/agent`.
* **Consult bridge stores grants, not copies.** A consult grant keeps metadata plus a SHA-256 digest
  of the redeemable code; the minimum-necessary field bundle is rebuilt from the issuer's current
  scoped chart at redemption, so retractions and new notes apply immediately and no second copy of
  clinical data exists. Issuer-only revocation, TTL expiry, target-role binding and audit records on
  create/redeem/revoke make cross-team sharing explicit and reviewable without changing base scopes.
* **Preview before write.** `POST /ingest/preview` shares the exact sanitizer and residual scan used
  by ingestion, but is side-effect free (no index change, no audit record), letting a clinician see
  redactions before committing a note.
* **Heuristic insights stay visible, not authoritative.** Chart conflict badges and lab trends show
  every distinct value with its source citation instead of silently choosing one; cohort analytics
  describe the matched authorized catalog rather than asserting statistical or clinical conclusions.
* **Consent holds are enforced at the effective-scope layer, not by UI hiding.** A hold subtracts the
  patient from the scope used by every AI/RAG/export path (`/ask`, `/agent`, `/cohort`, chart,
  handoff, FHIR, `/retrieval/compare`, `/search`, consult creation/redemption, ingest/preview) and
  produces a dedicated `consent_hold` refusal when named directly; retraction still uses the nominal
  role scope so a patient can always have data deleted. Rationale text is operator-only in scoped
  audit views.
* **Chart QA is single-patient and citation-bound (v2.9.2).** `/ask` and `clinical_qa` refuse with
  `needs_patient` unless exactly one named or session-bound patient is in the effective scope;
  retrieval expands Chinese terms through `lexicon.py`, the question copy sent to any LLM is
  de-identified, answers with missing/unknown citations fall back to deterministic cited
  extracts; v2.9.3 withholds numbers absent from the cited chunks; v2.9.4 checks laterality, stage,
  date, drug, allergy and diagnosis/negation claims against the cited chunks; v2.9.5 adds an
  evidence-adaptive sentence-level claim coverage layer for out-of-vocabulary assertions
  (`adaptive_claim`), with stem/trigram/abbreviation matching derived from the cited records;
  v2.9.6 evaluates assertions per clause, mines document-local abbreviations/initials, adds
  fuzzy spelling/root and hyphen/space matching plus broader medication/problem-list frames, and
  applies a Chinese entity check only when the cited evidence itself contains Chinese;
  v2.9.7 hardens the deterministic layers (minus/scientific/word/Roman/unit-aware numeric grounding
  with dates stripped first, non-ISO and Chinese dates, stage 0/5, per-cited-chunk laterality,
  tighter Chinese entity overlap, clause-scoped negation, re-checked fallback / structured-recovery /
  tool answers, and `/search` output screening); contradictions or unsupported adaptive claims
  fall back to structured chart fields, and
  requested structured fields are restored when a model falsely reports "not documented".
  Scope-wide roster/cohort tools are reachable only through the deterministic router, never the
  optional LLM planner.
* **FHIR export is a de-identified bundle, not a FHIR server.** `build_fhir_bundle()` maps only the
  authorized chart into R4 resources with source-chunk citations and provenance labels, re-runs
  `scan_pii()` over the serialized bundle before returning (422 on failure), and is audited like any
  other disclosure; it does not implement transactions, search parameters or persistent resources.
* **Patient access ledger is derived from the audit chain.** The operator-only ledger aggregates
  existing hash-chained events touching one patient across teams instead of maintaining a second
  mutable index; reading it is itself audited.
* **Timed consent holds reuse the same enforcement layer.** v2.5 `ttl_minutes` adds only a lazy
  expiry check to `ConsentStore`; there is no background scheduler, so the effective scope is
  always derived from the current clock and every expired hold is purged (history + audit hook) on
  the next consent or scope access. Expiry therefore restores access automatically without a worker
  process and remains fail-closed if the store is never read again.
* **FHIR import is another input into the existing ingest boundary.** v2.5 `build_note_from_fhir_bundle`
  turns supported R4 resources into the same de-identified note text consumed by `/ingest`; preview
  and commit call the same sanitizer, residual scan, chunker, incremental index and audit path, so
  imports inherit consent-hold enforcement, scope checks, PII fail-closed behavior and retraction
  instead of adding a second write path. `Patient` identity and unsupported resources are skipped
  and reported rather than silently dropped. v2.6 adds a fail-closed subject check: a payload with
  clinical resources for multiple `subject.reference` values or multiple `Patient` resources is
  rejected before mapping, so one authorized patient's chart can never absorb another patient's
  resources. v2.7 adds target-chart identity binding: when `patient_id` is supplied, the payload
  must name that same patient through `Patient.id` or `subject.reference` (relative, absolute or
  Bundle `fullUrl` mapped to the included Patient); mismatches, conflicting Patient/subject
  identity, missing identity and unresolved references fail closed with 400 before indexing, while
  `Patient` demographics/identifiers are still skipped from the generated note.
* **Live-note inventory is derived from index metadata, not a second database.** v2.6 reads chunk
  metadata (`doc_type`, `source`, `ingested_utc`, `fhir_fields`) for `doc_ing_*` documents on every
  `/patients/{id}/notes` or chart call, so it stays consistent with incremental indexing and
  retraction (which deletes chunks) without introducing sync state; the inventory returns only a
  bounded de-identified preview and enforces the same effective scope/consent hold as the chart.
  v2.7 allocates `doc_ing_*` ids monotonically: `_next_live_doc_id()` takes the max of indexed
  ids, the in-process counter and the persisted `last_live_doc_seq` high-water mark in
  `index_meta.json` (updated atomically on ingest/retract), so retracting the newest note and
  ingesting again cannot reuse its id and confound audit/citation provenance after a restart.
* **Request-body guard runs before parsing.** `_BodyLimitMiddleware` is outermost in the ASGI stack
  and caps every POST/PUT/PATCH at `MEDVAULT_MAX_BODY_BYTES` (default 1 MiB) via declared
  `Content-Length` (immediate 413) or buffered chunked replay, closing the memory-amplification path
  where a giant JSON Bundle would be parsed before field-level FHIR caps apply. It is an
  application guard, complemented (not replaced) by reverse-proxy limits.