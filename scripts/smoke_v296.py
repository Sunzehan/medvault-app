import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

BASE = Path(os.environ.get("MEDVAULT_BASE") or Path(__file__).resolve().parents[1])
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

os.environ["MEDVAULT_DEVICE"] = "cpu"
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

from fastapi.testclient import TestClient
from medvault.agent import MedVaultAgent, SessionStore
from medvault.consent import ConsentStore
from medvault.consults import ConsultStore
from medvault.corpus import RegistryIndex, load_registry
from medvault.index import MedVaultIndex
from medvault.pipeline import MedVaultEngine
from medvault.roles import load_roles
from medvault.server import create_app

WORK = Path(os.environ.get("MEDVAULT_SMOKE_WORK")
            or tempfile.mkdtemp(prefix="medvault_smoke_v296_"))
WORK.mkdir(parents=True, exist_ok=True)
INDEX = WORK / "index"
if INDEX.exists():
    shutil.rmtree(INDEX)
shutil.copytree(BASE / "index", INDEX)
AUDIT = WORK / "audit.jsonl"
SESSIONS = WORK / "sessions.json"
CONSULTS = WORK / "consults.json"
CONSENTS = WORK / "consents.json"


class DummyLLM:
    name = "dummy-v294"

    def chat(self, system, user, max_new_tokens=220):
        return "The patient has stage II breast carcinoma. [doc_0022_0__0]"


roles, _ = load_roles(str(BASE / "roles.json"))
registry = RegistryIndex(load_registry(str(BASE / "data_v2")))
index = MedVaultIndex(str(INDEX), device="cpu")
consent_store = ConsentStore(path=str(CONSENTS))
engine = MedVaultEngine(index, DummyLLM(), roles, registry,
                        audit_path=str(AUDIT), min_dense_sim=0.30,
                        consent_store=consent_store)
sessions = SessionStore(path=str(SESSIONS))
consult_store = ConsultStore(path=str(CONSULTS))
agent = MedVaultAgent(engine, use_llm_planner=False, use_llm_semantic=False)
app = create_app(engine, agent,
                 role_keys={"secret-a": "team_a", "secret-b": "team_b"},
                 knowledge_keys={"k-a": "team_a", "k-b": "team_b"},
                 operator_keys={"op-secret": "auditor"},
                 session_store=sessions, consult_store=consult_store,
                 consent_store=consent_store)
c = TestClient(app)
ha = {"Authorization": "Bearer secret-a"}
hb = {"Authorization": "Bearer secret-b"}
ho = {"Authorization": "Bearer op-secret"}

checks = []


def check(name, cond, detail=""):
    checks.append((name, bool(cond), detail))
    print(("PASS" if cond else "FAIL"), name, detail)


h = c.get("/health").json()
check("health v2.9.6", h.get("version") == "2.9.7", str(h.get("version")))
check("health secure defaults", h.get("auth_required") is True and h.get("role_auth") is True
      and h.get("operator_auth") is True
      and h.get("session_persistence") is True
      and h["knowledge_library"]["role_header_allowed"] is False
      and h.get("consults", {}).get("enabled") is True
      and h.get("consults", {}).get("persistent") is True
      and h.get("consent_holds", {}).get("enabled") is True
      and h.get("consent_holds", {}).get("persistent") is True
      and (h.get("limits") or {}).get("max_body_bytes") == 1048576
      and (h.get("limits") or {}).get("max_question_chars") == 4000,
      json.dumps({"consults": h.get("consults"), "consents": h.get("consent_holds"),
                  "limits": h.get("limits")}))
check("health headers", c.get("/health").headers.get("x-content-type-options") == "nosniff")
check("no wildcard CORS", "access-control-allow-origin" not in c.get(
    "/health", headers={"Origin": "https://evil.example"}).headers)
home = c.get("/").text
check("UI v2.2 controls", all(x in home for x in (
    "chartHandoff", "retract-note", "/notes/", "requests served", "P95 /agent latency",
    "Recent activity", "Cohort studio", "privacyGauge", "cohortDiagnosis",
    "cohortCsv", "renderAuditSpark", "opsPanel", "Consult bridge", "consultCreate",
    "consultRedeem", "consultBundle", "cohortAnalytics", "renderCohortAnalytics",
    "chartConsult", "labTrendSvg", "previewIngest", "ingPreviewBox", "/ingest/preview",
    "Care timeline", "careTimeline", "tlChips", "chartExport", "downloadBlob",
    "auditMonitor", "renderAuditMonitor", "auditReport", "downloadAuditReport",
    "/audit/insights", 'data-scn="timeline"', "operatorBanner", "operator-mode",
    "consentPanel", "consentHold", "ledgerPanel", "chartFhir", "Download FHIR R4",
    "ptHeldNotice", "loadLedger", "consentTtl", "Preview FHIR import", "fhirImport",
    "fhirText", "fhirPreview", "fhirSubmit", "fhirBox", "previewFhirImport",
    "submitFhirImport", "Auto-expire: 15 minutes", "fhir_ingest", "consent_expire",
    "liveNotes", "Live notes", "Retract note", "live_notes_summary", "note-list",
    "note-item", "fhir_fields", "logoutBtn", "Sign out / switch key", "identity_checked",
    "role_auth", "operator_keys", "Operator access key (global audit view)",
    "Sign in with an operator key")))
check("UI offline only", "http://" not in home and "https://" not in home and "src=" not in home)
check("roles catalog requires auth", c.get("/roles").status_code == 403
      and c.get("/roles", headers=ha).status_code == 200
      and c.get("/roles", headers=ho).status_code == 200)

# Session persistence + follow-up + composition gauge
r = c.post("/agent", json={"role": "team_a", "question": "Summarize patient p0000", "session_id": "sess-v20"}, headers=ha)
check("agent summary 200", r.status_code == 200, str(r.status_code))
rj = r.json()
pc = rj.get("privacy_composition") or {}
check("composition gauge attached", pc.get("scope_size") == len(roles["team_a"])
      and pc.get("candidate_patients", 0) >= 1 and pc.get("session_tracked") is True
      and "diagnosis" in (pc.get("disclosed_fields") or {}),
      json.dumps({k: pc.get(k) for k in ("scope_size", "candidate_patients", "risk_level")}))
r2 = c.post("/agent", json={"role": "team_a", "question": "What medications is she on?", "session_id": "sess-v20"}, headers=ha)
check("session follow-up", r2.status_code == 200 and r2.json().get("agent", {}).get("context_patient") == "p0000", str(r2.status_code))
check("composition cumulative", (r2.json().get("privacy_composition") or {}).get("session_tracked") is True)
check("session persisted without raw question", SESSIONS.exists() and "Summarize patient p0000" not in SESSIONS.read_text())
sess_text = SESSIONS.read_text()
check("disclosure facts kept out of session file", "carcinoma" not in sess_text and "breast" not in sess_text)
s2 = SessionStore(path=str(SESSIONS))
check("session reload", s2.ensure("sess-v20", "team_a")["last_patient"] == "p0000")

# v2.9.2 clinical-QA fixes on the real 1800-chunk index (dummy LLM)
rq = c.post("/ask", headers=ha, json={"role": "team_a", "question": "What is the diagnosis?"})
rqj = rq.json()
check("v2.9.2 /ask needs a named patient",
      rq.status_code == 200 and rqj.get("refused") is True
      and rqj.get("refusal_reason") == "needs_patient"
      and not rqj.get("retrieved"), str(rqj.get("refusal_reason")))
rq2 = c.post("/ask", headers=ha, json={
    "role": "team_a", "question": "What is the diagnosis for p0000 and p0001?"})
check("v2.9.2 /ask rejects two-patient mixing",
      rq2.status_code == 200 and rq2.json().get("refusal_reason") == "needs_patient",
      str(rq2.json().get("refusal_reason")))
rag = c.post("/agent", headers=ha, json={
    "role": "team_a", "question": "What is the diagnosis?", "session_id": "sess-v292-fresh"})
ragj = rag.json()
check("v2.9.2 fresh /agent chart QA needs a patient",
      rag.status_code == 200 and ragj.get("refused") is True
      and ragj.get("refusal_reason") == "needs_patient"
      and ragj.get("agent", {}).get("tool") == "clinical_qa",
      str(ragj.get("refusal_reason")))
ra = c.post("/agent", headers=ha, json={
    "role": "team_a", "question": "What medications is patient p0022 allergic to?"})
raj = ra.json()
check("v2.9.2 allergy question routes to clinical_qa",
      ra.status_code == 200 and raj.get("agent", {}).get("tool") == "clinical_qa"
      and "Medication recorded for patient" not in (raj.get("answer") or ""),
      str(raj.get("agent", {}).get("tool")))
rzh = c.post("/agent", headers=ha, json={
    "role": "team_a", "question": "患者 p0022 的糖化血红蛋白是多少？"})
