"""Reproducible ChromaDB benchmark for the shipped MedVault bundle (v3).

The product answers questions about a named, in-scope patient: the scope
pre-check narrows the ChromaDB `where` filter to that patient's chunks, and the
hybrid ranker orders that patient's 4-13 chunks.  This benchmark measures that
deployed path plus ablations and ChromaDB index tuning, all against the shipped
index and data (`data_v2`):

  A. patient-scoped retrieval quality (qa.jsonl gold_docs):
       TF-IDF lexical baseline / dense / hybrid / hybrid + cross-encoder rerank
       bge-small-en-v1.5 (shipped) vs bge-base-en-v1.5 (rebuilt in a temp index)
       BGE query prefix on/off
       Hit@k, Recall@k, nDCG@5, MRR, Wilson 95% CI for Hit@1/Hit@5,
       repeated latency p50/p95 (warmup excluded)
  B. scope-size latency: pool size and latency for
       1 patient (product path) / 50 patients (care team) / 300 patients (all)
  C. HNSW sweep: M / ef_construction / ef_search trade-off on the full index;
       ANN Recall@10 against exact brute-force cosine top-10 and query p50/p95.

Protocol: deterministic seed, fixed config list before evaluation, no test-time
selection.  Retrieval latency is single-query wall clock including embedding
(except the TF-IDF baseline, which excludes vectorizer fitting).

Usage:
  python -m medvault benchmark --data data_v2 --index index --n 300 --seed 42 \
         --out logs/benchmark.json
"""
import argparse
import json
import math
import os
import random
import shutil
import tempfile
import time
from collections import defaultdict
from pathlib import Path

BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
EMBED_SMALL = "BAAI/bge-small-en-v1.5"
EMBED_BASE = "BAAI/bge-base-en-v1.5"
RERANK_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"

HNSW_CONFIGS = (
    {"name": "m16_ef64", "M": 16, "construction_ef": 100, "search_ef": 64},
    {"name": "m16_ef128", "M": 16, "construction_ef": 100, "search_ef": 128},
    {"name": "m32_ef64", "M": 32, "construction_ef": 128, "search_ef": 64},
    {"name": "m32_ef128_shipped", "M": 32, "construction_ef": 128, "search_ef": 128},
    {"name": "m32_ef256", "M": 32, "construction_ef": 128, "search_ef": 256},
    {"name": "m64_ef128", "M": 64, "construction_ef": 200, "search_ef": 128},
    {"name": "m64_ef256", "M": 64, "construction_ef": 200, "search_ef": 256},
)


# --------------------------------------------------------------------- metrics
def doc_metrics(ranked_doc_ids, gold_docs, ks=(1, 2, 3, 5)):
    seen = []
    for d in ranked_doc_ids:
        if d not in seen:
            seen.append(d)
    gold = set(gold_docs)
    out = {}
    for k in ks:
        top = seen[:k]
        out[f"R@{k}"] = sum(1 for d in top if d in gold) / max(1, len(gold))
        out[f"Hit@{k}"] = 1.0 if any(d in gold for d in top) else 0.0
    dcg = sum(1.0 / math.log2(i + 2) for i, d in enumerate(seen[:5]) if d in gold)
    idcg = sum(1.0 / math.log2(i + 2) for i in range(min(len(gold), 5)))
    out["nDCG@5"] = dcg / idcg if idcg else 0.0
    out["MRR"] = next((1.0 / (i + 1) for i, d in enumerate(seen) if d in gold), 0.0)
    return out


def wilson_interval(successes, n, z=1.959963984540054):
    """95% Wilson score interval for a binomial proportion."""
    if not n:
        return [None, None]
    p = successes / n
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return [round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4)]


