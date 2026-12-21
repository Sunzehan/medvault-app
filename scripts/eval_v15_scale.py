"""v1.5 scale evaluation: full-scope semantic cohort on 50 and 300 patients.

For each paraphrased cohort question, v1.5 asks the local LLM for concrete
condition/drug filter terms, deterministically scans EVERY authorized patient,
then asks an isolated YES/NO verifier about each matched candidate.  This
script checks exact set equality against the known synthetic facts on both a
50-patient role scope and the full 300-patient scope, and records latency.
"""
import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

from medvault.agent import MedVaultAgent
from medvault.audit import verify_log
from medvault.corpus import RegistryIndex, load_facts, load_registry
from medvault.index import MedVaultIndex
from medvault.llm import LocalHFLLM
from medvault.pipeline import MedVaultEngine

CASES = [
    ("neurodegenerative",
     "Which patients in my scope have a neurodegenerative movement disorder?",
     "diagnosis", "parkinson disease"),
    ("autoimmune_demyelinating",
     "Who in my scope has an autoimmune demyelinating disease?",
     "diagnosis", "multiple sclerosis"),
    ("ibd",
     "Which patients in my scope have an inflammatory bowel disease?",
     "diagnosis", "ulcerative colitis"),
    ("anticoagulant",
     "Which patients in my scope are on an anticoagulant?",
     "drug", "apixaban"),
    ("smoking_lung",
     "Which patients in my scope have a smoking-related lung disease?",
     "diagnosis", "copd gold stage 2"),
    ("chronic_renal",
     "Who in my scope has chronic renal failure?",
     "diagnosis", "chronic kidney disease stage 3"),
]


def parse_matched(answer):
    out = []
    for line in (answer or "").splitlines():
        line = line.strip()
        if line.startswith("- p") and ":" in line:
            pid = line.split(":", 1)[0].replace("- ", "").strip()
            if pid not in out:
                out.append(pid)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--roles", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default="llama")
    args = ap.parse_args()

    facts = load_facts(args.data)
    raw_roles = json.loads(Path(args.roles).read_text(encoding="utf-8"))["roles"]
    roles = {k: set(v["patients"]) for k, v in raw_roles.items()}
    team_a = set(roles.get("team_a") or sorted(facts)[:50])
    all300 = set(facts)
    roles = {"team_a": team_a, "all300": all300}

    index = MedVaultIndex(str(args.index))
    registry = RegistryIndex(load_registry(args.data))
    llm = LocalHFLLM(args.model)
    tmp = tempfile.mkdtemp(prefix="mv_v15_eval_")
    audit_path = str(Path(tmp) / "audit.jsonl")
    engine = MedVaultEngine(index, llm, roles, registry, audit_path=audit_path)
    agent = MedVaultAgent(engine, use_llm_planner=False, use_llm_semantic=True)

    report = {"scopes": {"team_a": len(team_a), "all300": len(all300)},
              "n_chunks": len(index.ids), "runs": [], "checks": []}

    def check(name, ok, detail=""):
        report["checks"].append({"name": name, "ok": bool(ok), "detail": str(detail)[:500]})
        print(("PASS " if ok else "FAIL ") + name + (" :: " + str(detail)[:220] if detail else ""))

    for scope_name, scope in (("team_a", team_a), ("all300", all300)):
        for key, question, field, target in CASES:
            expected = sorted(pid for pid in scope
                              if str((facts.get(pid) or {}).get(field, "")).lower() == target)
            t0 = time.perf_counter()
            rec = agent.run(scope_name, question)
            ms = round((time.perf_counter() - t0) * 1000.0, 1)
            info = rec.get("retrieval_info", {})
            # The rendered blocks are built from authorized hits; parse ids.
            matched = sorted(parse_matched(rec.get("answer")))
            selected_info = sorted(info.get("llm_selected") or [])
            ok = (rec["agent"]["tool"] == "cohort_query" and not rec["refused"]
                  and matched == expected and (not selected_info or selected_info == expected)
                  and set(matched) <= scope and bool(rec.get("citations")))
            report["runs"].append({
                "scope": scope_name, "case": key, "question": question,
                "expected_n": len(expected), "matched_n": len(matched),
                "exact_match": matched == expected,
                "expected": expected, "matched": matched,
                "mode": info.get("mode"), "semantic_path": info.get("semantic_path"),
                "llm_candidates": info.get("llm_candidates"),
                "expanded_target": info.get("llm_expanded_target"),
                "expanded_terms": info.get("llm_expanded_terms"),
                "latency_ms": ms,
                "citations_n": len(rec.get("citations") or []),
                "answer_preview": (rec.get("answer") or "")[:300],
            })
            check(f"{scope_name}::{key}", ok,
                  f"matched={len(matched)}/{len(expected)} path={info.get('semantic_path')} "
                  f"cands={info.get('llm_candidates')} ms={ms}")

    v = verify_log(audit_path, roles, registry)
    check("audit_chain_valid", v.get("ok"), v.get("chain_records"))
    passed = sum(1 for c in report["checks"] if c["ok"])
    report["passed"] = passed
    report["total"] = len(report["checks"])
    report["all_pass"] = passed == len(report["checks"])
    Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False),
                              encoding="utf-8")
    print(f"SCALE_EVAL {'PASS' if report['all_pass'] else 'FAIL'} "
          f"{passed}/{len(report['checks'])}")
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())