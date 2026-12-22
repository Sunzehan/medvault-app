"""MedVault command line entry point.

  python -m medvault build-index            # chunk + embed + build ChromaDB
  python -m medvault make-roles             # write roles.json (role -> patient scope)
  python -m medvault ask --role team_a -q "..."     # one-shot question (RAG)
  python -m medvault agent --role team_a -q "..."   # one-shot agent run (plan + tool + trace)
  python -m medvault serve                  # REST API + local web UI (FastAPI)
  python -m medvault verify-audit           # verify audit log invariants
  python -m medvault verify-index           # scan persisted ChromaDB for direct identifiers
  python -m medvault export-collection      # zip ChromaDB index + checksum manifest
  python -m medvault export-yankee          # Yankee AI v2 collection export (manifest + JSONL vectors + files)
  python -m medvault export-golden          # export JSONL golden QA set
  python -m medvault selftest               # deterministic + end-to-end checks
  python -m medvault benchmark              # reproducible ChromaDB optimisation benchmark
"""
import argparse
import json
import os
from pathlib import Path

from . import paths


def _default_data():
    return str(paths.DATA_DIR)


def _default_index():
    return str(paths.INDEX_DIR)


def _default_roles():
    return str(paths.ROLES_FILE)


def _default_audit():
    return str(paths.AUDIT_LOG)


def _load_roles_ensure(roles_path, data_dir):
    from .corpus import load_facts, patient_ids
    from .roles import load_roles, write_roles
    p = Path(roles_path)
    if not p.exists():
        allp = patient_ids(load_facts(data_dir))
        write_roles(allp, p)
        print(f"[medvault] wrote roles file: {p}", file=__import__("sys").stderr)
    roles, raw = load_roles(p)
    return roles, raw


def _load_engine(args, llm_url=None, default_model_name="medvault-llama3-8b"):
    from .corpus import RegistryIndex, load_registry
    from .index import MedVaultIndex
    from .llm import LocalHFLLM, OpenAICompatLLM
    from .pipeline import MedVaultEngine

    roles, _ = _load_roles_ensure(args.roles, args.data)
    registry = RegistryIndex(load_registry(args.data))
    index = MedVaultIndex(args.index)
    if llm_url:
        llm = OpenAICompatLLM(llm_url, model=getattr(args, "model_name", None) or default_model_name)
    else:
        llm = LocalHFLLM(getattr(args, "model", "llama"))
    audit = None if getattr(args, "no_audit", False) else args.audit_log
    consent_path = os.environ.get("MEDVAULT_CONSENT_FILE", "").strip() or None
    if consent_path is None and audit:
        consent_path = str(Path(audit).with_name("consents.json"))
    consent_store = None
    if consent_path:
        from .consent import ConsentStore
        consent_store = ConsentStore(consent_path)
    return MedVaultEngine(index, llm, roles, registry, audit_path=audit,
                          min_dense_sim=getattr(args, "min_sim", 0.30),
                          consent_store=consent_store)


def cmd_build_index(args):
    from .index import build_index
    meta = build_index(args.data, args.index, collection=args.collection,
                       embed_model=args.embed_model, device=args.device)
    print(json.dumps(meta, indent=2))


def cmd_make_roles(args):
    from .corpus import load_facts, patient_ids
    from .roles import write_roles
    allp = patient_ids(load_facts(args.data))
    data = write_roles(allp, args.roles)
    print(json.dumps({"n_roles": len(data["roles"]),
                      "roles": {k: len(v["patients"]) for k, v in data["roles"].items()},
                      "path": args.roles}, indent=2))


def cmd_ask(args):
    engine = _load_engine(args, llm_url=args.llm_url or None)
    rec = engine.ask(args.role, args.question, k=args.k, rerank=args.rerank,
                     write_audit=not args.no_audit)
    print(json.dumps(rec, indent=2, ensure_ascii=False))


def cmd_agent(args):
    from .agent import MedVaultAgent
    engine = _load_engine(args, llm_url=args.llm_url or None)
    agent = MedVaultAgent(engine)
    rec = agent.run(args.role, args.question)
    print(json.dumps(rec, indent=2, ensure_ascii=False))


def cmd_benchmark(args):
    from .bench import format_tables, run_benchmark
    res = run_benchmark(args.data, args.index, n=args.n, seed=args.seed,
                        device=args.device, out=args.out,
                        hnsw=not getattr(args, "no_hnsw", False))
    print(format_tables(res))


def _is_loopback_host(host):
    return str(host or "").strip().lower() in ("127.0.0.1", "localhost", "::1")