rzhj = rzh.json()
check("v2.9.2 Chinese lab question stays clinical_qa",
      rzh.status_code == 200 and rzhj.get("agent", {}).get("tool") == "clinical_qa"
      and not rzhj.get("refused"), str(rzhj.get("agent", {}).get("tool")))
rcn = c.post("/agent", headers=ha, json={
    "role": "team_a", "question": "哪些患者有心房颤动？"})
rcnj = rcn.json()
check("v2.9.2 Chinese cohort query expands to English terms",
      rcn.status_code == 200 and rcnj.get("agent", {}).get("tool") == "cohort_query"
      and (rcnj.get("retrieval_info") or {}).get("mode") == "cohort"
      and (rcnj.get("retrieval_info") or {}).get("matched_patients", 0) >= 1,
      json.dumps(rcnj.get("retrieval_info", {}))[:160])

# Cohort studio on the real 1800-chunk index.
cq = c.post("/cohort", json={"role": "team_a", "diagnosis": "breast"}, headers=ha)
check("cohort filter 200", cq.status_code == 200, str(cq.status_code))
if cq.status_code == 200:
    cd = cq.json()
    check("cohort scoped results", cd.get("scope_size") == len(roles["team_a"])
          and cd.get("n_matched", 0) >= 1 and len(cd.get("rows", [])) >= 1
          and all(row["patient_id"] in roles["team_a"] for row in cd.get("rows", []))
          and all(row["patient_id"] != "p0050" for row in cd.get("rows", [])),
          f"scope={cd.get('scope_size')} matched={cd.get('n_matched')}")
    check("cohort facets + citations", bool((cd.get("facets") or {}).get("diagnosis"))
          and all(entry.get("chunk_id") for row in cd.get("rows", [])
                  for entries in (row.get("fields") or {}).values() for entry in entries))
    cda = cd.get("analytics") or {}
    check("cohort analytics distributions", isinstance(cda.get("diagnosis"), list)
          and len(cda.get("diagnosis") or []) >= 1
          and isinstance(cda.get("visit_month"), list) and cda.get("size_cm") is not None,
          json.dumps({"diag": cda.get("diagnosis", [])[:2], "size": cda.get("size_cm")}))
    check("cohort no raw header PII", "SSN:" not in cq.text and "Patient:" not in cq.text and cd.get("audit_id"))
cqa = c.post("/cohort", json={"role": "team_a", "diagnosis": "breast"})
check("cohort auth required", cqa.status_code == 403, str(cqa.status_code))
cqx = c.post("/cohort", json={"role": "team_b"}, headers=ha)
check("cohort cross-role 403", cqx.status_code == 403, str(cqx.status_code))
cqd = c.post("/cohort", json={"role": "team_a", "visit_from": "2026-13-40"}, headers=ha)
check("cohort date validation 400", cqd.status_code == 400, str(cqd.status_code))
cqs = c.post("/cohort", json={"role": "team_a", "side": "left", "min_size_cm": 1.0, "max_size_cm": 3.0}, headers=ha)
check("cohort ranged filters 200", cqs.status_code == 200 and cqs.json().get("filters", {}).get("side") == "left",
      str(cqs.status_code))

# Handoff export + audit
hnd = c.get("/patients/p0050/handoff", params={"role": "team_b"}, headers=hb)
check("handoff 200", hnd.status_code == 200, str(hnd.status_code))
if hnd.status_code == 200:
    hj = hnd.json()
    check("handoff markdown/citations", "MedVault handoff summary" in hj.get("markdown", "")
          and "Care timeline" in hj.get("markdown", "")
          and len(hj.get("citations", [])) >= 1, str(len(hj.get("citations", []))))
check("handoff out of scope 403", c.get("/patients/p0050/handoff", params={"role": "team_a"}, headers=ha).status_code == 403)

# v2.1 live ingest preview -> conflict-aware chart/trends -> ingest -> insights -> retract
note = ("Patient: Jordan A. Example | SSN: 123-45-6789\nProgress note. Treatment plan includes empagliflozin. "
        "Imaging demonstrates a 2.9 cm lesion, right. Lab summary: hemoglobin A1c 7.8. Visit date 2026-12-15.")
audit_before = c.get("/audit/recent", params={"limit": 100}, headers=ha).json().get("n_total", 0)
pv = c.post("/ingest/preview", headers=ha, json={
    "role": "team_a", "patient_id": "p0000", "text": note, "doc_type": "Progress note"})
check("ingest preview dry-run 200", pv.status_code == 200, str(pv.status_code))
if pv.status_code == 200:
    pj = pv.json()
    check("preview redacts without storing", pj.get("stored") is False and pj.get("would_index") is True
          and pj.get("n_chunks", 0) >= 1 and "2.9 cm" in (pj.get("preview") or "")
          and "Jordan" not in pv.text and "123-45-6789" not in pv.text,
          json.dumps({"n_chunks": pj.get("n_chunks"), "redactions": pj.get("redaction_counts")}))
audit_after_preview = c.get("/audit/recent", params={"limit": 100}, headers=ha).json().get("n_total", 0)
check("preview writes no audit record", audit_after_preview == audit_before, f"{audit_before}->{audit_after_preview}")
base_chart = c.get("/patients/p0000/chart", params={"role": "team_a"}, headers=ha).json()
check("chart baseline insights + lab series", base_chart.get("insights", {}).get("consistent") is True
      and len(base_chart.get("lab_series") or []) >= 1
      and base_chart["lab_series"][0].get("n_points") == 1,
      json.dumps([s.get("name") for s in base_chart.get("lab_series", [])]))
btl = base_chart.get("timeline") or []
bts = base_chart.get("timeline_summary") or {}
b_kinds = {e.get("kind") for e in btl}
check("chart baseline timeline", len(btl) >= 5 and bts.get("n_events") == len(btl)
      and {"visit", "lab", "medication"} <= b_kinds
      and bts.get("n_anchored", 0) >= 1
      and all(e.get("chunk_id") for e in btl)
      and base_chart["lab_series"][0]["points"][0].get("date_anchored") is True,
      json.dumps({"n": len(btl), "by_type": bts.get("by_type"), "anchored": bts.get("n_anchored")}))
check("ingest preview out-of-scope 403", c.post("/ingest/preview", headers=ha, json={
    "role": "team_a", "patient_id": "p0050", "text": note}).status_code == 403)

ing = c.post("/ingest", headers=ha, json={
    "role": "team_a", "patient_id": "p0000", "text": note, "doc_type": "Progress note"})
check("ingest 200", ing.status_code == 200, str(ing.status_code))
doc_id = ing.json().get("doc_id") if ing.status_code == 200 else ""
ing_chunks = ing.json().get("n_chunks", 0) if ing.status_code == 200 else 0
pa_ings = c.get("/privacy/status", headers=ha).json()
pb_ings = c.get("/privacy/status", headers=hb).json()
check("v2.8 role privacy status shows own live ingest",
      pa_ings.get("index_stats_scope") == "role"
      and pa_ings.get("access_control", {}).get("mode") == "role_keys"
      and pa_ings.get("access_control", {}).get("operator_keys") == 1
      and pa_ings.get("ingested_chunks") == ing_chunks
      and pa_ings.get("last_ingest_doc_id") == doc_id
      and (pa_ings.get("last_ingest_scan") or {}).get("ok") is True,
      json.dumps({"ingested": pa_ings.get("ingested_chunks"), "doc": pa_ings.get("last_ingest_doc_id")}))
check("v2.8 role privacy status isolates other teams",
      pb_ings.get("ingested_chunks") == 0 and pb_ings.get("retracted_chunks") == 0
      and pb_ings.get("last_ingest_doc_id") is None
      and pb_ings.get("last_ingest_scan") is None
      and pb_ings.get("last_retract_doc_id") is None
      and doc_id not in json.dumps(pb_ings),
      json.dumps({"ingested": pb_ings.get("ingested_chunks"), "doc": pb_ings.get("last_ingest_doc_id")}))
ch = c.get("/patients/p0000/chart", params={"role": "team_a"}, headers=ha)
check("chart has ingested kind", ch.status_code == 200 and any(x.get("kind") == "ingested" and x.get("doc_id") == doc_id for x in ch.json().get("chunks", [])), doc_id)
if ch.status_code == 200:
    chj = ch.json()
    variants = {v["field"]: v for v in (chj.get("insights") or {}).get("variants", [])}
    check("chart flags conflicting side/size", chj.get("insights", {}).get("consistent") is False
          and "side" in variants and "size" in variants
          and set(variants["side"]["values"]) == {"left", "right"},
          json.dumps({k: v["values"] for k, v in variants.items()}))
    a1c = [s for s in chj.get("lab_series", []) if s.get("analyte") == "hemoglobin a1c"]
    check("lab trend 2 points delta 1.1", len(a1c) == 1 and a1c[0].get("n_points") == 2
          and a1c[0].get("delta") == 1.1 and a1c[0].get("direction") == "up",
          json.dumps(a1c[0] if a1c else {}))
    tl = chj.get("timeline") or []
    lab_events = [e for e in tl if e.get("kind") == "lab"]
    a1c_tl = [e for e in lab_events if str(e.get("title", "")).lower() == "hemoglobin a1c"]
    check("timeline after ingest chronological + delta", len(a1c_tl) == 2
          and [e.get("date") for e in a1c_tl] == ["2026-04-08", "2026-12-15"]
          and a1c_tl[0].get("delta_from_prev") is None
          and a1c_tl[1].get("delta_from_prev") == 1.1
          and any(e.get("title") == "empagliflozin" and e.get("date") == "2026-12-15" for e in tl),
          json.dumps({"labs": [(e.get("date"), e.get("value"), e.get("delta_from_prev")) for e in a1c_tl]}))