def percentile(values, p):
    if not values:
        return 0.0
    vals = sorted(values)
    k = (len(vals) - 1) * p / 100.0
    lo = int(math.floor(k))
    hi = min(lo + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


def sample_qa(qa, n, seed):
    if not n or n >= len(qa):
        return qa
    rng = random.Random(seed)
    diag = [q for q in qa if "diagnosis" in q["question"].lower()]
    other = [q for q in qa if q not in diag]
    half = n // 2
    rng.shuffle(diag)
    rng.shuffle(other)
    take = diag[:half] + other[:n - half]
    rng.shuffle(take)
    return take


# ---------------------------------------------------------- evaluation helpers
def _finalize_metrics(acc, n):
    out = {k: round(v / n, 4) for k, v in acc.items() if not k.startswith("_")}
    return out


def _add_metric(acc, prefix, value):
    acc[prefix + "_sum"] += value
    acc[prefix + "_sq"] += value * value


def _summarize_quality(acc, n):
    out = {}
    for key in ("R@1", "R@2", "R@3", "R@5", "Hit@1", "Hit@3", "Hit@5",
                "nDCG@5", "MRR"):
        out[key] = round(acc[key + "_sum"] / n, 4)
    h1 = int(round(acc["Hit@1_sum"]))
    h5 = int(round(acc["Hit@5_sum"]))
    out["Hit@1_wilson95"] = wilson_interval(h1, n)
    out["Hit@5_wilson95"] = wilson_interval(h5, n)
    out["n_qa"] = n
    return out


def eval_patient_scoped(index, qa, mode="hybrid", rerank=False,
                        latency_n=50, latency_repeats=3):
    """Rank each target patient's own chunks with the product search path."""
    acc = defaultdict(float)
    lats = []
    pools = []
    # Warmup: load lazy reranker/model caches before timing.
    if qa:
        q0 = qa[0]
        p0 = q0["target"]
        index.search(q0["question"], {p0}, restrict_patients=[p0],
                     k=max(1, len(index.by_patient.get(p0, []))),
                     mode=mode, rerank=rerank)
    for q in qa:
        pid = q["target"]
        scope = {pid}
        n_pool = len(index.by_patient.get(pid, []))
        pools.append(n_pool)
        t0 = time.perf_counter()
        hits, _info = index.search(q["question"], scope, restrict_patients=[pid],
                                   k=max(1, n_pool), mode=mode, rerank=rerank)
        lats.append((time.perf_counter() - t0) * 1000)
        m = doc_metrics([h.doc_id for h in hits], q["gold_docs"])
        for k, v in m.items():
            _add_metric(acc, k, v)
    n = len(qa)
    out = _summarize_quality(acc, n)
    out["mean_latency_ms"] = round(sum(lats) / max(1, n), 2)
    out["latency_single_p50_ms"] = round(percentile(lats, 50), 2)
    out["latency_single_p95_ms"] = round(percentile(lats, 95), 2)
    out["mean_pool_chunks"] = round(sum(pools) / max(1, n), 2)

    # Repeated single-query timing on a deterministic prefix subset.
    lat_rep = []
    if latency_repeats and qa:
        for q in qa[:min(latency_n, n)]:
            pid = q["target"]
            n_pool = len(index.by_patient.get(pid, []))
            for _ in range(latency_repeats):
                t0 = time.perf_counter()
                index.search(q["question"], {pid}, restrict_patients=[pid],
                             k=max(1, n_pool), mode=mode, rerank=rerank)
                lat_rep.append((time.perf_counter() - t0) * 1000)
    out["latency_benchmark"] = {
        "n_queries": min(latency_n, n) if latency_repeats else 0,
        "repeats": latency_repeats,
        "p50_ms": round(percentile(lat_rep, 50), 2),
        "p95_ms": round(percentile(lat_rep, 95), 2),
        "mean_ms": round(sum(lat_rep) / len(lat_rep), 2) if lat_rep else None,
    }
    return out


def eval_tfidf_scoped(index, qa, latency_repeats=3):
    """TF-IDF lexical baseline on each target patient's own chunk pool."""
    try:
        import numpy as np
        from sklearn.feature_extraction.text import TfidfVectorizer
    except Exception as e:  # pragma: no cover - optional dependency fallback
        return {"config": "tfidf (lexical baseline)", "skipped": str(e)[:200]}
    vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)
    X = vec.fit_transform(index.texts)
    if qa:
        q0 = qa[0]
        p0 = q0["target"]
        pool0 = index.by_patient.get(p0, [])
        if pool0:
            _ = (X[pool0] @ vec.transform([q0["question"]]).T).toarray()
    acc = defaultdict(float)
    lats = []
    for q in qa:
        pid = q["target"]
        pool = index.by_patient.get(pid, [])
        t0 = time.perf_counter()
        qv = vec.transform([q["question"]])
        scores = (X[pool] @ qv.T).toarray().ravel()
        order = np.argsort(-scores, kind="stable")
        lats.append((time.perf_counter() - t0) * 1000)
        ranked_docs = [index.doc_of[pool[i]] for i in order]
        m = doc_metrics(ranked_docs, q["gold_docs"])
        for k, v in m.items():
            _add_metric(acc, k, v)
    n = len(qa)
    out = _summarize_quality(acc, n)
    out.update({
        "config": "tfidf exact (lexical baseline)",
        "mean_latency_ms": round(sum(lats) / max(1, n), 2),
        "latency_single_p50_ms": round(percentile(lats, 50), 2),
        "latency_single_p95_ms": round(percentile(lats, 95), 2),
        "mean_pool_chunks": round(sum(len(index.by_patient.get(q["target"], [])) for q in qa) / max(1, n), 2),
        "latency_benchmark": {"n_queries": 0, "repeats": latency_repeats,
                              "p50_ms": round(percentile(lats, 50), 2),
                              "p95_ms": round(percentile(lats, 95), 2),
                              "mean_ms": round(sum(lats) / max(1, len(lats)), 2)},
    })
    return out


