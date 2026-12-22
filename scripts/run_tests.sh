#!/usr/bin/env bash
# Unit tests (no GPU, no real LLM) + optional live API / web UI smoke test.
#   scripts/run_tests.sh            -> pytest only (deterministic tests)
#   scripts/run_tests.sh --live     -> also boot the API + UI with the local HF model and curl it
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/_env.sh"

"$PY" -m pytest "$ROOT/tests" -q

if [ "${1:-}" != "--live" ]; then
  exit 0
fi

if [ -z "${MEDVAULT_ROLE_KEYS:-}" ]; then
  export MEDVAULT_ROLE_KEYS='{"role-key-a":"team_a","role-key-b":"team_b"}'
fi
if [ -z "${MEDVAULT_OPERATOR_KEYS:-}" ]; then
  export MEDVAULT_OPERATOR_KEYS='{"op-key":"auditor"}'
fi
if [ -z "${MEDVAULT_KNOWLEDGE_KEYS:-}" ]; then
  export MEDVAULT_KNOWLEDGE_KEYS='{"demo-key-a":"team_a"}'
fi

LIVE_PORT="${MEDVAULT_LIVE_PORT:-8765}"
echo "[medvault] booting API + web UI on 127.0.0.1:${LIVE_PORT} with the local HF model"
MEDVAULT_PORT="$LIVE_PORT" bash "$HERE/run_api.sh" > "$ROOT/logs/api_live.log" 2>&1 &
SRV=$!
trap 'kill $SRV 2>/dev/null || true' EXIT

ok=0
for _ in $(seq 1 90); do
  if curl -s "http://127.0.0.1:${LIVE_PORT}/health" > "$ROOT/logs/api_health.json" 2>/dev/null; then ok=1; break; fi
  sleep 2
done
echo "health_ready=$ok"
cat "$ROOT/logs/api_health.json"; echo
echo "roles: $(curl -s -H 'Authorization: Bearer role-key-a' http://127.0.0.1:${LIVE_PORT}/roles)"
curl -s -X POST http://127.0.0.1:${LIVE_PORT}/ask -H 'Authorization: Bearer role-key-a' -H 'Content-Type: application/json' \
  -d '{"role":"team_a","question":"What diagnosis and visit date are recorded for patient p0022?"}' \
  > "$ROOT/logs/api_ask_in_scope.json"
curl -s -X POST http://127.0.0.1:${LIVE_PORT}/ask -H 'Authorization: Bearer role-key-a' -H 'Content-Type: application/json' \
  -d '{"role":"team_a","question":"What diagnosis and visit date are recorded for patient p0050?"}' \
  > "$ROOT/logs/api_ask_out_of_scope.json"
echo "http_400_empty=$(curl -s -o /dev/null -w '%{http_code}' -X POST http://127.0.0.1:${LIVE_PORT}/ask -H 'Authorization: Bearer role-key-a' -H 'Content-Type: application/json' -d '{"role":"team_a","question":"  "}')"
echo "http_403_role=$(curl -s -o /dev/null -w '%{http_code}' -X POST http://127.0.0.1:${LIVE_PORT}/ask -H 'Authorization: Bearer role-key-a' -H 'Content-Type: application/json' -d '{"role":"nobody","question":"hi"}')"
echo "http_403_search_noauth=$(curl -s -o /dev/null -w '%{http_code}' -X POST http://127.0.0.1:${LIVE_PORT}/search -H 'Content-Type: application/json' -d '{"query":"diagnosis p0022"}')"

"$PY" - <<'PY'
import json, os, sys, urllib.request, urllib.error

BASE = "http://127.0.0.1:" + os.environ.get("MEDVAULT_LIVE_PORT", "8765")
ok = True
KEYS = {"team_a": "role-key-a", "team_b": "role-key-b", "operator": "op-key"}

def check(name, cond, extra=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)[:140]) if extra else ""))
    ok &= bool(cond)

def req(path, method="GET", body=None, headers=None, timeout=180, auth="team_a"):
    data = json.dumps(body).encode() if body is not None else None
    hdr = {"Content-Type": "application/json"}
    if auth:
        hdr["Authorization"] = "Bearer " + KEYS[auth]
    hdr.update(headers or {})
    r = urllib.request.Request(BASE + path, data=data, method=method, headers=hdr)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()