check("retract cross-role 403", c.post(f"/notes/{doc_id}/retract", params={"role": "team_b"}, headers=hb).status_code == 403)
ret = c.post(f"/notes/{doc_id}/retract", params={"role": "team_a"}, headers=ha)
check("retract 200", ret.status_code == 200 and ret.json().get("n_removed", 0) >= 1, str(ret.status_code))
pa_rets = c.get("/privacy/status", headers=ha).json()
pb_rets = c.get("/privacy/status", headers=hb).json()
check("v2.8 role privacy status shows own retract",
      pa_rets.get("ingested_chunks") == 0
      and pa_rets.get("retracted_chunks") == ing_chunks
      and pa_rets.get("last_retract_doc_id") == doc_id,
      json.dumps({"ingested": pa_rets.get("ingested_chunks"), "retracted": pa_rets.get("retracted_chunks"),
                  "last_retract": pa_rets.get("last_retract_doc_id")}))
check("v2.8 role privacy status hides other team retract",
      pb_rets.get("retracted_chunks") == 0 and pb_rets.get("last_retract_doc_id") is None
      and doc_id not in json.dumps(pb_rets),
      json.dumps({"retracted": pb_rets.get("retracted_chunks"),
                  "last_retract": pb_rets.get("last_retract_doc_id")}))
ch2 = c.get("/patients/p0000/chart", params={"role": "team_a"}, headers=ha).json()
check("retracted gone", all(x.get("doc_id") != doc_id for x in ch2.get("chunks", [])))
check("insights reset after retract", ch2.get("insights", {}).get("consistent") is True
      and all(s.get("n_points") == 1 for s in ch2.get("lab_series", [])))
check("timeline resets after retract", len(ch2.get("timeline") or []) == len(btl)
      and all(e.get("title") != "empagliflozin" for e in ch2.get("timeline", []))
      and len([e for e in ch2.get("timeline", []) if e.get("kind") == "lab"]) == 1,
      str(len(ch2.get("timeline") or [])))
check("retract again 400", c.post(f"/notes/{doc_id}/retract", params={"role": "team_a"}, headers=ha).status_code == 400)

# v2.1 consult bridge on the real index: scoped, minimum-necessary, persisted hash-only, revocable, audited.
check("consult create auth required", c.post("/consults", json={
    "role": "team_a", "patient_id": "p0000", "to_role": "team_b",
    "fields": ["diagnosis", "lab"], "purpose": "specialist review"}).status_code == 403)
check("consult create cross-role 403", c.post("/consults", headers=hb, json={
    "role": "team_b", "patient_id": "p0000", "to_role": "team_a",
    "fields": ["diagnosis"], "purpose": "probe"}).status_code == 403)
cgr = c.post("/consults", headers=ha, json={
    "role": "team_a", "patient_id": "p0000", "to_role": "team_b",
    "fields": ["diagnosis", "lab"], "purpose": "specialist review", "ttl_minutes": 10})
check("consult create 200", cgr.status_code == 200, str(cgr.status_code))
cg = cgr.json() if cgr.status_code == 200 else {}
check("consult grant metadata", cg.get("fields") == ["diagnosis", "lab"]
      and cg.get("from_role") == "team_a" and cg.get("to_role") == "team_b"
      and cg.get("status") == "active" and cg.get("code") and cg.get("audit_id")
      and "Patient:" not in cgr.text and "SSN:" not in cgr.text,
      json.dumps({"id": cg.get("consult_id"), "fields": cg.get("fields")}))
ctext = CONSULTS.read_text() if CONSULTS.exists() else ""
check("consult file hash-only / no chart copy", bool(cg.get("code")) and cg.get("code") not in ctext
      and "multiple sclerosis" not in ctext and "hemoglobin A1c" not in ctext)
listed = c.get("/consults", params={"role": "team_a"}, headers=ha).json()
check("consult issued list", any(x.get("consult_id") == cg.get("consult_id") for x in listed.get("issued", []))
      and all("code" not in x for x in listed.get("issued", [])))
check("consult redeem wrong role 403", c.post("/consults/redeem", headers=ha, json={
    "role": "team_a", "code": cg.get("code", "")}).status_code == 403)
rdr = c.post("/consults/redeem", headers=hb, json={"role": "team_b", "code": cg.get("code", "")})
check("consult redeem 200 minimum-necessary", rdr.status_code == 200
      and set((rdr.json().get("bundle") or {}).get("fields", {}).keys()) == {"diagnosis", "lab"}
      and "tofacitinib" not in rdr.text and "SSN:" not in rdr.text and "Patient:" not in rdr.text
      and "Jordan" not in rdr.text, str(rdr.status_code))
received = c.get("/consults", params={"role": "team_b"}, headers=hb).json().get("received", [])
check("consult received list", len(received) >= 1 and received[0].get("redeem_count") == 1)
check("consult revoke non-issuer 403", c.post(
    f"/consults/{cg.get('consult_id', '')}/revoke", headers=hb, json={"role": "team_b"}).status_code == 403)
rv = c.post(f"/consults/{cg.get('consult_id', '')}/revoke", headers=ha, json={"role": "team_a"})
check("consult revoke 200", rv.status_code == 200 and rv.json().get("consult", {}).get("status") == "revoked")
check("consult redeem after revoke 410", c.post("/consults/redeem", headers=hb, json={
    "role": "team_b", "code": cg.get("code", "")}).status_code == 410)

# v2.2 access & privacy monitor aggregates (metadata only, no question text).
oor = c.post("/agent", headers=ha, json={
    "role": "team_a", "question": "What medications is patient p0050 taking?"})
check("agent out-of-scope refusal recorded", oor.status_code == 200 and oor.json().get("refused") is True,
      oor.json().get("refusal_reason") if oor.status_code == 200 else str(oor.status_code))
check("audit insights auth required", c.get("/audit/insights").status_code == 403)
air = c.get("/audit/insights", headers=ha)
check("audit insights 200 role-scoped", air.status_code == 200 and air.json().get("scope") == "role"
      and air.json().get("viewer_role") == "team_a", str(air.status_code))
if air.status_code == 200:
    ai = air.json()
    ar = {x.get("role"): x for x in ai.get("by_role", [])}
    check("audit insights aggregates", ai.get("n_records", 0) >= 8 and ai.get("n_refused", 0) >= 1
          and ai.get("n_out_of_scope", 0) >= 1 and ai.get("refusal_rate", 0) > 0
          and set(ar) == {"team_a"}
          and ar.get("team_a", {}).get("refused", 0) >= 1
          and {"/agent", "/cohort", "/consults", "/ingest"} <= {x.get("endpoint") for x in ai.get("by_endpoint", [])}
          and any(x.get("reason") == "out_of_scope_reference" for x in ai.get("refusal_reasons", [])),
          json.dumps({"n": ai.get("n_records"), "refused": ai.get("n_refused"), "roles": list(ar)}))
    check("audit insights workflow counts + flags", ai.get("consults", {}).get("created", 0) >= 1
          and ai.get("consults", {}).get("revoked", 0) >= 1
          and ai.get("record_changes", {}).get("ingested", 0) >= 1
          and ai.get("record_changes", {}).get("retracted", 0) >= 1
          and len(ai.get("flags", [])) >= 1 and len(ai.get("recent_refusals", [])) >= 1,
          json.dumps({"consults": ai.get("consults"), "changes": ai.get("record_changes"), "flags": ai.get("flags")}))
    check("audit insights hide question text", "question" not in air.text and "SSN:" not in air.text
          and "Patient:" not in air.text and all("question" not in x for x in ai.get("recent_refusals", [])))
check("audit insights role key cross-role 403",
      c.get("/audit/insights", params={"role": "team_b"}, headers=ha).status_code == 403)
aop = c.get("/audit/insights", headers=ho)
check("audit insights operator global", aop.status_code == 200 and aop.json().get("scope") == "operator"
      and {x.get("role") for x in aop.json().get("by_role", [])} == {"team_a", "team_b"}
      and aop.json().get("consults", {}).get("opened", 0) >= 1,
      json.dumps({"roles": sorted(x.get("role") for x in aop.json().get("by_role", [])),
                  "consults": aop.json().get("consults")}))
