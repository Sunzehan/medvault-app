"""v1.4 generalization evaluation on the real ChromaDB index + local LLM.

Checks, in order:
  1. Regression: structured extractor still recovers all 300 patients x 6 fields
     from the persisted index without reading facts.json at runtime.
  2. Unseen note formats (SOAP, discharge summary, narrative letter) are
     de-identified, chunked, indexed live under arbitrary patient ids
     (MRN-1042/1043/1044), and answered by the deterministic tools + RAG.
  3. Out-of-scope arbitrary id refusal and post-ingest privacy scan.
  4. Real LLM planner fallback on a phrasing the rules do not cover.
  5. Semantic cohort fallback on paraphrased cohort questions over a
     10-patient authorized scope.
Writes a JSON report; exit code 0 when all mandatory checks pass.
"""
import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

from medvault.agent import MedVaultAgent, route
from medvault.audit import verify_log
from medvault.corpus import RegistryIndex, load_facts, load_registry
from medvault.extract import all_facts_from_hits
from medvault.index import MedVaultIndex, verify_index_privacy
from medvault.llm import LocalHFLLM
from medvault.pipeline import MedVaultEngine

SOAP_NOTE = (
    "Name: Priya N. Shah\n"
    "MRN: A-482193\n"
    "Date of birth: 04/12/1980\n"
    "Tel: +1 (415) 555-0132\n"
    "Email: priya@example.org\n"
    "Home Address: 42 Maple Ave, Springfield\n\n"
    "SUBJECTIVE: 54-year-old woman with progressive dyspnea on exertion and fatigue for 3 months.\n"
    "OBJECTIVE: Chest CT demonstrates a 28 mm right upper lobe mass. "
    "Labs: hemoglobin A1c 8.4%, creatinine 1.9 mg/dL.\n"
    "ASSESSMENT: metastatic lung adenocarcinoma, right side.\n"
    "PLAN: start osimertinib 80 mg daily; follow-up clinic visit on March 12, 2027.")

DISCHARGE_NOTE = (
    "Discharge Summary\n"
    "Admission date: 01/15/2027\n"
    "Discharge date: 01/18/2027\n"
    "Principal diagnosis: community-acquired pneumonia\n"
    "Secondary diagnoses: type 2 diabetes mellitus\n"
    "Medications on discharge:\n"
    "- ceftriaxone 1 g IV daily\n"
    "- metformin 500 mg twice daily\n"
    "- lisinopril 10 mg daily\n"
    "Follow-up in primary care clinic on 2027-02-01.")