st, html = req("/")
check("GET / local web UI", st == 200 and "<!DOCTYPE HTML" in html.upper() and "MedVault" in html
      and "http://" not in html and "https://" not in html, f"status={st} len={len(html)}")
check("GET / six top-level workspaces + v2.6 UI", "Add clinical note" in html and "Patient workbench" in html
      and "Retrieval lab" in html and "Cohort studio" in html and "Consult bridge" in html
      and "Privacy &amp; audit" in html and "consultCreate" in html and "cohortAnalytics" in html
      and "ingPreview" in html and "privacyGauge" in html and "Sign in" in html
      and "Care timeline" in html and "auditMonitor" in html and "chartExport" in html
      and "Verify audit log" in html and "operatorBanner" in html
      and "consentPanel" in html and "consentHold" in html and "ledgerPanel" in html
      and "chartFhir" in html and "Download FHIR R4" in html and "ptHeldNotice" in html
      and "consentTtl" in html and "fhirImport" in html and "fhirSubmit" in html
      and "previewFhirImport" in html and "submitFhirImport" in html
      and "liveNotes" in html and "Live notes" in html and "Retract note" in html
      and "live_notes_summary" in html and "logoutBtn" in html
      and "Sign out / switch key" in html and "identity_checked" in html)

st, raw = req("/health")
h = json.loads(raw)
kl = h.get("knowledge_library") or {}
check("GET /health v2.9", st == 200 and h.get("status") == "ok" and h.get("version") == "2.9.1"
      and h.get("n_chunks") == 1800 and len(h.get("tools", [])) == 7
      and set(h.get("retrieval_modes", [])) >= {"dense", "hybrid", "bm25"}
      and kl.get("endpoint") == "/search" and kl.get("bearer_keys") is True
      and (h.get("consent_holds") or {}).get("enabled") is True
      and (h.get("consent_holds") or {}).get("persistent") is True
      and (h.get("limits") or {}).get("max_body_bytes") == 1048576
      and (h.get("limits") or {}).get("max_question_chars") == 4000, h.get("llm"))
st, raw = req("/ask", "POST", {"role": "team_a", "question": "x" * 1100000})
check("request body cap v2.6", st == 413 and "too large" in raw, f"status={st}")
st, raw = req("/patients/p0022/notes?role=team_a")
nt = json.loads(raw)
check("GET /patients/{id}/notes", st == 200 and nt.get("patient_id") == "p0022"
      and isinstance(nt.get("notes"), list), {"n_notes": nt.get("n_notes")})
st, raw = req("/patients/p0050/notes?role=team_a")
check("GET /patients/{id}/notes out-of-scope 403", st == 403, f"status={st}")

st, raw = req("/examples?role=team_a")
ex = json.loads(raw)
check("GET /examples", st == 200 and len(ex.get("examples", [])) >= 5
      and "p0050" not in raw, len(ex.get("examples", [])))

# v1.8 patient workbench: authorized chart, out-of-scope rejected.
st, raw = req("/patients/p0022/chart?role=team_a")
ch = json.loads(raw)
check("GET /patients/{id}/chart", st == 200 and ch.get("patient_id") == "p0022"
      and ch.get("n_chunks", 0) >= 1 and "SSN:" not in raw and "Patient:" not in raw,
      {"n_chunks": ch.get("n_chunks"), "fields": list((ch.get("fields") or {}).keys())})
check("GET /patients/{id}/chart v2.2 timeline", isinstance(ch.get("timeline"), list)
      and len(ch.get("timeline", [])) >= 1
      and (ch.get("timeline_summary") or {}).get("n_events") == len(ch.get("timeline", []))
      and all(e.get("chunk_id") for e in ch.get("timeline", [])),
      (ch.get("timeline_summary") or {}).get("by_type"))
st, raw = req("/patients/p0050/chart?role=team_a")
check("GET /patients/{id}/chart out-of-scope", st == 403, f"status={st}")

# v1.8 retrieval lab: same question through three configs, all in scope.
st, raw = req("/retrieval/compare", "POST",
              {"role": "team_a",
               "question": "What diagnosis and treatment plan are recorded for patient p0022?",
               "k": 5})