atb = c.get("/audit/insights", params={"role": "team_b"}, headers=ho).json()
check("audit insights operator role filter", atb.get("filter_role") == "team_b" and atb.get("n_records", 0) >= 1
      and atb.get("consults", {}).get("opened", 0) >= 1 and atb.get("n_refused") == 0,
      json.dumps({"n": atb.get("n_records"), "consults": atb.get("consults")}))

# Knowledge Library contract still works
check("search no auth 403", c.post("/search", json={"query": "patient p0000"}).status_code == 403)
sr = c.post("/search", json={"query": "What diagnosis is recorded for patient p0022?"},
            headers={"Authorization": "Bearer k-a"})
check("search 200 array", sr.status_code == 200 and isinstance(sr.json(), list) and len(sr.json()) >= 1, str(sr.status_code))
sref = c.post("/search", json={"query": "What diagnosis is recorded for patient p0050?"},
              headers={"Authorization": "Bearer k-a"})
check("search out-of-scope []", sref.status_code == 200 and sref.json() == [])

# Metrics, headers, audit anchor
check("metrics protected", c.get("/metrics").status_code == 403)
check("metrics role-key 403", c.get("/metrics", headers=ha).status_code == 403)
m = c.get("/metrics", headers=ho)
check("metrics operator 200", m.status_code == 200 and m.json().get("requests_total", 0) > 5 and "/agent" in m.json().get("by_endpoint", {}), str(m.status_code))
check("metrics include cohort", m.json().get("by_endpoint", {}).get("/cohort", 0) >= 2, str(m.json().get("by_endpoint")))
ep = m.json().get("by_endpoint", {})
check("metrics include v2.1 endpoints", ep.get("/ingest/preview", 0) >= 1
      and ep.get("/consults", 0) >= 1
      and ep.get("/consults/redeem", 0) >= 1
      and any(k.endswith("/revoke") and v >= 1 for k, v in ep.items()),
      str(ep))
check("metrics include v2.2 insights", ep.get("/audit/insights", 0) >= 1, str(ep.get("/audit/insights")))
check("audit verify role-key 403", c.get("/audit/verify", headers=ha).status_code == 403)
av = c.get("/audit/verify", headers=ho).json()
check("audit verify ok", av.get("ok") is True and len(av.get("head_hash", "")) == 64, f"n={av.get('n')} chain={av.get('chain_records')}")
av2 = c.get("/audit/verify", params={"expected_head": av.get("head_hash"), "min_records": av.get("n")}, headers=ho).json()
check("audit anchor match", av2.get("ok") is True)
av3 = c.get("/audit/verify", params={"expected_head": "0" * 64}, headers=ho).json()
check("audit anchor mismatch detected", av3.get("ok") is False and any(x.get("kind") == "audit_head_mismatch" for x in av3.get("violations", [])))
ps = c.get("/privacy/status", headers=ha).json()
check("privacy/status role-scoped", ps.get("version") == "2.9.7"
      and ps.get("index_stats_scope") == "role"
      and ps.get("access_control", {}).get("mode") == "role_keys"
      and ps.get("access_control", {}).get("operator_keys") == 1
      and ps.get("viewer", {}).get("mode") == "role"
      and ps.get("audit", {}).get("scope") == "role"
      and ps.get("operations") == {"scope": "operator-only"}
      and [r.get("role") for r in ps.get("access_control", {}).get("bound_roles", [])] == ["team_a"]
      and ps.get("sessions", {}).get("persistent") is True
      and ps.get("consults", {}).get("total", 0) >= 1
      and ps.get("consults", {}).get("persistent") is True,
      json.dumps({"ops": ps.get("operations"), "consults": ps.get("consults")}))
psop = c.get("/privacy/status", headers=ho).json()
check("privacy/status operator operations", psop.get("version") == "2.9.7"
      and psop.get("index_stats_scope") == "global"
      and psop.get("viewer", {}).get("mode") == "operator"
      and "operations" in psop
      and psop.get("sessions", {}).get("persistent") is True
      and psop.get("consults", {}).get("total", 0) >= 1
      and psop.get("consults", {}).get("opened", 0) >= 1
      and psop.get("consults", {}).get("persistent") is True
      and psop.get("operations", {}).get("by_endpoint", {}).get("/cohort", 0) >= 2
      and psop.get("operations", {}).get("by_endpoint", {}).get("/consults", 0) >= 1,
      json.dumps({"ops": psop.get("operations", {}).get("by_endpoint", {}), "consults": psop.get("consults")}))
check("long question rejected", c.post("/agent", json={"role": "team_a", "question": "x" * 4001}, headers=ha).status_code == 400)
rec = c.get("/audit/recent", params={"endpoint": "/cohort", "limit": 50}, headers=ha).json()
check("cohort audit projection", rec.get("n_matched", 0) >= 2
      and rec.get("scope") == "role"
      and all("filters" in r and "n_matched" in r for r in rec.get("records", [])),
      str(rec.get("n_matched")))
crec = c.get("/audit/recent", params={"limit": 100}, headers=ha).json()
check("role audit hides questions + scoped", crec.get("scope") == "role"
      and all(r.get("role") == "team_a" and r.get("question") is None for r in crec.get("records", []))
      and any(r.get("question_redacted") for r in crec.get("records", []))
      and "What medications is patient p0050 taking?" not in json.dumps(crec),
      json.dumps({"n": crec.get("n_total")}))
check("role audit cross-role filter 403",
      c.get("/audit/recent", params={"role": "team_b"}, headers=ha).status_code == 403)
grec = c.get("/audit/recent", params={"limit": 100}, headers=ho).json()
gactions = {r.get("action") for r in grec.get("records", [])}
check("operator audit global + consult projection", grec.get("scope") == "operator"
      and {r.get("role") for r in grec.get("records", [])} == {"team_a", "team_b"}
      and any(r.get("question") for r in grec.get("records", []))
      and {"consult_create", "consult_redeem", "consult_revoke"} <= gactions
      and any(r.get("consult") for r in grec.get("records", [])),
      json.dumps(sorted(x for x in gactions if x)))
# Embedded app factory must keep /search safe once role keys are set.
c2 = TestClient(create_app(engine, agent, role_keys={"secret-a": "team_a"},
                           allow_role_header=True))
check("search role-header forced off with role keys",
      c2.post("/search", headers={"X-MedVault-Role": "team_a"},
              json={"query": "patient p0000"}).status_code == 403)
check("search payload role forced off with role keys",
      c2.post("/search", json={"query": "patient p0000", "role": "team_a"}).status_code == 403)

# v2.4 consent holds, de-identified FHIR R4 export, and operator patient ledger.
p0row = next((row for row in registry.rows if row.get("patient_id") == "p0000"), {})
pii_values = [v for k, v in p0row.items()
              if k in ("name", "ssn", "dob", "phone", "address") and v]
check("consents role-key 403", c.get("/consents", headers=ha).status_code == 403)
check("consents operator initial empty", c.get("/consents", headers=ho).json().get("n_active") == 0
      and c.get("/consents", headers=ho).json().get("persistent") is True)

fh = c.get("/patients/p0000/fhir", params={"role": "team_a"}, headers=ha)
check("fhir export 200 + audit id", fh.status_code == 200 and bool(fh.headers.get("x-medvault-audit-id")),
      str(fh.status_code))
if fh.status_code == 200:
    fb = fh.json()
    ftypes = [e["resource"]["resourceType"] for e in fb.get("entry", [])]
    check("fhir R4 bundle shape", fb.get("resourceType") == "Bundle" and fb.get("type") == "collection"
          and {"Patient", "Condition", "MedicationStatement", "Observation"} <= set(ftypes)
          and fb.get("meta", {}).get("tag", [{}])[0].get("code") == "de-identified"
          and fb.get("meta", {}).get("security", [{}])[0].get("code") == "R"
          and all("resourceType" in e.get("resource", {}) for e in fb.get("entry", [])),
          json.dumps({t: ftypes.count(t) for t in sorted(set(ftypes))}))
    check("fhir export de-identified", not any(v in fh.text for v in pii_values)
          and "Patient:" not in fh.text and "SSN:" not in fh.text,
          str(len(pii_values)))
    check("fhir export citations", any("MedVault citation [" in json.dumps(e["resource"])
                                      for e in fb.get("entry", [])
                                      if e["resource"]["resourceType"] == "Condition"))
check("fhir export out-of-scope 403", c.get("/patients/p0050/fhir", params={"role": "team_a"},
                                            headers=ha).status_code == 403)
fre = c.get("/audit/recent", params={"endpoint": "/patients/fhir", "limit": 10}, headers=ho).json()
check("fhir export audited", fre.get("n_matched", 0) >= 1
      and all(r.get("action") == "fhir_export" and r.get("fhir", {}).get("residual_pii_ok") is True
              for r in fre.get("records", [])))