def cmd_serve(args):
    import uvicorn
    from .agent import MedVaultAgent, SessionStore
    from .consults import ConsultStore
    from .knowledge import parse_key_map
    from .server import create_app
    engine = _load_engine(args, llm_url=args.llm_url)
    agent = MedVaultAgent(engine)
    role_keys = parse_key_map(os.environ.get("MEDVAULT_ROLE_KEYS", ""))
    operator_keys = parse_key_map(os.environ.get("MEDVAULT_OPERATOR_KEYS", ""))
    knowledge_keys = parse_key_map()
    if not (role_keys or operator_keys or knowledge_keys) and not _is_loopback_host(args.host):
        raise SystemExit(
            "refusing to bind the keyless demo server to a non-loopback host "
            f"({args.host!r}); configure MEDVAULT_ROLE_KEYS / MEDVAULT_OPERATOR_KEYS / "
            "MEDVAULT_KNOWLEDGE_KEYS or bind 127.0.0.1")
    session_path = (args.session_file or os.environ.get("MEDVAULT_SESSION_FILE", "")
                    or (str(Path(args.audit_log).with_name("sessions.json"))
                        if args.audit_log and not args.no_audit else ""))
    sessions = SessionStore(path=session_path, ttl_seconds=args.session_ttl)
    consult_path = (getattr(args, "consult_file", "")
                    or os.environ.get("MEDVAULT_CONSULT_FILE", "")
                    or (str(Path(args.audit_log).with_name("consults.json"))
                        if args.audit_log and not args.no_audit else ""))
    consult_store = ConsultStore(path=consult_path)
    allow_role_header = os.environ.get("MEDVAULT_ALLOW_ROLE_HEADER", "0").strip().lower() in (
        "1", "true", "yes", "on")
    app = create_app(engine, agent, knowledge_keys=knowledge_keys, role_keys=role_keys,
                     session_store=sessions, allow_role_header=allow_role_header,
                     consult_store=consult_store, operator_keys=operator_keys)
    uvicorn.run(app, host=args.host, port=args.port)


def cmd_ingest(args):
    engine = _load_engine(args, llm_url=args.llm_url or None)
    text = args.text
    if args.file:
        text = Path(args.file).read_text(encoding="utf-8")
    if not (text or "").strip():
        raise SystemExit("provide --text or --file")
    rec = engine.ingest(args.role, args.patient, text, doc_type=args.doc_type,
                        source="cli")
    print(json.dumps(rec, indent=2, ensure_ascii=False))


def cmd_retract(args):
    engine = _load_engine(args, llm_url=args.llm_url or None)
    rec = engine.retract_note(args.role, args.doc_id)
    print(json.dumps(rec, indent=2, ensure_ascii=False))


def cmd_verify_audit(args):
    from .audit import verify_log
    from .corpus import RegistryIndex, load_registry
    roles, _ = _load_roles_ensure(args.roles, args.data)
    registry = RegistryIndex(load_registry(args.data))
    res = verify_log(args.log, roles, registry,
                     expected_head=getattr(args, "expected_head", None),
                     min_records=getattr(args, "min_records", None))
    print(json.dumps({**res, "violations": res["violations"][:20]}, indent=2))


def cmd_verify_index(args):
    from .corpus import load_registry
    from .index import verify_index_privacy
    reg = load_registry(args.data) if Path(args.data, "registry.json").exists() else []
    res = verify_index_privacy(args.index, reg)
    print(json.dumps(res, indent=2))
    if not res["ok"]:
        raise SystemExit(1)


def cmd_export_collection(args):
    from .export import export_collection
    print(json.dumps(export_collection(args.index, args.out), indent=2))


def cmd_export_yankee(args):
    from .export import export_yankee_collection
    print(json.dumps(export_yankee_collection(args.index, args.out,
                                             name=args.name,
                                             description=args.description), indent=2))


def cmd_export_golden(args):
    from .export import export_golden_set
    print(json.dumps(export_golden_set(args.data, args.roles, args.out,
                                       n=args.n, seed=args.seed), indent=2))


def cmd_selftest(args):
    from .corpus import load_facts, load_qa, load_registry, patient_ids
    from .selftest import run_all
    engine = _load_engine(args, llm_url=args.llm_url or None)
    facts = load_facts(args.data)
    qa = load_qa(args.data)
    res, cases = run_all(engine, engine.index, engine.roles, engine.registry, qa,
                         patient_ids(facts), audit_log=engine.audit_path,
                         n_in=args.n_in, n_out=args.n_out, seed=args.seed)
    print(json.dumps({"summary": res}, indent=2, ensure_ascii=False))
    if args.out:
        Path(args.out).write_text(json.dumps({"summary": res, "cases": cases}, indent=2,
                                             ensure_ascii=False), encoding="utf-8")
    print("SELFTEST_PASS" if res["pass"] else "SELFTEST_FAIL")


def _add_common(p):
    p.add_argument("--data", default=_default_data())
    p.add_argument("--index", default=_default_index())
    p.add_argument("--roles", default=_default_roles())
    p.add_argument("--audit-log", default=_default_audit())
    p.add_argument("--no-audit", action="store_true")
    p.add_argument("--min-sim", type=float, default=0.30)