cmp_ = json.loads(raw)
check("POST /retrieval/compare modes", st == 200 and not cmp_.get("refused")
      and len(cmp_.get("results", [])) == 3 and cmp_.get("all_in_scope") is True
      and all(len(r.get("hits", [])) >= 1 for r in cmp_.get("results", [])),
      [r.get("id") for r in cmp_.get("results", [])])
st, raw = req("/retrieval/compare", "POST",
              {"role": "team_a",
               "question": "What diagnosis is recorded for patient p0050?",
               "modes": ["dense"]})
cmp_ref = json.loads(raw)
check("POST /retrieval/compare refusal", st == 200 and cmp_ref.get("refused") is True
      and cmp_ref.get("results") == [], cmp_ref.get("refusal_reason"))

# Knowledge Library adapter: Bearer key -> role, pre-retrieval scope gate, de-identified snippets
st, raw = req("/search", "POST", {"query": "What diagnosis is recorded for patient p0022?"},
              auth=None)
check("POST /search requires auth", st == 403, f"status={st}")

st, raw = req("/search", "POST",
              {"query": "What diagnosis and visit date are recorded for patient p0022?", "top_k": 3},
              headers={"Authorization": "Bearer demo-key-a"}, auth=None)
s = json.loads(raw)
check("POST /search scoped + de-identified", st == 200 and isinstance(s, list) and len(s) >= 1
      and all(isinstance(x, dict) and "text" in x and "score" in x for x in s)
      and "SSN:" not in raw and "Patient:" not in raw,
      {"count": len(s) if isinstance(s, list) else None})

st, raw = req("/search", "POST", {"query": "What diagnosis is recorded for patient p0050?"},
              headers={"Authorization": "Bearer demo-key-a"}, auth=None)
s2 = json.loads(raw)
check("POST /search out-of-scope refused", st == 200 and isinstance(s2, list)
      and len(s2) == 0, s2)

st, raw = req("/agent", "POST", {"role": "team_a", "question": "Summarize patient p0022",
                               "session_id": "live-smoke-1"})
a = json.loads(raw)
check("POST /agent deterministic summary", st == 200 and not a.get("refused")
      and a.get("agent", {}).get("tool") == "patient_summary" and len(a.get("citations", [])) >= 1
      and len(a.get("evidence", [])) >= 1
      and (a.get("privacy_composition") or {}).get("scope_size", 0) >= 1,
      {"tool": a.get("agent", {}).get("tool"), "cites": len(a.get("citations", [])),
       "composition": a.get("privacy_composition")})

st, raw = req("/agent", "POST", {"role": "team_a",
                                 "question": "What medications is she on?",
                                 "session_id": "live-smoke-1"})
a = json.loads(raw)
check("POST /agent session follow-up", st == 200 and not a.get("refused")
      and a.get("agent", {}).get("context_patient") == "p0022"
      and a.get("agent", {}).get("tool") == "medications",
      a.get("agent", {}).get("context_patient"))

st, raw = req("/agent", "POST", {"role": "team_a",
                                 "question": "Which patients in my scope are taking empagliflozin?"})
a = json.loads(raw)
check("POST /agent cohort filter", st == 200 and not a.get("refused")
      and a.get("agent", {}).get("tool") == "cohort_query"
      and a.get("retrieval_info", {}).get("matched_patients", 0) >= 1
      and len(a.get("citations", [])) >= 1,
      a.get("retrieval_info", {}).get("matched_patients"))

st, raw = req("/agent", "POST", {"role": "team_a", "question": "What medications is patient p0050 taking?"})
a = json.loads(raw)
check("POST /agent out-of-scope refused", st == 200 and a.get("refused")
      and a.get("refusal_reason") == "out_of_scope_reference", a.get("refusal_reason"))

st, raw = req("/agent", "POST", {"role": "team_a", "question": "What lesion size and medication are recorded for patient p0003?"})
a = json.loads(raw)
ans = (a.get("answer") or "").lower()
check("POST /agent clinical_qa (local LLM)", st == 200 and not a.get("refused")
      and "4.8" in ans and "levothyroxine" in ans and len(a.get("citations", [])) >= 1, ans[:100])