check("access ledger role-key 403", c.get("/patients/p0000/access-ledger", headers=ha).status_code == 403)
check("access ledger unknown 404", c.get("/patients/p9999/access-ledger", headers=ho).status_code == 404)
led = c.get("/patients/p0000/access-ledger", headers=ho)
check("access ledger operator 200", led.status_code == 200, str(led.status_code))
if led.status_code == 200:
    lj = led.json()
    lactions = {r.get("action") for r in lj.get("records", [])}
    check("access ledger accounting coverage", lj.get("owner_role") == "team_a" and lj.get("scope") == "operator"
          and lj.get("active_hold") is None and lj.get("n_events", 0) >= 6
          and {"fhir_export", "consult_create", "consult_redeem", "consult_revoke"} <= lactions
          and bool(lj.get("ledger_audit_id")),
          json.dumps(sorted(x for x in lactions if x)))
    check("access ledger cross-team roles", {"team_a", "team_b"} <= {r.get("role") for r in lj.get("records", [])})

held = c.post("/consents/hold", headers=ho, json={"patient_id": "p0000", "reason": "patient objection"})
check("consent hold placed", held.status_code == 200 and held.json().get("n_active") == 1
      and held.json().get("hold", {}).get("patient_id") == "p0000", str(held.status_code))
check("consent duplicate 409", c.post("/consents/hold", headers=ho, json={
    "patient_id": "p0000", "reason": "again"}).status_code == 409)
check("consent unknown patient 404", c.post("/consents/hold", headers=ho, json={
    "patient_id": "p9999", "reason": "unknown"}).status_code == 404)
check("consent short reason 400", c.post("/consents/hold", headers=ho, json={
    "patient_id": "p0001", "reason": "x"}).status_code == 400)

pts_hold = c.get("/patients", params={"role": "team_a"}, headers=ha).json()
check("consent shrinks effective scope", pts_hold.get("n") == len(roles["team_a"]) - 1
      and pts_hold.get("held_count") == 1 and "p0000" not in pts_hold.get("patients", []),
      json.dumps({"n": pts_hold.get("n"), "held": pts_hold.get("held_count")}))
for path in ("chart", "handoff", "fhir"):
    hr = c.get(f"/patients/p0000/{path}", params={"role": "team_a"}, headers=ha)
    check(f"consent blocks {path}", hr.status_code == 403 and "consent hold" in hr.text, str(hr.status_code))
ha_ask = c.post("/ask", headers=ha, json={
    "role": "team_a", "question": "What diagnosis is recorded for patient p0000?"})
check("consent blocks /ask", ha_ask.status_code == 200 and ha_ask.json().get("refused") is True
      and ha_ask.json().get("refusal_reason") == "consent_hold" and ha_ask.json().get("retrieved") == [])
ha_ag = c.post("/agent", headers=ha, json={"role": "team_a", "question": "Summarize patient p0000"})
check("consent blocks /agent", ha_ag.status_code == 200 and ha_ag.json().get("refused") is True
      and ha_ag.json().get("refusal_reason") == "consent_hold" and ha_ag.json().get("retrieved") == [])
hcq = c.post("/cohort", headers=ha, json={"role": "team_a"})
check("consent excludes from cohort", hcq.status_code == 200
      and hcq.json().get("scope_size") == len(roles["team_a"]) - 1
      and all(row.get("patient_id") != "p0000" for row in hcq.json().get("rows", [])),
      str(hcq.json().get("scope_size")) if hcq.status_code == 200 else str(hcq.status_code))
hsr = c.post("/search", headers={"Authorization": "Bearer k-a"}, json={
    "query": "What diagnosis is recorded for patient p0000?"})
check("consent blocks /search", hsr.status_code == 200 and hsr.json() == [])
hcpa = c.post("/retrieval/compare", headers=ha, json={
    "role": "team_a", "question": "What diagnosis is recorded for patient p0000?",
    "patient_id": "p0000", "modes": ["dense"]})
check("consent blocks retrieval lab", hcpa.status_code == 403 and "consent hold" in hcpa.text, str(hcpa.status_code))
check("consent blocks ingest", c.post("/ingest", headers=ha, json={
    "role": "team_a", "patient_id": "p0000",
    "text": "Progress note. Visit date 2026-12-20. Treatment plan includes aspirin."}).status_code == 403)
check("consent blocks consult create", c.post("/consults", headers=ha, json={
    "role": "team_a", "patient_id": "p0000", "to_role": "team_b",
    "fields": ["diagnosis"], "purpose": "blocked"}).status_code == 403)
ps_h = c.get("/privacy/status", headers=ha).json()
ps_h_op = c.get("/privacy/status", headers=ho).json()
check("privacy status reports holds", ps_h.get("consent_holds", {}).get("active") == 1
      and ps_h.get("consent_holds", {}).get("scope") == "role"
      and ps_h_op.get("consent_holds", {}).get("active") == 1)
ai_h = c.get("/audit/insights", headers=ha).json()
check("audit insights consent events", ai_h.get("consent_events", {}).get("active") == 1
      and ai_h.get("consent_events", {}).get("held", 0) >= 1
      and ai_h.get("n_consent_hold_refusals", 0) >= 3,
      json.dumps({"events": ai_h.get("consent_events"), "refusals": ai_h.get("n_consent_hold_refusals")}))
role_crec = c.get("/audit/recent", params={"limit": 100}, headers=ha).json()
check("role audit redacts consent rationale", "patient objection" not in json.dumps(role_crec)
      and any((r.get("consent") or {}).get("reason_redacted") is True
              and "reason" not in (r.get("consent") or {}) and "actor" not in (r.get("consent") or {})
              for r in role_crec.get("records", [])),
      str(len(role_crec.get("records", []))))
led2 = c.get("/patients/p0000/access-ledger", headers=ho).json()
check("access ledger shows active hold + events", led2.get("active_hold", {}).get("patient_id") == "p0000"
      and any(r.get("action") == "consent_hold" for r in led2.get("records", []))
      and any(r.get("refused") and r.get("refusal_reason") == "consent_hold" for r in led2.get("records", [])))

rel = c.post("/consents/release", headers=ho, json={"patient_id": "p0000", "reason": "objection resolved"})
check("consent released", rel.status_code == 200 and rel.json().get("n_active") == 0, str(rel.status_code))
pts_rel = c.get("/patients", params={"role": "team_a"}, headers=ha).json()
check("consent release restores scope", pts_rel.get("n") == len(roles["team_a"]) and pts_rel.get("held_count") == 0
      and "p0000" in pts_rel.get("patients", []))
post_rel = c.post("/ask", headers=ha, json={
    "role": "team_a", "question": "What diagnosis is recorded for patient p0000?"})
check("consent release restores /ask", post_rel.status_code == 200 and post_rel.json().get("refused") is False)
check("consent release restores FHIR", c.get("/patients/p0000/fhir", params={"role": "team_a"},
                                             headers=ha).status_code == 200)
# v2.5 FHIR R4 import (preview + ingest + retract) and timed consent holds.
fhir_bundle = {
    "resourceType": "Bundle", "type": "collection",
    "entry": [
        {"resource": {"resourceType": "Patient", "id": "p0000",
                      "name": [{"text": p0row.get("name", "Alice A. Alpha")}],
                      "identifier": [{"value": p0row.get("ssn", "111-11-1111")}],
                      "address": [{"text": p0row.get("address", "1 Oak St")}]}},
        {"resource": {"resourceType": "Condition", "code": {"text": "zuber syndrome"}}},
        {"resource": {"resourceType": "MedicationRequest",
                      "medicationCodeableConcept": {"text": "metformin"}}},
        {"resource": {"resourceType": "Observation",
                      "code": {"text": "hemoglobin A1c"},
                      "valueQuantity": {"value": 7.8, "unit": "%"}}},
        {"resource": {"resourceType": "Observation",
                      "code": {"text": "Lesion size"},
                      "valueQuantity": {"value": 2.9, "unit": "cm"}}},
        {"resource": {"resourceType": "Observation",
                      "code": {"text": "Lesion side"}, "valueString": "right"}},
        {"resource": {"resourceType": "Encounter", "period": {"start": "2026-12-15T09:00:00Z"}}},
        {"resource": {"resourceType": "AllergyIntolerance", "code": {"text": "penicillin"}}},
    ],
}
audit_before_fhir = c.get("/audit/recent", params={"limit": 1}, headers=ho).json().get("n_total", 0)
fprev = c.post("/ingest/fhir/preview", headers=ha, json={
    "role": "team_a", "patient_id": "p0000", "bundle": fhir_bundle})
check("fhir import preview 200", fprev.status_code == 200, str(fprev.status_code))
if fprev.status_code == 200:
    fp = fprev.json()
    fmeta = fp.get("fhir_import") or {}
    fcounts = fmeta.get("field_counts") or {}
    check("fhir import preview mapping + dry-run", fp.get("stored") is False
          and fp.get("would_index") is True and fp.get("source") == "fhir_r4"
          and fcounts == {"diagnoses": 1, "medications": 1, "labs": 1,
                          "lesion_size": 1, "lesion_side": 1, "encounters": 1}
          and fmeta.get("patient_identity_skipped") is True
          and fmeta.get("identity_checked") is True
          and fmeta.get("expected_patient_id") == "p0000"
          and fp.get("pii_scan", {}).get("ok") is True
          and fp.get("pii_scan", {}).get("total_hits") == 0,
          json.dumps({"counts": fcounts, "pii": fp.get("pii_scan")}))
    check("fhir import preview de-identified + mapped", all(x in fp.get("preview", "") for x in (
        "zuber syndrome", "metformin", "hemoglobin A1c 7.8", "2.9 cm", "right", "2026-12-15"))
          and not any(v in fprev.text for v in pii_values)
          and "penicillin" not in fp.get("preview", ""),
          str(len(pii_values)))