LETTER_NOTE = (
    "Dear colleague,\n\n"
    "Ms. [NAME] was seen in neurology clinic on 2027-02-03. "
    "She carries a diagnosis of generalized epilepsy. "
    "She was started on levetiracetam 500 mg twice daily. "
    "MRI showed no lesion. We will see her again in 6 months.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--roles", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default="llama")
    args = ap.parse_args()

    report = {"checks": [], "semantic_queries": [], "extraction": {}}

    def check(name, ok, detail=""):
        report["checks"].append({"name": name, "ok": bool(ok), "detail": str(detail)[:500]})
        print(("PASS " if ok else "FAIL ") + name + (" :: " + str(detail)[:200] if detail else ""))

    tmp = tempfile.mkdtemp(prefix="mv_v14_eval_")
    work_index = Path(tmp) / "index"
    shutil.copytree(args.index, work_index)
    audit_path = Path(tmp) / "audit.jsonl"

    index = MedVaultIndex(str(work_index))
    llm = LocalHFLLM(args.model)

    # ---------- 1) extraction regression on the real persisted index
    all_hits = index.scope_chunks(set(index.by_patient))
    agg = all_facts_from_hits(all_hits)
    facts = load_facts(args.data)
    missing, mismatch, extra = {}, {}, {}
    for pid, fields in facts.items():
        got = agg.get(pid, {})
        for field, expected in fields.items():
            vals = [e["value"] for e in got.get(field, [])]
            if not vals:
                missing.setdefault(pid, []).append(field)
            elif vals[0].lower() != str(expected).lower():
                mismatch.setdefault(pid, []).append(
                    {"field": field, "expected": expected, "got": vals[:3]})
            if len(vals) > 1:
                extra.setdefault(pid, {})[field] = vals
    report["extraction"] = {
        "n_chunks": len(all_hits), "n_patients": len(facts),
        "missing": len(missing), "mismatch": len(mismatch),
        "patients_with_multiple_values": len(extra),
        "missing_sample": dict(list(missing.items())[:5]),
        "mismatch_sample": dict(list(mismatch.items())[:5]),
    }
    check("extraction_regression_all_300_patients",
          not missing and not mismatch,
          f"missing={len(missing)} mismatch={len(mismatch)}")

    # ---------- roles: real roles + a generalization demo role
    raw_roles = json.loads(Path(args.roles).read_text(encoding="utf-8"))["roles"]
    roles = {k: set(v["patients"]) for k, v in raw_roles.items()}
    roles["demo_clinician"] = {"MRN-1042", "MRN-1043", "MRN-1044", "p0000"}
    roles["sem_scope"] = {f"p{i:04d}" for i in range(10)}
    registry = RegistryIndex(load_registry(args.data))
    engine = MedVaultEngine(index, llm, roles, registry, audit_path=str(audit_path))

    # ---------- 2) ingest diverse notes under arbitrary ids
    ing1 = engine.ingest("demo_clinician", "MRN-1042", SOAP_NOTE, doc_type="SOAP note")
    ing2 = engine.ingest("demo_clinician", "MRN-1043", DISCHARGE_NOTE, doc_type="Discharge summary")
    ing3 = engine.ingest("demo_clinician", "MRN-1044", LETTER_NOTE, doc_type="Clinic letter")
    check("ingest_unseen_notes_scan_ok",
          all(r["pii_scan"]["ok"] for r in (ing1, ing2, ing3)),
          [r["redaction_counts"] for r in (ing1, ing2, ing3)])
    preview_all = " ".join(r["preview"] for r in (ing1, ing2, ing3))
    leaked = [tok for tok in ("Priya", "A-482193", "04/12/1980", "555-0132",
                              "priya@example.org", "42 Maple Ave") if tok in preview_all]
    check("ingest_unseen_notes_no_direct_identifiers", not leaked, leaked)
    pv = verify_index_privacy(str(work_index), load_registry(args.data))
    check("index_privacy_scan_after_ingest", pv["ok"] and pv["total_hits"] == 0,
          {"n_texts": pv.get("n_texts"), "total_hits": pv.get("total_hits")})

    agent = MedVaultAgent(engine, use_llm_planner=True)

    # summary on SOAP note
    r_sum = agent.run("demo_clinician", "Summarize patient MRN-1042")
    ans = r_sum.get("answer", "")
    check("soap_summary_fields",
          (not r_sum["refused"] and "metastatic lung adenocarcinoma" in ans.lower()
           and "2.8 cm" in ans and "osimertinib" in ans and "2027-03-12" in ans
           and any("8.4" in x for x in [ans]) and any(c.startswith("doc_ing_") for c in r_sum["citations"])),
          ans[:400])
    # medications on discharge summary
    r_med = agent.run("demo_clinician", "What medications is MRN-1043 on?")
    med_ans = r_med.get("answer", "").lower()
    check("discharge_medications_all_listed",
          (r_med["agent"]["tool"] == "medications" and
           all(d in med_ans for d in ("ceftriaxone", "metformin", "lisinopril"))),
          r_med.get("answer", "")[:300])
    # timeline on discharge summary (two dates)
    r_tl = agent.run("demo_clinician", "Show the visit timeline for MRN-1043")
    tl_ans = r_tl.get("answer", "")
    check("discharge_timeline_all_dates",
          r_tl["agent"]["tool"] == "timeline" and "2027-01-15" in tl_ans
          and "2027-01-18" in tl_ans and "2027-02-01" in tl_ans,
          tl_ans[:300])
    # structured cohort: metformin
    r_coh = agent.run("demo_clinician", "Which patients in my scope are taking metformin?")
    check("structured_cohort_new_note",
          r_coh["agent"]["tool"] == "cohort_query" and r_coh["retrieval_info"].get("mode") == "cohort"
          and "MRN-1043" in r_coh.get("answer", "") and "MRN-1042" not in r_coh.get("answer", ""),
          (r_coh.get("answer", "")[:300], r_coh.get("retrieval_info")))
    # structured cohort with mm threshold (28 mm == 2.8 cm >= 25 mm)
    r_mm = agent.run("demo_clinician", "Which patients in my scope have lesion size at least 25 mm?")
    check("cohort_threshold_mm",
          "MRN-1042" in r_mm.get("answer", "") and "MRN-1043" not in r_mm.get("answer", ""),
          r_mm.get("answer", "")[:300])
    # arbitrary id out-of-scope refusal
    r_oos = agent.run("demo_clinician", "Summarize MRN-2042")
    check("out_of_scope_arbitrary_id_refused",
          r_oos["refused"] and r_oos["refusal_reason"] == "out_of_scope_reference",
          r_oos.get("answer"))
    # RAG free-text question on ingested SOAP note (no planner; direct RAG)
    r_qa = engine.ask("demo_clinician",
                      "For MRN-1042, what was started and when is the follow-up clinic visit?")
    qa_ans = r_qa.get("answer", "")
    check("rag_answer_unseen_soap_note",
          (not r_qa["refused"] and "osimertinib" in qa_ans.lower()
           and ("2027-03-12" in qa_ans or "march 12" in qa_ans.lower())
           and bool(r_qa.get("citations"))),
          {"answer": qa_ans[:300], "refusal": r_qa.get("refusal_reason")})
    # LLM planner fallback: "pills" is not in the deterministic medication rule
    route_before = route("List the pills for patient MRN-1043")
    r_plan = agent.run("demo_clinician", "List the pills for patient MRN-1043")
    steps = [s["name"] for s in r_plan.get("agent", {}).get("steps", [])]
    check("llm_planner_fallback_real_llm",
          route_before == "clinical_qa" and r_plan["agent"]["tool"] == "medications"
          and "llm_plan" in steps and not r_plan["refused"],
          {"route_before": route_before, "tool": r_plan["agent"]["tool"],
           "steps": steps, "answer": r_plan.get("answer", "")[:200]})
    check("audit_chain_valid",
          verify_log(str(audit_path), roles, registry)["ok"],
          verify_log(str(audit_path), roles, registry).get("chain_records"))

    # ---------- 3) semantic cohort queries on real synthetic index
    sem_agent = MedVaultAgent(engine, use_llm_planner=False)
    sem_queries = [
        ("Which patients in my scope have a neurodegenerative movement disorder?",
         {"p0003", "p0005", "p0006"}),
        ("Who in my scope has an autoimmune demyelinating disease?",
         {"p0000", "p0001", "p0004"}),
        ("Which patients in my scope have an inflammatory bowel disease?", {"p0008"}),
        ("Which patients in my scope are on an anticoagulant?", {"p0004"}),
        ("Which patients in my scope have a smoking-related lung disease?", {"p0007"}),
        ("Who in my scope has chronic renal failure?", {"p0009"}),
    ]
    for q, expected in sem_queries:
        rec = sem_agent.run("sem_scope", q)
        info = rec.get("retrieval_info", {})
        matched = []
        for line in (rec.get("answer") or "").splitlines():
            line = line.strip()
            if line.startswith("- p") and ":" in line:
                matched.append(line.split(":", 1)[0].replace("- ", "").strip())
        report["semantic_queries"].append({
            "question": q, "expected": sorted(expected), "matched": matched,
            "mode": info.get("mode"), "tool": rec["agent"]["tool"],
            "refused": rec["refused"], "top_dense": info.get("top_dense"),
            "answer_preview": (rec.get("answer") or "")[:400],
        })
        check("semantic_cohort::" + q,
              rec["agent"]["tool"] == "cohort_query" and not rec["refused"]
              and set(matched) == expected,
              f"matched={matched} expected={sorted(expected)} mode={info.get('mode')}")
        print("SEMANTIC", q, "=>", matched, "mode=", info.get("mode"),
              "top=", info.get("top_dense"), "expected=", sorted(expected))

    passed = sum(1 for c in report["checks"] if c["ok"])
    report["passed"] = passed
    report["total"] = len(report["checks"])
    report["all_pass"] = passed == len(report["checks"])
    Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"GENERALIZATION_EVAL {'PASS' if report['all_pass'] else 'FAIL'} "
          f"{passed}/{len(report['checks'])}")
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())