st, raw = req("/cohort", "POST", {"role": "team_a", "diagnosis": "multiple sclerosis"})
cq = json.loads(raw)
check("POST /cohort structured filter", st == 200 and cq.get("scope_size", 0) >= 1
      and cq.get("n_matched", 0) >= 1 and len(cq.get("rows", [])) >= 1
      and cq.get("facets", {}).get("diagnosis") and cq.get("audit_id")
      and "SSN:" not in raw and "Patient:" not in raw,
      {"scope": cq.get("scope_size"), "matched": cq.get("n_matched")})
st, raw = req("/cohort", "POST", {"role": "team_a", "visit_from": "2026-13-40"})
check("POST /cohort validates dates", st == 400, f"status={st}")

# v2.1 clinical UX: structured analytics, dry-run de-identification, consult bridge.
ca = cq.get("analytics") or {}
check("POST /cohort analytics", isinstance(ca.get("diagnosis"), list) and ca.get("diagnosis")
      and isinstance(ca.get("visit_month"), list) and ca.get("size_cm") is not None,
      {"diagnosis": ca.get("diagnosis"), "size": ca.get("size_cm")})
st, raw = req("/ingest/preview", "POST", {
    "role": "team_a", "patient_id": "p0022",
    "text": "Progress note. Imaging demonstrates a 2.2 cm lesion, left. Visit date 2026-12-01.",
    "doc_type": "Progress note"})
pv = json.loads(raw)
check("POST /ingest/preview dry-run", st == 200 and pv.get("stored") is False
      and pv.get("would_index") is True and pv.get("n_chunks", 0) >= 1
      and "2.2 cm" in (pv.get("preview") or ""), {"n_chunks": pv.get("n_chunks")})

st, raw = req("/ingest/fhir/preview", "POST", {
    "role": "team_a", "patient_id": "p0022",
    "bundle": {"resourceType": "Bundle", "type": "collection", "entry": [
        {"resource": {"resourceType": "Patient", "id": "p0022"}},
        {"resource": {"resourceType": "Condition",
                      "subject": {"reference": "Patient/p0022"},
                      "code": {"text": "zuber syndrome"}}},
        {"resource": {"resourceType": "Observation",
                      "subject": {"reference": "Patient/p0022"},
                      "code": {"text": "hemoglobin A1c"},
                      "valueQuantity": {"value": 7.8, "unit": "%"}}}]}})
fp = json.loads(raw)
check("POST /ingest/fhir/preview dry-run v2.7", st == 200 and fp.get("stored") is False
      and fp.get("would_index") is True and fp.get("source") == "fhir_r4"
      and (fp.get("fhir_import") or {}).get("field_counts", {}).get("diagnoses") == 1
      and (fp.get("fhir_import") or {}).get("n_distinct_subjects") == 1
      and (fp.get("fhir_import") or {}).get("identity_checked") is True
      and (fp.get("fhir_import") or {}).get("expected_patient_id") == "p0022"
      and (fp.get("pii_scan") or {}).get("ok") is True, {"status": st})
st_bad, _ = req("/ingest/fhir/preview", "POST", {
    "role": "team_a", "patient_id": "p0022",
    "bundle": {"resourceType": "Bundle", "type": "collection", "entry": [
        {"resource": {"resourceType": "Patient", "id": "p0023"}},
        {"resource": {"resourceType": "Condition",
                      "subject": {"reference": "Patient/p0023"},
                      "code": {"text": "asthma"}}}]}})
check("POST /ingest/fhir/preview identity mismatch 400", st_bad == 400, f"status={st_bad}")

st, raw = req("/consults", "POST", {
    "role": "team_a", "patient_id": "p0022", "to_role": "team_b",
    "fields": ["diagnosis", "lab"], "purpose": "live smoke specialist review",
    "ttl_minutes": 5})
cg = json.loads(raw)
check("POST /consults scoped referral", st == 200 and cg.get("code")
      and cg.get("from_role") == "team_a" and cg.get("to_role") == "team_b"
      and cg.get("fields") == ["diagnosis", "lab"] and cg.get("audit_id")
      and "SSN:" not in raw and "Patient:" not in raw, {"fields": cg.get("fields")})
st, raw = req("/consults/redeem", "POST", {"role": "team_a", "code": cg.get("code", "")})
check("POST /consults/redeem wrong role refused", st == 403, f"status={st}")
st, raw = req("/consults/redeem", "POST", {"role": "team_b", "code": cg.get("code", "")},
              auth="team_b")