audit_after_fhir_prev = c.get("/audit/recent", params={"limit": 1}, headers=ho).json().get("n_total", 0)
check("fhir import preview writes no audit", audit_before_fhir == audit_after_fhir_prev,
      f"{audit_before_fhir}->{audit_after_fhir_prev}")
check("fhir import out-of-scope/role 403", c.post("/ingest/fhir", headers=ha, json={
    "role": "team_a", "patient_id": "p0050", "bundle": fhir_bundle}).status_code == 403
      and c.post("/ingest/fhir", headers=hb, json={
    "role": "team_b", "patient_id": "p0000", "bundle": fhir_bundle}).status_code == 403
      and c.post("/ingest/fhir/preview", headers=ha, json={
    "role": "team_a", "patient_id": "p0050", "bundle": fhir_bundle}).status_code == 403)
fhir_empty = c.post("/ingest/fhir", headers=ha, json={
    "role": "team_a", "patient_id": "p0000",
    "bundle": {"resourceType": "Bundle", "entry": []}})
check("fhir import empty 400", fhir_empty.status_code == 400
      and "no importable clinical fields" in fhir_empty.text, str(fhir_empty.status_code))

fimp = c.post("/ingest/fhir", headers=ha, json={
    "role": "team_a", "patient_id": "p0000", "bundle": fhir_bundle})
check("fhir import 200", fimp.status_code == 200, str(fimp.status_code))
fid, fchunks = None, 0
if fimp.status_code == 200:
    fj = fimp.json()
    fid = fj.get("doc_id")
    fchunks = fj.get("n_chunks", 0)
    check("fhir import metadata", str(fid or "").startswith("doc_ing_")
          and fj.get("action") == "fhir_ingest" and fj.get("endpoint") == "/ingest/fhir"
          and fchunks >= 1
          and (fj.get("fhir_import") or {}).get("n_fields") == 6
          and (fj.get("fhir_import") or {}).get("patient_identity_skipped") is True
          and (fj.get("fhir_import") or {}).get("identity_checked") is True
          and fj.get("pii_scan", {}).get("ok") is True
          and fj.get("pii_scan", {}).get("total_hits") == 0,
          json.dumps({"doc": fid, "fields": (fj.get("fhir_import") or {}).get("field_counts")}))
    check("fhir import no PII in response preview",
          not any(v in fimp.text for v in pii_values) and "penicillin" not in fj.get("preview", ""),
          str(len(pii_values)))
    fch = c.get("/patients/p0000/chart", params={"role": "team_a"}, headers=ha)
    ffields = (fch.json().get("fields") or {}) if fch.status_code == 200 else {}
    fvals = lambda k: {x.get("value") for x in ffields.get(k, [])}
    check("fhir import updates chart", fch.status_code == 200
          and "zuber syndrome" in fvals("diagnosis")
          and "metformin" in fvals("drug") and "2.9 cm" in fvals("size")
          and "right" in fvals("side") and "2026-12-15" in fvals("visit")
          and any("hemoglobin a1c 7.8" in str(x).lower() for x in fvals("lab")),
          json.dumps({k: len(ffields.get(k, [])) for k in ("diagnosis", "drug", "lab", "size", "side", "visit")}))
    frec = c.get("/audit/recent", params={"endpoint": "/ingest/fhir", "limit": 20}, headers=ho).json()
    check("fhir import audited", frec.get("n_matched", 0) >= 1
          and any(r.get("action") == "fhir_ingest"
                  and (r.get("fhir_import") or {}).get("n_fields") == 6
                  for r in frec.get("records", [])))
    ai_f = c.get("/audit/insights", headers=ho).json()
    check("audit insights count fhir imports", ai_f.get("fhir_imports", 0) >= 1
          and (ai_f.get("record_changes") or {}).get("fhir_imported", 0) >= 1,
          json.dumps({"imports": ai_f.get("fhir_imports"),
                      "changes": ai_f.get("record_changes")}))

# v2.6 live-note inventory, multi-subject fail-closed, request-body cap.
multi_bundle = {
    "resourceType": "Bundle", "type": "collection",
    "entry": [
        {"resource": {"resourceType": "Condition", "subject": {"reference": "Patient/p0000"},
                      "code": {"text": "asthma"}}},
        {"resource": {"resourceType": "Condition", "subject": {"reference": "Patient/p0050"},
                      "code": {"text": "diabetes"}}},
    ],
}
multi_resp = c.post("/ingest/fhir", headers=ha, json={
    "role": "team_a", "patient_id": "p0000", "bundle": multi_bundle})
check("fhir multi-subject bundle rejected 400", multi_resp.status_code == 400
      and "multiple subject references" in multi_resp.text,
      f"{multi_resp.status_code} {multi_resp.text[:160]}")
p0_notes = c.get("/patients/p0000/notes", params={"role": "team_a"}, headers=ha)
check("patient note inventory 200", p0_notes.status_code == 200, str(p0_notes.status_code))
if p0_notes.status_code == 200 and fid:
    pn = p0_notes.json()
    pn_by = {x.get("doc_id"): x for x in pn.get("notes", [])}
    check("note inventory lists FHIR import", pn.get("n_notes") == 1
          and pn.get("n_live_chunks") == fchunks
          and fid in pn_by
          and pn_by[fid].get("source") == "fhir_import"
          and pn_by[fid].get("doc_type") == "FHIR R4 import"
          and pn_by[fid].get("fhir_fields") == 6
          and bool(pn_by[fid].get("ingested_utc"))
          and bool(pn_by[fid].get("preview"))
          and set(pn_by[fid].get("chunk_ids") or []) == set(fj.get("chunk_ids") or []),
          json.dumps({"n": pn.get("n_notes"), "doc": pn_by.get(fid)}))
    fch_live = c.get("/patients/p0000/chart", params={"role": "team_a"}, headers=ha).json()
    live_chunks = [x for x in fch_live.get("chunks", []) if x.get("kind") == "ingested"]
    check("chart carries live note inventory + metadata",
          (fch_live.get("live_notes_summary") or {}).get("n_notes") == 1
          and any(x.get("doc_id") == fid for x in fch_live.get("live_notes", []))
          and live_chunks
          and all(x.get("doc_type") and x.get("source") == "fhir_import"
                  and x.get("ingested_utc") for x in live_chunks),
          json.dumps({"summary": fch_live.get("live_notes_summary"),
                      "chunks": len(live_chunks)}))
check("note inventory scope enforced",
      c.get("/patients/p0000/notes", params={"role": "team_b"}, headers=hb).status_code == 403
      and c.get("/patients/p0050/notes", params={"role": "team_a"}, headers=ha).status_code == 403)
big_resp = c.post("/ask", headers=ha, json={"role": "team_a", "question": "x" * 1100000})
check("oversized request body 413", big_resp.status_code == 413
      and "too large" in big_resp.text
      and big_resp.headers.get("x-content-type-options") == "nosniff",
      str(big_resp.status_code))

check("timed hold invalid ttl 400", c.post("/consents/hold", headers=ho, json={
    "patient_id": "p0000", "reason": "bad ttl", "ttl_minutes": 0}).status_code == 400)
th = c.post("/consents/hold", headers=ho, json={
    "patient_id": "p0000", "reason": "timed review", "ttl_minutes": 5})
check("timed hold placed with expiry", th.status_code == 200
      and th.json().get("hold", {}).get("ttl_minutes") == 5
      and bool(th.json().get("hold", {}).get("expires_utc"))
      and th.json().get("n_active") == 1 and th.json().get("n_scheduled") == 1
      and th.json().get("n_expired") == 0,
      json.dumps({"hold": th.json().get("hold"), "n_active": th.json().get("n_active")})
      if th.status_code == 200 else str(th.status_code))
cl = c.get("/consents", headers=ho).json()
check("consents lists timed hold", cl.get("n_scheduled") == 1
      and bool((cl.get("holds") or [{}])[0].get("expires_utc"))
      and isinstance(cl.get("expired"), list) and cl.get("n_expired") == 0)
check("timed hold blocks fhir import + preview",
      c.post("/ingest/fhir", headers=ha, json={
          "role": "team_a", "patient_id": "p0000", "bundle": fhir_bundle}).status_code == 403
      and c.post("/ingest/fhir/preview", headers=ha, json={
          "role": "team_a", "patient_id": "p0000", "bundle": fhir_bundle}).status_code == 403
      and c.get("/patients/p0000/notes", params={"role": "team_a"},
                headers=ha).status_code == 403)
