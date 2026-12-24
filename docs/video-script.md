# Demo video — final script and production record

**Status:** legacy recording produced at v1.7; **not yet re-recorded for v1.8–v2.9.7 UI, auth,
audit and product additions**
(six top-level workspaces and seven guided demo scenarios incl. Cohort studio, Consult bridge and
the Care timeline demo,
composition disclosure gauge, chart conflict insights and lab trends, chart JSON export,
dry-run ingest preview, cohort analytics, access & privacy monitor + audit report download,
request-ops bars and latency sparkline, handoff export, note retraction, persistent sessions,
audit anchoring, operator console with consent holds + optional TTL auto-expiry, patient access
ledger, de-identified FHIR R4 export, FHIR R4 Bundle import preview/commit with multi-patient
rejection and target-patient identity binding, live-note inventory with per-document retraction
and monotonic document ids, 1 MiB request-body cap, auth-mode Sign out / switch key, operator-only
fail-closed clinical endpoints and role-scoped privacy-status metadata isolation). File:
`MedVault_Demo.mp4` (submission root). See `README.md` Release v2.9.7 for the current feature set;
the recording refresh remains a pending deliverable and will be recorded last.
Test counts quoted below (72) are the numbers stated **at recording time (v1.7)** and are kept as a
record of the legacy narration; the current deterministic suite is **176 passed** (v2.9.7).

| Property | Value |
|---|---|
| Duration | **9:13.6** (553.6 s; limit 10:00) |
| Picture | 1920×1080, 25 fps, H.264, 8-bit 4:2:0 |
| Audio | AAC stereo, 48 kHz, English narration (Windows SAPI `Microsoft Zira Desktop`) |
| File size | 18,728,986 bytes (18.7 MB) |
| SHA-256 | `2b107db160f598ff8c3b1cd02893788f8234315ae31e471173c0018c7ae8fdc8` |
| Format | Narrated slide walkthrough in two signposted parts, with five actual Yankee AI desktop capture stills embedded in Part 2 |
| Data shown | Synthetic corpus only; no real patient data, no credentials |

Production note: this is a composed narrated presentation, not a continuous live-action screen recording. The
five Part 2 capture frames (`Developer Evaluation`, `Knowledge Library`, the real Qwen chat answer, the
Team A out-of-scope refusal, and the Team B allowed answer) are stills captured from the verified Yankee AI
desktop session (build v1.0.2) against the A100 MedVault API and Ollama over SSH loopback tunnels. The
topology is stated explicitly in the video; it is not a single-laptop offline claim.

## Timeline

### Part 1 — ChromaDB architecture and vector-DB optimisation (0:00–4:00)

| Start–end | Scene | Visual | Narration / points |
|---|---|---|---|
| 0:00–0:24 | Title | `MedVault` title card | What MedVault is; two-part agenda; all data synthetic. |
| 0:24–1:03 | Design principles | What the demo covers: 300 patients / 1500 notes / 1800 chunks; six care-team scopes | Three principles: de-identify before embedding or storing; authorization inside the Chroma query, not only in a prompt; deterministic question/output guards, citation checks and hash-chained audit. |
| 1:03–1:44 | Architecture | Ingest/index and query/guard flow diagram | Sanitise headers and registry PII → fail-closed full-index scan → embed → ChromaDB; role scope becomes a `where` pre-filter so out-of-scope chunks are never candidates; local LLM answer is checked and audited. |
| 1:44–2:21 | ChromaDB schema and latency | Collection `medvault_v2`; query snippet with `where: patient_id ∈ scope`; p50 bars 11.1 / 13.7 / 19.8 ms | 1800 chunks, bge-small-en-v1.5, 384-d, cosine HNSW M=32 / ef=128; metadata and chunk id; pre-filter latency stays nearly flat for 1, 50 and 300 patients (≈11 / 14 / 20 ms). |
| 2:21–3:27 | Retrieval benchmarks | Deployed-path table (dense vs hybrid vs rerank); HNSW sweep card | Dense default: Hit@1 0.670, R@1 0.350, nDCG@5 0.778 vs hybrid Hit@1 0.500, R@1 0.250. Cross-encoder: R@2 0.618→0.732, nDCG@5 0.778→0.788, ≈45% latency cost, Hit@1 slightly lower — opt-in. Large-pool/long-note study: structure-aware chunking + hybrid nDCG@10 0.295 (dense 0.255). HNSW ANN Recall@10 0.863; M=64 reaches 0.885 — no large tuning win claimed. |
| 3:27–4:00 | Verification | Six evidence cards | 72 deterministic unit tests (recorded at v1.7; 176 passed at v2.9.7); verify-index 1800 texts / 0 residual PII hits; 19/19 generalization checks; 13/13 scale checks at 50/300 patients; 0 audit violations over the 26-record chain sample; 300 golden rows and 1500 files / 1800 chunks in the Yankee collection archive. |

### Part 2 — Working workflow in Yankee AI desktop (4:00–9:14)