def _add_llm(p, default_url=""):
    p.add_argument("--llm-url", default=default_url,
                   help="OpenAI-compatible endpoint; empty => load local HF model")
    p.add_argument("--model", default="llama", help="local HF model key: llama|qwen|qwen3")
    p.add_argument("--model-name", default="medvault-llama3-8b",
                   help="model id sent to the OpenAI-compatible endpoint")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="medvault", description="MedVault local clinical RAG")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("build-index")
    p.add_argument("--data", default=_default_data())
    p.add_argument("--index", default=_default_index())
    p.add_argument("--collection", default="medvault_v2")
    p.add_argument("--embed-model", default="BAAI/bge-small-en-v1.5")
    p.add_argument("--device", default=None)
    p.set_defaults(func=cmd_build_index)

    p = sub.add_parser("make-roles")
    p.add_argument("--data", default=_default_data())
    p.add_argument("--roles", default=_default_roles())
    p.set_defaults(func=cmd_make_roles)

    p = sub.add_parser("ask")
    _add_common(p)
    _add_llm(p)
    p.add_argument("--role", required=True)
    p.add_argument("--question", "-q", required=True)
    p.add_argument("--k", type=int, default=5)
    p.add_argument("--rerank", action="store_true")
    p.set_defaults(func=cmd_ask)

    p = sub.add_parser("agent")
    _add_common(p)
    _add_llm(p)
    p.add_argument("--role", required=True)
    p.add_argument("--question", "-q", required=True)
    p.set_defaults(func=cmd_agent)

    p = sub.add_parser("benchmark")
    p.add_argument("--data", default=_default_data())
    p.add_argument("--index", default=_default_index())
    p.add_argument("--n", type=int, default=300)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--device", default=None)
    p.add_argument("--out", default=None)
    p.add_argument("--no-hnsw", action="store_true",
                   help="skip the HNSW parameter sweep")
    p.set_defaults(func=cmd_benchmark)

    p = sub.add_parser("serve")
    _add_common(p)
    p.add_argument("--llm-url", default=os.environ.get("MEDVAULT_LLM_URL", ""),
                   help="OpenAI-compatible endpoint; empty (default) => in-process local HF model")
    p.add_argument("--model", default="llama", help="local HF model key: llama|qwen|qwen3|qwen32")
    p.add_argument("--model-name",
                   default=os.environ.get("MEDVAULT_MODEL_NAME", "medvault-llama3-8b"),
                   help="model id sent to the OpenAI-compatible endpoint (e.g. qwen2.5:3b)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--session-file", default="",
                   help="persistent session-context JSON (default: beside audit log)")
    p.add_argument("--session-ttl", type=int, default=86400,
                   help="session idle TTL in seconds (default 86400)")
    p.add_argument("--consult-file", default="",
                   help="persistent consult-grant JSON (default: beside audit log)")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("ingest")
    _add_common(p)
    _add_llm(p)
    p.add_argument("--role", required=True)
    p.add_argument("--patient", required=True)
    p.add_argument("--text", default="")
    p.add_argument("--file", default="")
    p.add_argument("--doc-type", default="clinical_note")
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("retract")
    _add_common(p)
    _add_llm(p)
    p.add_argument("--role", required=True)
    p.add_argument("--doc-id", required=True)
    p.set_defaults(func=cmd_retract)

    p = sub.add_parser("verify-audit")
    p.add_argument("--data", default=_default_data())
    p.add_argument("--roles", default=_default_roles())
    p.add_argument("--log", default=_default_audit())
    p.add_argument("--expected-head", default=None,
                   help="externally pinned head record_hash; mismatch is a violation")
    p.add_argument("--min-records", type=int, default=None,
                   help="fail if the log has fewer than this many records")
    p.set_defaults(func=cmd_verify_audit)

    p = sub.add_parser("verify-index")
    p.add_argument("--data", default=_default_data())
    p.add_argument("--index", default=_default_index())
    p.set_defaults(func=cmd_verify_index)

    p = sub.add_parser("export-collection")
    p.add_argument("--index", default=_default_index())
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_export_collection)

    p = sub.add_parser("export-yankee")
    p.add_argument("--index", default=_default_index())
    p.add_argument("--out", required=True)
    p.add_argument("--name", default=None)
    p.add_argument("--description", default=None)
    p.set_defaults(func=cmd_export_yankee)

    p = sub.add_parser("export-golden")
    p.add_argument("--data", default=_default_data())
    p.add_argument("--roles", default=_default_roles())
    p.add_argument("--out", required=True)
    p.add_argument("--n", type=int, default=300)
    p.add_argument("--seed", type=int, default=42)
    p.set_defaults(func=cmd_export_golden)

    p = sub.add_parser("selftest")
    _add_common(p)
    _add_llm(p)
    p.add_argument("--n-in", type=int, default=12)
    p.add_argument("--n-out", type=int, default=12)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_selftest)

    args = ap.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()