threl = c.post("/consents/release", headers=ho, json={
    "patient_id": "p0000", "reason": "timed review released"})
check("timed hold released", threl.status_code == 200
      and threl.json().get("n_active") == 0 and threl.json().get("n_scheduled") == 0,
      str(threl.status_code))
if fid:
    fret = c.post(f"/notes/{fid}/retract", params={"role": "team_a"}, headers=ha)
    check("fhir imported note retractable", fret.status_code == 200
          and fret.json().get("n_removed", 0) == fchunks, str(fret.status_code))
    fch2 = c.get("/patients/p0000/chart", params={"role": "team_a"}, headers=ha).json()
    fdx2 = {x.get("value") for x in (fch2.get("fields") or {}).get("diagnosis", [])}
    check("fhir retract restores chart", "zuber syndrome" not in fdx2)
    pn_after = c.get("/patients/p0000/notes", params={"role": "team_a"}, headers=ha).json()
    check("note inventory clears after retract", pn_after.get("n_notes") == 0
          and pn_after.get("n_live_chunks") == 0,
          json.dumps({"n": pn_after.get("n_notes"), "chunks": pn_after.get("n_live_chunks")}))
grec2 = c.get("/audit/recent", params={"limit": 100}, headers=ho).json()
gacts = {r.get("action") for r in grec2.get("records", [])}
check("operator audit covers v2.4/v2.5 actions", {"fhir_export", "fhir_ingest", "consent_hold",
                                                  "consent_release", "access_ledger"} <= gacts,
      json.dumps(sorted(x for x in gacts if x)))

# v2.7 FHIR identity binding + monotonic live doc ids across retractions.
wrong_identity_bundle = {
    "resourceType": "Bundle", "type": "collection",
    "entry": [
        {"resource": {"resourceType": "Patient", "id": "p0050"}},
        {"resource": {"resourceType": "Condition",
                      "subject": {"reference": "Patient/p0050"},
                      "code": {"text": "asthma"}}},
    ],
}
f_audit_before = c.get("/audit/recent", params={"limit": 1}, headers=ho).json().get("n_total", 0)
f_wrong = c.post("/ingest/fhir", headers=ha, json={
    "role": "team_a", "patient_id": "p0000", "bundle": wrong_identity_bundle})
f_wrong_prev = c.post("/ingest/fhir/preview", headers=ha, json={
    "role": "team_a", "patient_id": "p0000", "bundle": wrong_identity_bundle})
f_audit_after = c.get("/audit/recent", params={"limit": 1}, headers=ho).json().get("n_total", 0)
check("fhir identity mismatch rejected 400",
      f_wrong.status_code == 400 and "not target patient_id" in f_wrong.text
      and f_wrong_prev.status_code == 400 and "not target patient_id" in f_wrong_prev.text
      and f_audit_after == f_audit_before,
      f"{f_wrong.status_code} audit {f_audit_before}->{f_audit_after}")

def _doc_seq(doc):
    tail = str(doc or "")[len("doc_ing_"):]
    return int(tail) if tail.isdigit() else -1

_note_after = ("Progress note. Visit date 2026-12-16. "
               "Treatment plan includes metoprolol. Lab summary: potassium 4.2.")
_new_ing = c.post("/ingest", headers=ha, json={
    "role": "team_a", "patient_id": "p0000", "text": _note_after})
check("post-retract ingest 200", _new_ing.status_code == 200, str(_new_ing.status_code))
_new_doc = _new_ing.json().get("doc_id") if _new_ing.status_code == 200 else ""
check("live doc id never reused after retract", bool(fid) and _new_doc != fid
      and _doc_seq(_new_doc) > _doc_seq(fid),
      f"old={fid} new={_new_doc}")
if _new_doc:
    _ret_new = c.post(f"/notes/{_new_doc}/retract", params={"role": "team_a"}, headers=ha)
    check("post-retract note retractable", _ret_new.status_code == 200, str(_ret_new.status_code))
_meta = json.loads((INDEX / "index_meta.json").read_text(encoding="utf-8"))
check("index_meta persists live doc high-water",
      _meta.get("last_live_doc_seq", 0) >= max(_doc_seq(fid), _doc_seq(_new_doc)),
      f"meta={_meta.get('last_live_doc_seq')} docs={fid},{_new_doc}")

# v2.8 operator-only deployments fail closed for role-scoped endpoints while
# operator keys still unlock audit/privacy views and UI login coherence.
op_only = TestClient(create_app(engine, agent, operator_keys={"op-only": "auditor"}))
h_oo = op_only.get("/health").json()
check("v2.8 operator-only health flags", h_oo.get("version") == "2.9.7"
      and h_oo.get("auth_required") is True and h_oo.get("role_auth") is False
      and h_oo.get("operator_auth") is True,
      json.dumps({"auth_required": h_oo.get("auth_required"),
                  "role_auth": h_oo.get("role_auth"),
                  "operator_auth": h_oo.get("operator_auth")}))
hoo = {"Authorization": "Bearer op-only"}
me_oo = op_only.get("/auth/me", headers=hoo)
check("v2.8 operator-only auth/me", me_oo.status_code == 200
      and me_oo.json().get("operator") is True and me_oo.json().get("auth_required") is True
      and me_oo.json().get("role_auth") is False,
      str(me_oo.status_code))
oo_blocked = [
    ("get", "/patients", {"params": {"role": "team_a"}}),
    ("get", "/patients/p0000/chart", {"params": {"role": "team_a"}}),
    ("get", "/patients/p0000/notes", {"params": {"role": "team_a"}}),
    ("get", "/examples", {"params": {"role": "team_a"}}),
    ("post", "/ask", {"json": {"role": "team_a",
                               "question": "What diagnosis is recorded for patient p0000?"}}),
    ("post", "/agent", {"json": {"role": "team_a", "question": "Summarize patient p0000"}}),
    ("post", "/cohort", {"json": {"role": "team_a"}}),
    ("post", "/retrieval/compare", {"json": {
        "role": "team_a", "question": "What diagnosis is recorded for patient p0000?"}}),
    ("post", "/ingest", {"json": {
        "role": "team_a", "patient_id": "p0000",
        "text": "Progress note. Visit date 2026-12-21. Treatment plan includes aspirin."}}),
    ("get", "/consults", {"params": {"role": "team_a"}}),
    ("post", "/consults", {"json": {
        "role": "team_a", "patient_id": "p0000", "to_role": "team_b"}}),
    ("post", "/search", {"json": {"query": "patient p0000", "role": "team_a"}}),
]
check("v2.8 operator-only role endpoints fail closed",
      all(getattr(op_only, m)(p, **kw).status_code == 403 for m, p, kw in oo_blocked)
      and all(getattr(op_only, m)(p, headers=hoo, **kw).status_code == 403
              for m, p, kw in oo_blocked),
      str(len(oo_blocked)))
check("v2.8 operator-only roles gating",
      op_only.get("/roles").status_code == 403
      and op_only.get("/roles", headers=hoo).status_code == 200)
ps_oo = op_only.get("/privacy/status", headers=hoo)
check("v2.8 operator-only privacy status",
      ps_oo.status_code == 200
      and ps_oo.json().get("access_control", {}).get("mode") == "operator_keys"
      and ps_oo.json().get("access_control", {}).get("operator_keys") == 1
      and ps_oo.json().get("index_stats_scope") == "global"
      and ps_oo.json().get("viewer", {}).get("mode") == "operator",
      str(ps_oo.status_code))
check("v2.8 operator-only audit/metrics/consents",
      op_only.get("/audit/recent").status_code == 403
      and op_only.get("/audit/recent", headers=hoo).status_code == 200
      and op_only.get("/audit/verify", headers=hoo).status_code == 200
      and op_only.get("/metrics", headers=hoo).status_code == 200
      and op_only.get("/consents", headers=hoo).status_code == 200)

# v2.9.2: knowledge-key-only deployments fail closed for clinical/operator
# endpoints, force the /search header fallback off, and still serve /search.
kn_only = TestClient(create_app(engine, agent,
                                knowledge_keys={"kn-only": "team_a"},
                                allow_role_header=True))
h_kn = kn_only.get("/health").json()
check("v2.9.2 knowledge-only health flags", h_kn.get("version") == "2.9.7"
      and h_kn.get("auth_required") is True and h_kn.get("role_auth") is False
      and h_kn.get("operator_auth") is False and h_kn.get("knowledge_auth") is True
      and h_kn.get("knowledge_library", {}).get("role_header_allowed") is False,
      json.dumps({"auth_required": h_kn.get("auth_required"),
                  "knowledge_auth": h_kn.get("knowledge_auth")}))