| Start–end | Scene | Visual | Narration / points |
|---|---|---|---|
| 4:00–4:34 | Topology and boundary | Windows UI ↔ A100 compute diagram; honest topology boundary box | Yankee AI desktop v1.0.2 UI on Windows; MedVault FastAPI `127.0.0.1:8768` and Ollama `qwen2.5:3b` on A100 GPU 1 via SSH loopback tunnels (18081→8768, 11434→11436); controlled on-premises-style split, no external cloud, not single-laptop offline. |
| 4:34–5:18 | Import, golden remap, setup | Four cards: collection import, golden remap, de-identified queries, evaluator bug | Toast: 1500 files / 1800 vector chunks; display name `MedVault Clinical (bge-small, v1.5)`; 300/300 golden rows mapped (`mapped_medvault_ids=1800`, `missing=0`); queries rewritten to remove patient IDs; Yankee v1.0.2 evaluator collection-id bug worked around with an evaluator-only bare-name copy. |
| 5:18–5:46 | Developer Evaluation capture | Actual desktop screenshot of evaluation history | Golden set `MedVault Clinical Golden v2`, 300 items, top K = 10: Recall@10 0.987, nDCG@10 0.724, Hit@1 0.473, MRR@10 0.640, median found rank 2. |
| 5:46–6:15 | Active Knowledge Library capture | Actual desktop screenshot of active `MedVault Clinical (A100)` library | `POST /search` returns a bare JSON array of `{text, score}` objects with `[chunk_id]` prefixes; `[]` when refused; HTTP 403 without a valid Bearer key. |
| 6:15–7:02 | Real desktop Q&A capture | Actual desktop screenshot of question, answer, citation chips and Sources card | Question about diagnosis and treatment plan for `p0022`; local Qwen2.5 3B answers stage II breast carcinoma with left involvement and empagliflozin, citing [1]–[3]; Sources card shows five chunks; A100 audit log records `team_a`, `scope_size=50`, de-identified p0022 chunks. |
| 7:02–7:43 | Role-scope refusal capture | Actual desktop screenshot: Team A asks for `p0050`, answer has no Sources card or citation chips | Two Knowledge Library entries backed by two role-scoped keys; Team A active; `p0050` belongs to Team B; MedVault refuses before retrieval; audit `ede3a4bae5a4`: `role=team_a`, `retrieved=[]`, `refused=true`, `reason=out_of_scope_reference[p0050]`; deterministic API-boundary enforcement, not model caution. |
| 7:43–8:21 | Role-scope allow capture | Actual desktop screenshot: same chat switched to Team B, Diagnosis/Treatment with chips [1]/[2] and Sources `5 chunks` | Team B active; same question and prompt; MedVault returns 5 authorized `p0050` chunks; audit `1dd0bf6b7b21`: `role=team_b`, `retrieved=5 chunks`, `refused=false`, hash-linked to the refusal; same model, only role scope changed. |
| 8:21–9:00 | Honest scope | Verified vs limits panels | Verified: import, remap, real answer, role-scope refusal vs allow, audit record, 72 tests (recorded at v1.7; 176 at v2.9.7), `/search` contract. Limits: synthetic-only; no third-party system measurement or generic-vulnerability claim; cross-turn composition not solved; extraction is rule/regex with quote-verified fallback, not clinical NLP; static bearer keys; tamper-evident but unanchored audit chain; split topology. |
| 9:00–9:14 | Close | Reproducibility checklist | Code + prebuilt index, synthetic corpus, collection archives and golden sets, writeup and demo video are in the bundle. |

## Actual narration text