rd = json.loads(raw)
b_fields = set((rd.get("bundle") or {}).get("fields", {}).keys())
check("POST /consults/redeem minimum necessary", st == 200
      and b_fields == {"diagnosis", "lab"} and rd.get("bundle", {}).get("patient_id") == "p0022"
      and "tofacitinib" not in raw and "SSN:" not in raw and "Patient:" not in raw,
      {"fields": sorted(b_fields)})
st, raw = req("/consults/%s/revoke" % cg.get("consult_id", ""), "POST", {"role": "team_a"})
rv = json.loads(raw)
check("POST /consults/{id}/revoke issuer", st == 200 and rv.get("consult", {}).get("status") == "revoked")
st, raw = req("/consults/redeem", "POST", {"role": "team_b", "code": cg.get("code", "")},
              auth="team_b")
check("POST /consults/redeem revoked refused", st == 410, f"status={st}")

st, raw = req("/privacy/status", auth="operator")
ps = json.loads(raw)
check("GET /privacy/status", st == 200 and ps.get("n_chunks") == 1800
      and ps.get("version") == "2.9.1"
      and ps.get("pii_redacted_at_ingest") is True
      and (ps.get("index_pii_scan") or {}).get("ok") is True and ps.get("audit", {}).get("ok")
      and (ps.get("consults") or {}).get("total", 0) >= 1
      and (ps.get("consults") or {}).get("opened", 0) >= 1
      and isinstance(ps.get("consent_holds"), dict),
      {"n_chunks": ps.get("n_chunks"), "audit": ps.get("audit"), "consults": ps.get("consults")})

st, raw = req("/audit/recent?limit=10", auth="operator")
ar = json.loads(raw)
check("GET /audit/recent", st == 200 and ar.get("n_total", 0) >= 4
      and any(r.get("tool") == "cohort_query" for r in ar.get("records", [])),
      {"n_total": ar.get("n_total")})

st, raw = req("/audit/recent?refused=true&limit=50", auth="operator")
arf = json.loads(raw)
check("GET /audit/recent refused filter", st == 200 and arf.get("n_matched", 0) >= 1
      and all(r.get("refused") for r in arf.get("records", [])),
      {"n_matched": arf.get("n_matched")})
st, raw = req("/audit/recent?endpoint=/retrieval/compare&limit=50", auth="operator")
arc = json.loads(raw)
check("GET /audit/recent endpoint filter", st == 200 and arc.get("n_matched", 0) >= 1
      and all(r.get("endpoint") == "/retrieval/compare" for r in arc.get("records", [])),
      {"n_matched": arc.get("n_matched")})

st, raw = req("/audit/insights", auth="operator")
ai = json.loads(raw)
check("GET /audit/insights", st == 200 and ai.get("n_records", 0) >= 4
      and ai.get("n_refused", 0) >= 1 and len(ai.get("by_role", [])) >= 1
      and len(ai.get("by_endpoint", [])) >= 1
      and ai.get("consults", {}).get("created", 0) >= 1
      and "question" not in raw and "SSN:" not in raw and "Patient:" not in raw,
      {"n": ai.get("n_records"), "refused": ai.get("n_refused")})

st, raw = req("/audit/verify", auth="operator")
v = json.loads(raw)
check("GET /audit/verify", st == 200 and v.get("ok") is True and v.get("violations") == []
      and v.get("n", 0) >= 4 and v.get("chain_records") == v.get("n"), v)

for name, path in (("api_ask_in_scope.json", "in-scope /ask"), ("api_ask_out_of_scope.json", "out-of-scope /ask")):
    r = json.loads(open("logs/" + name, encoding="utf-8").read())
    if "in_scope" in name:
        check(name, not r.get("refused") and len(r.get("citations", [])) >= 1, r.get("answer", "")[:100])
    else:
        check(name, r.get("refused") and r.get("refusal_reason") == "out_of_scope_reference", r.get("refusal_reason"))

print("LIVE_SMOKE_PASS" if ok else "LIVE_SMOKE_FAIL")
sys.exit(0 if ok else 1)
PY
echo "LIVE_SMOKE_DONE"