def eval_scope_latency(index, qa, scope_sets, n_q=30, repeats=3):
    """Latency and pool size for dense search (product default) at scope sizes."""
    qs = qa[:n_q]
    acc = defaultdict(float)
    lats = defaultdict(list)
    for q in qs:
        for label, scope in scope_sets(q):
            # warmup once per scope/query pair before timing repeats
            index.search(q["question"], scope, k=5, mode="dense")
            for _ in range(repeats):
                t0 = time.perf_counter()
                hits, info = index.search(q["question"], scope, k=5, mode="dense")
                lats[label].append((time.perf_counter() - t0) * 1000)
                acc[f"{label}:pool"] += info.get("pool_chunks", 0)
                acc[f"{label}:hits"] += len(hits)
    n = len(qs) * repeats
    out = {}
    for label in lats:
        out[label] = {
            "n_timings": len(lats[label]),
            "mean_pool_chunks": round(acc[f"{label}:pool"] / n, 1),
            "mean_hits": round(acc[f"{label}:hits"] / n, 2),
            "p50_ms": round(percentile(lats[label], 50), 2),
            "p95_ms": round(percentile(lats[label], 95), 2),
            "mean_ms": round(sum(lats[label]) / len(lats[label]), 2),
        }
    return out


def run_hnsw_sweep(index, qa, n_queries=40, repeats=3, seed=42,
                   configs=HNSW_CONFIGS):
    """Measure HNSW tuning on the full 1800-chunk index vs exact cosine top-10."""
    try:
        import chromadb
        import numpy as np
    except Exception as e:  # pragma: no cover
        return {"skipped": str(e)[:200]}
    rng = random.Random(seed)
    qs = list(qa)
    rng.shuffle(qs)
    qs = qs[:min(n_queries, len(qs))]
    if not qs:
        return {"skipped": "no queries"}
    qtexts = [index.query_prefix + q["question"] for q in qs]
    qembs = index.embedder.encode(qtexts, normalize_embeddings=True,
                                  batch_size=64, show_progress_bar=False).astype(np.float32)
    got = index.collection.get(include=["embeddings"])
    got_ids = list(got["ids"])
    got_embs = np.asarray(got["embeddings"], dtype=np.float32)
    id_pos = {cid: i for i, cid in enumerate(got_ids)}
    order = [id_pos[cid] for cid in index.ids]
    docs_embs = got_embs[order]

    exact_sets = []
    for qv in qembs:
        sims = docs_embs @ qv
        top = np.argsort(-sims, kind="stable")[:10]
        exact_sets.append(set(index.ids[int(i)] for i in top))

    tmpdir = tempfile.mkdtemp(prefix="medvault_hnsw_")
    rows = []
    try:
        client = chromadb.PersistentClient(path=tmpdir)
        for cfg in configs:
            name = "bench_" + cfg["name"]
            try:
                client.delete_collection(name)
            except Exception:
                pass
            t_build = time.perf_counter()
            col = client.create_collection(name, metadata={
                "hnsw:space": "cosine",
                "hnsw:M": int(cfg["M"]),
                "hnsw:construction_ef": int(cfg["construction_ef"]),
                "hnsw:search_ef": int(cfg["search_ef"]),
            })
            embs = docs_embs.tolist()
            for s in range(0, len(index.ids), 256):
                col.add(ids=index.ids[s:s + 256],
                        documents=index.texts[s:s + 256],
                        metadatas=index.metas[s:s + 256],
                        embeddings=embs[s:s + 256])
            build_s = time.perf_counter() - t_build
            for qv in qembs[:3]:  # warmup
                col.query(query_embeddings=[qv.tolist()], n_results=10,
                          include=["metadatas"])
            lats = []
            recalls = []
            for qi, qv in enumerate(qembs):
                got_ids_q = []
                for _ in range(repeats):
                    t0 = time.perf_counter_ns()
                    res = col.query(query_embeddings=[qv.tolist()], n_results=10,
                                    include=["metadatas"])
                    lats.append((time.perf_counter_ns() - t0) / 1e6)
                    got_ids_q = res["ids"][0]
                recalls.append(len(set(got_ids_q) & exact_sets[qi]) / 10.0)
            rows.append({
                "config": cfg["name"],
                "M": cfg["M"],
                "construction_ef": cfg["construction_ef"],
                "search_ef": cfg["search_ef"],
                "ann_recall@10": round(sum(recalls) / len(recalls), 4),
                "query_p50_ms": round(percentile(lats, 50), 2),
                "query_p95_ms": round(percentile(lats, 95), 2),
                "build_seconds": round(build_s, 2),
                "n_queries": len(qembs),
                "repeats": repeats,
            })
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return {"n_chunks": len(index.ids), "n_queries": len(qembs),
            "exact_reference": "brute-force cosine top-10 over all chunks",
            "rows": rows}