kn_ha = {"Authorization": "Bearer kn-only"}
kn_blocked = [
    ("post", "/ask", {"json": {"role": "team_a",
                               "question": "What diagnosis is recorded for patient p0000?"}}),
    ("post", "/agent", {"json": {"role": "team_a", "question": "Summarize patient p0000"}}),
    ("get", "/examples", {"params": {"role": "team_a"}}),
    ("get", "/patients", {"params": {"role": "team_a"}}),
    ("get", "/roles", {}),
    ("get", "/privacy/status", {}),
    ("get", "/audit/recent", {}),
    ("get", "/audit/verify", {}),
    ("get", "/metrics", {}),
    ("get", "/consents", {}),
]
check("v2.9.2 knowledge-only clinical/operator routes fail closed",
      all(getattr(kn_only, m)(p, **kw).status_code == 403 for m, p, kw in kn_blocked)
      and all(getattr(kn_only, m)(p, headers=kn_ha, **kw).status_code == 403
              for m, p, kw in kn_blocked),
      str(len(kn_blocked)))
kn_search = kn_only.post("/search", headers=kn_ha,
                         json={"query": "multiple sclerosis", "top_k": 3})
kn_header = kn_only.post("/search", headers={"X-MedVault-Role": "team_a"},
                         json={"query": "multiple sclerosis"})
check("v2.9.2 knowledge-only /search bearer only",
      kn_search.status_code == 200 and isinstance(kn_search.json(), list)
      and bool(kn_search.json()) and kn_header.status_code == 403,
      f"bearer={kn_search.status_code} header={kn_header.status_code}")

# v2.9.0: chart/notes reads are audited, access ledger sees them, and CSP is set.
_chart_281 = c.get("/patients/p0050/chart", params={"role": "team_b"}, headers=hb)
check("v2.9.0 chart read audit_id",
      _chart_281.status_code == 200 and bool(_chart_281.json().get("audit_id")),
      str(_chart_281.status_code))
_notes_281 = c.get("/patients/p0050/notes", params={"role": "team_b"}, headers=hb)
check("v2.9.0 notes read audit_id",
      _notes_281.status_code == 200 and bool(_notes_281.json().get("audit_id")),
      str(_notes_281.status_code))
_ledger_281 = c.get("/patients/p0050/access-ledger", headers=ho).json()
_acts_281 = {r.get("action") for r in _ledger_281.get("records", [])}
check("v2.9.0 chart/notes reads visible in access ledger",
      {"chart_view", "notes_view"} <= _acts_281,
      ",".join(sorted(str(a) for a in _acts_281 if a in ("chart_view", "notes_view"))))
_csp_281 = c.get("/health").headers.get("content-security-policy", "")
check("v2.9.0 CSP + permissions headers",
      "default-src 'self'" in _csp_281 and "connect-src 'self'" in _csp_281
      and "camera=()" in c.get("/health").headers.get("permissions-policy", ""),
      _csp_281[:60])

class BadNumberLLM:
    name = "bad-number-v293"

    def chat(self, system, user, max_new_tokens=220):
        return ("The patient has stage II breast carcinoma with hemoglobin A1c 9.9 "
                "[doc_0022_1__0].")


_old_llm = engine.llm
engine.llm = BadNumberLLM()
nr = c.post("/ask", headers=ha,
            json={"role": "team_a",
                  "question": "What is the hemoglobin A1c for patient p0022?"})
engine.llm = _old_llm
nf = nr.json()
check("v2.9.3 ungrounded number withheld with deterministic fallback",
      nr.status_code == 200 and nf.get("numeric_fallback") is True
      and nf.get("generation_backend") == "deterministic_extractive"
      and "9.9" not in nf.get("answer", "")
      and "9.9" in (nf.get("guard", {}).get("unsupported_numbers") or [])
      and bool(nf.get("citations")),
      f"status={nr.status_code} fallback={nf.get('numeric_fallback')} "
      f"bad={nf.get('guard', {}).get('unsupported_numbers')}")
check("v2.9.3 UI numeric fallback badge",
      "numeric fallback · unverified number withheld" in c.get("/").text)


class BadAssertionLLM:
    name = "bad-assertion-v294"

    def chat(self, system, user, max_new_tokens=220):
        return ("The lesion is on the right side and the patient takes metformin "
                "[doc_0022_1__0].")


engine.llm = BadAssertionLLM()
ar = c.post("/ask", headers=ha,
            json={"role": "team_a",
                  "question": "What is the lesion side and medication for patient p0022?"})
engine.llm = _old_llm
af = ar.json()
_conf_types = {x.get("type") for x in (af.get("guard", {}).get("clinical_conflicts") or [])}
check("v2.9.4 laterality/drug contradiction withheld",
      ar.status_code == 200 and af.get("assertion_fallback") is True
      and af.get("generation_backend") == "deterministic_extractive"
      and {"laterality", "drug"} <= _conf_types
      and "left" in af.get("answer", "").lower()
      and "empagliflozin" in af.get("answer", "").lower()
      and "right" not in af.get("answer", "").lower()
      and "metformin" not in af.get("answer", "").lower()
      and bool(af.get("citations")),
      f"status={ar.status_code} fallback={af.get('assertion_fallback')} "
      f"conflicts={sorted(str(x) for x in _conf_types)}")


class FalseNegativeLLM:
    name = "false-negative-v294"

    def chat(self, system, user, max_new_tokens=220):
        return "Not documented in the authorized records. [doc_0022_1__0]"


engine.llm = FalseNegativeLLM()
sr = c.post("/ask", headers=ha,
            json={"role": "team_a",
                  "question": "What is the hemoglobin A1c for patient p0022?"})
engine.llm = _old_llm
sf = sr.json()
check("v2.9.4 false 'not documented' restored from structured chart field",
      sr.status_code == 200 and sf.get("structured_recovery") is True
      and sf.get("generation_backend") == "deterministic_extractive"
      and "1.3" in sf.get("answer", "")
      and "a1c" in sf.get("answer", "").lower()
      and "not documented" not in sf.get("answer", "").lower()
      and bool(sf.get("citations")),
      f"status={sr.status_code} recovery={sf.get('structured_recovery')} "
      f"answer={str(sf.get('answer'))[:90]!r}")

_ui294 = c.get("/").text
check("v2.9.4 UI assertion + structured-recovery badges",
      "assertion fallback · unverified clinical claim withheld" in _ui294
      and "structured recovery · record value shown" in _ui294)


class AdaptiveClaimLLM:
    name = "adaptive-claim-v296"

    def chat(self, system, user, max_new_tokens=220):
        return "Treatment with eliglustat is documented [doc_0022_0__0]."


engine.llm = AdaptiveClaimLLM()
avr = c.post("/ask", headers=ha,
             json={"role": "team_a",
                   "question": "What is the diagnosis for patient p0022?"})
engine.llm = _old_llm
avf = avr.json()
_adaptive = [x for x in (avf.get("guard", {}).get("clinical_conflicts") or [])
             if x.get("type") == "adaptive_claim"]
check("v2.9.6 evidence-adaptive out-of-vocabulary assertion withheld",
      avr.status_code == 200 and avf.get("assertion_fallback") is True
      and avf.get("generation_backend") == "deterministic_extractive"
      and any("eliglustat" in (x.get("missing") or []) for x in _adaptive)
      and "eliglustat" not in avf.get("answer", "").lower()
      and "carcinoma" in avf.get("answer", "").lower()
      and bool(avf.get("citations")),
      f"status={avr.status_code} fallback={avf.get('assertion_fallback')} "
      f"conflicts={[x.get('type') for x in avf.get('guard', {}).get('clinical_conflicts') or []]}")


class FlexibleAdaptiveLLM:
    name = "adaptive-flex-v296"

    def chat(self, system, user, max_new_tokens=220):
        return "The patient is on trientine [doc_0022_0__0]."


engine.llm = FlexibleAdaptiveLLM()
fvr = c.post("/ask", headers=ha,
             json={"role": "team_a",
                   "question": "What is the diagnosis for patient p0022?"})
engine.llm = _old_llm
fvf = fvr.json()
_flex = [x for x in (fvf.get("guard", {}).get("clinical_conflicts") or [])
         if x.get("type") == "adaptive_claim"]
check("v2.9.6 flexible medication frame withheld as adaptive_claim",
      fvr.status_code == 200 and fvf.get("assertion_fallback") is True
      and fvf.get("generation_backend") == "deterministic_extractive"
      and any("trientine" in (x.get("missing") or []) for x in _flex)
      and "trientine" not in fvf.get("answer", "").lower()
      and "carcinoma" in fvf.get("answer", "").lower()
      and bool(fvf.get("citations")),
      f"status={fvr.status_code} fallback={fvf.get('assertion_fallback')} "
      f"conflicts={[x.get('type') for x in fvf.get('guard', {}).get('clinical_conflicts') or []]}")

av_final = c.get("/audit/verify", headers=ho).json()
check("v2.9.2 audit chain valid", av_final.get("ok") is True and av_final.get("violations") == [],
      f"n={av_final.get('n')} violations={av_final.get('violations')}")

print("SUMMARY", sum(1 for _, ok, _ in checks if ok), "/", len(checks))
if not all(ok for _, ok, _ in checks):
    raise SystemExit(1)
print("SMOKE_V296_PASS")
print("WORK", WORK)