> Hi. This is MedVault, a privacy-first local clinical knowledge assistant for the Healthcare and Life Sciences track. The video has two parts: first, the ChromaDB architecture and optimisation choices; second, the working workflow in Yankee AI. All data shown here is synthetic.
>
> Hospitals need useful answers over their own clinical notes without shipping records to a cloud API. MedVault is built around three principles. First, de-identify before anything is embedded or stored in ChromaDB. Second, put role authorization inside the vector query, not only in a prompt. Third, add deterministic question and output guards, citation checks, and a hash-chained audit log. The shipped corpus is synthetic: 300 patients, 1500 notes, and 1800 chunks.
>
> Here is the data flow. Notes are sanitised by removing identifier headers and replacing registry identifiers before embedding. A full-index privacy scan fails the build on any residual identifier. Each chunk carries patient id, document id, chunk index and Yankee grouping keys. At query time, the role's scope is pushed into ChromaDB as a where filter, so out-of-scope chunks are never candidates. Retrieved de-identified snippets go to a local model, and the answer is checked for identifiers and citations, then recorded in the audit log.
>
> The shipped collection is medvault v2: 1800 chunks embedded with B G E small en v1.5 at 384 dimensions, using cosine H N S W with M 32 and search ef 128. Authorization is the metadata pre-filter: patient id in the caller's scope. Because that filter runs inside ChromaDB, median query latency stays flat as the scope grows: about 11 milliseconds for one patient, 14 for fifty, and 20 milliseconds for all three hundred.
>
> We report two retrieval studies, not just one win. On the deployed short-pool path, dense retrieval is the default: Hit at 1 is 0.670, recall at 1 is 0.350, and n D C G at 5 is 0.778, better than hybrid B M 25 fusion, which drops Hit at 1 to 0.500. Cross-encoder reranking raises recall at 2 from 0.618 to 0.732 and n D C G at 5 slightly to 0.788, but adds about 45 percent latency and lowers Hit at 1 a little, so it stays opt-in. On a separate large-pool, long-note study, structure-aware chunking plus hybrid gives the best n D C G at 10 of 0.295, so hybrid remains available. H N S W recall at 10 is 0.863 against exact cosine at 1800 chunks; we publish the sweep rather than claiming a large tuning win.
>
> The bundle is reproducible. The deterministic unit suite passes 72 tests (note: transcript of the legacy v1.7 recording; the current v2.9.7 suite is 176 passed). Verify-index scans 1800 stored texts and finds zero residual identifiers. Saved evaluations report 19 of 19 generalization checks and 13 of 13 scale checks at 50 and 300 patients. The saved benchmark, selftest, audit sample, collection archives and a 300-row golden set are all included.
>
> Part two shows the working integration in Yankee AI desktop app build 1.0.2. To be precise about the topology: the Yankee U I runs on a Windows laptop, and two S S H loopback tunnels connect it to an A100 host running the MedVault FastAPI server and Ollama with qwen 2.5 3 B. This is a controlled on-premises-style split with no external cloud service; it is not a claim that the whole stack runs on one laptop with networking off.
>
> First, we imported the MedVault v2 collection archive into Yankee. The app confirmed 1500 files and 1800 vector chunks. Yankee regenerates file and chunk I Ds on import, so our remap script resolves the collection through the app database and maps each golden row back through the preserved MedVault chunk I D: 300 of 300 rows mapped. We imported the de-identified-query version, where patient I Ds are replaced by content-matching questions. Yankee 1.0.2's evaluator drops the collection I D, so we used an evaluator-only bare-name Chroma copy as a workaround.
>
> With the remapped golden set loaded in Developer Evaluation at top K 10, Yankee reports Recall at 10 of 0.987, n D C G at 10 of 0.724, Hit at 1 of 0.473, M R R at 10 of 0.640, and median found rank 2. These are retrieval metrics on the 300 synthetic golden items.
>
> For chat, the active Knowledge Library is MedVault Clinical A100, pointed at the MedVault P O S T search A P I. Yankee expects a bare J S O N array of text and score objects; our server returns exactly that, with chunk I D prefixes, and returns an empty array for refused out-of-scope requests. Missing or wrong bearer keys still receive H T T P 403.
>
> Here is the actual desktop exchange. We ask: what diagnosis and treatment plan are recorded for patient p 0 0 2 2? Yankee sends a role-scoped search to MedVault. The answer from local qwen 2.5 3 B says stage two breast carcinoma with left involvement, and treatment includes empagliflozin, with citation chips one to three. The Sources card shows MedVault Clinical A100 with five chunks. On the A100 audit log, the request is recorded as team A with scope size 50, retrieving the de-identified p 0 0 2 2 chunks, including the discharge summary, progress note, and care plan chunks.
>
> To test role scope in the desktop app, we configure two Knowledge Library entries backed by two role-scoped keys. With Team A active, we ask for patient p 0 0 5 0, who belongs to Team B. MedVault refuses before retrieval: the audit log records role team A, retrieved empty, refused true, reason out of scope reference p 0 0 5 0. Yankee receives no chunks, so the answer has no Sources card and no citation chips. This is deterministic enforcement at the API boundary, not the language model choosing to be careful.
>
> Next we switch the active library to Team B and ask the exact same p 0 0 5 0 question in the same chat. MedVault now returns five authorized chunks. Local qwen 2.5 3 B answers with diagnosis and treatment plan, citation chips one and two, and a Sources card showing five chunks. The audit log records role team B with five retrieved p 0 0 5 0 chunks, hash-linked to the previous refusal. Same model, same question and same prompt; only the role scope changed.
>
> What does this establish, and what not? MedVault enforces per-request role scope, de-identification, identifier screening and an audit chain on synthetic data. It does not claim that any third-party system is unsafe, and it does not solve cross-turn composition: accumulating several authorized answers can still narrow a candidate's identity, a documented limitation. Extraction is rule-based with a quote-verified fallback, not general clinical N L P; keys are static bearer tokens; the hash chain is not externally anchored.
>
> All code, the prebuilt Chroma index, synthetic data, collection archives, golden sets and the writeup are included for reproducibility. Thank you.

## Submission use

* Upload `MedVault_Demo.mp4` as the public YouTube video (≤ 10 min) and place the link in the Kaggle Writeup media gallery.
* Keep the duration and two-part structure as recorded; do not add a live-offline claim to the caption — the video states the split topology explicitly.