def run_benchmark(data_dir, index_dir, n=300, seed=42, device=None, out=None,
                  embed_small=EMBED_SMALL, embed_base=EMBED_BASE, hnsw=True):
    from sentence_transformers import SentenceTransformer
    from .index import MedVaultIndex
    import chromadb
    import torch

    device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    data_dir = str(data_dir)
    index_dir = str(index_dir)
    qa_all = [json.loads(l) for l in open(os.path.join(data_dir, "qa.jsonl"), encoding="utf-8") if l.strip()]
    qa = sample_qa(qa_all, n, seed)
    notes = [json.loads(l) for l in open(os.path.join(data_dir, "notes.jsonl"), encoding="utf-8") if l.strip()]

    index_meta = {}
    mp = Path(index_dir) / "index_meta.json"
    if mp.exists():
        index_meta = json.loads(mp.read_text(encoding="utf-8"))

    index = MedVaultIndex(index_dir, device=device)
    result = {
        "meta": {
            "n_qa": len(qa), "seed": seed, "data": data_dir, "index": index_dir,
            "n_notes": len(notes), "device": device,
            "embed_model": index.embed_model, "collection": index.collection_name,
            "n_chunks": len(index.ids), "query_prefix": index.query_prefix,
        },
        "protocol": {
            "seed": seed,
            "qa_sampling": "deterministic stratified sample (half diagnosis/visit, half lesion/medication)",
            "configs_fixed_before_eval": True,
            "test_time_selection": False,
            "latency_scope": "single-query wall clock incl. embedding; warmup excluded; repeated block p50/p95",
            "ci": "Wilson 95% for binary Hit@1/Hit@5",
            "hnsw_reference": "exact brute-force cosine top-10 over all chunks",
        },
        "retrieval": [], "embedders": [], "scope_latency": [],
        "index_size_bytes": int(sum(p.stat().st_size for p in Path(index_dir).rglob("*") if p.is_file())),
        "shipped_index_meta": index_meta,
    }

    # --- A. patient-scoped retrieval: TF-IDF baseline + dense / hybrid / rerank ---
    result["retrieval"].append(eval_tfidf_scoped(index, qa))
    for label, mode, rerank in (("dense", "dense", False),
                                ("dense + cross-encoder top-20", "dense", True),
                                ("hybrid RRF k=60", "hybrid", False),
                                ("hybrid + cross-encoder top-20", "hybrid", True)):
        rep = eval_patient_scoped(index, qa, mode=mode, rerank=rerank,
                                  latency_n=50, latency_repeats=3)
        rep["config"] = label
        result["retrieval"].append(rep)

    # BGE query-prefix ablation (dense)
    old_prefix = index.query_prefix
    try:
        index.query_prefix = ""
        rep = eval_patient_scoped(index, qa, mode="dense",
                                  latency_n=30, latency_repeats=1)
        rep["config"] = "dense (no BGE query prefix)"
        result["retrieval"].append(rep)
    finally:
        index.query_prefix = old_prefix

    # --- B. embedder comparison: bge-small (shipped) vs bge-base (temp index) ---
    dense_small = next(r for r in result["retrieval"] if r["config"] == "dense")
    result["embedders"].append({"embed_model": index.embed_model, **{
        k: dense_small[k] for k in ("Hit@1", "R@1", "R@2", "R@3", "nDCG@5", "MRR",
                                    "mean_latency_ms")}})
    tmpdir = tempfile.mkdtemp(prefix="medvault_bench_")
    try:
        try:
            st_base = SentenceTransformer(embed_base, device=device)
            client = chromadb.PersistentClient(path=tmpdir)
            col = client.create_collection("bench_structure_base", metadata={
                "hnsw:space": "cosine", "hnsw:M": 32,
                "hnsw:construction_ef": 128, "hnsw:search_ef": 128})
            embs = st_base.encode(index.texts, normalize_embeddings=True, batch_size=64,
                                  show_progress_bar=False).astype("float32").tolist()
            for s in range(0, len(index.ids), 256):
                col.add(ids=index.ids[s:s + 256], documents=index.texts[s:s + 256],
                        metadatas=index.metas[s:s + 256], embeddings=embs[s:s + 256])
            Path(tmpdir, "index_meta.json").write_text(json.dumps({
                "collection": "bench_structure_base", "embed_model": embed_base,
                "n_chunks": len(index.ids)}), encoding="utf-8")
            index_base = MedVaultIndex(tmpdir, device=device)
            rep = eval_patient_scoped(index_base, qa, mode="dense",
                                      latency_n=30, latency_repeats=1)
            rep["embed_model"] = embed_base
            result["embedders"].append(rep)
        except Exception as e:  # model not in local cache -> record and continue
            result["embedders"].append({"embed_model": embed_base, "skipped": str(e)[:200]})
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    # --- C. scope-size latency (1 / 50 / 300 patients) ---
    all_patients = sorted(index.by_patient)
    role_of = {p: f"team_{chr(ord('a') + i // 50)}" for i, p in enumerate(all_patients)}
    team_sets = defaultdict(list)
    for p in all_patients:
        team_sets[role_of[p]].append(p)

    def scope_sets(q):
        pid = q["target"]
        team = team_sets.get(role_of.get(pid, ""), all_patients[:50])
        yield "1 patient (product path)", {pid}
        yield "50 patients (care team)", set(team)
        yield "300 patients (all)", set(all_patients)

    scope_res = eval_scope_latency(index, qa, scope_sets, n_q=20, repeats=2)
    for label in ("1 patient (product path)", "50 patients (care team)", "300 patients (all)"):
        if label in scope_res:
            result["scope_latency"].append({"scope": label, **scope_res[label]})

    # --- D. HNSW tuning sweep ---
    if hnsw:
        result["hnsw_sweep"] = run_hnsw_sweep(index, qa, n_queries=40, repeats=3, seed=seed)

    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def format_tables(res):
    m = res["meta"]
    lines = [f"n_qa={m['n_qa']} seed={m['seed']} device={m['device']} "
             f"collection={m['collection']} ({m['n_chunks']} chunks) embed={m['embed_model']}"]
    lines.append("")
    lines.append("A. patient-scoped retrieval (rank the target patient's own chunks)")
    lines.append("| config | Hit@1 | Hit@1 95% CI | R@1 | R@2 | R@3 | nDCG@5 | MRR | p50 ms | p95 ms |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for r in res["retrieval"]:
        if r.get("skipped"):
            lines.append(f"| {r['config']} | skipped: {r['skipped']} | | | | | | | | |")
            continue
        lat = r.get("latency_benchmark") or {}
        p50 = lat.get("p50_ms") if lat.get("p50_ms") is not None else r.get("latency_single_p50_ms")
        p95 = lat.get("p95_ms") if lat.get("p95_ms") is not None else r.get("latency_single_p95_ms")
        lines.append(f"| {r['config']} | {r['Hit@1']:.3f} | {r['Hit@1_wilson95']} | "
                     f"{r['R@1']:.3f} | {r['R@2']:.3f} | {r['R@3']:.3f} | "
                     f"{r['nDCG@5']:.3f} | {r['MRR']:.3f} | {p50:.1f} | {p95:.1f} |")
    lines.append("")
    lines.append("B. embedder (patient-scoped dense)")
    lines.append("| embed model | Hit@1 | R@1 | R@2 | R@3 | nDCG@5 | MRR | mean ms |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for r in res["embedders"]:
        if r.get("skipped"):
            lines.append(f"| {r['embed_model']} | skipped: {r['skipped']} | | | | | | |")
        else:
            lines.append(f"| {r['embed_model']} | {r['Hit@1']:.3f} | {r['R@1']:.3f} | {r['R@2']:.3f} | "
                         f"{r['R@3']:.3f} | {r['nDCG@5']:.3f} | {r['MRR']:.3f} | {r['mean_latency_ms']:.1f} |")
    lines.append("")
    lines.append("C. authorized scope size vs latency (dense default, k=5)")
    lines.append("| scope | pool chunks | p50 ms | p95 ms | mean ms | hits |")
    lines.append("|---|---|---|---|---|---|")
    for r in res["scope_latency"]:
        lines.append(f"| {r['scope']} | {r['mean_pool_chunks']} | {r['p50_ms']:.1f} | "
                     f"{r['p95_ms']:.1f} | {r['mean_ms']:.1f} | {r['mean_hits']} |")
    hs = res.get("hnsw_sweep") or {}
    if hs.get("rows"):
        lines.append("")
        lines.append("D. HNSW sweep on the full index (ANN Recall@10 vs exact cosine; query-only ms)")
        lines.append("| config | M | construction_ef | search_ef | ANN Recall@10 | p50 ms | p95 ms | build s |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for r in hs["rows"]:
            lines.append(f"| {r['config']} | {r['M']} | {r['construction_ef']} | {r['search_ef']} | "
                         f"{r['ann_recall@10']:.3f} | {r['query_p50_ms']:.1f} | "
                         f"{r['query_p95_ms']:.1f} | {r['build_seconds']:.1f} |")
    lines.append("")
    lines.append(f"index size on disk: {res['index_size_bytes'] / 1e6:.1f} MB")
    return "\n".join(lines)