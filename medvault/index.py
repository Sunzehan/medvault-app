"""ChromaDB-backed hybrid retrieval with pre-retrieval authorization.

Security property: the caller supplies the role scope; the dense query is
filtered inside ChromaDB with a metadata `where` clause (patient_id in scope)
and BM25 scoring is restricted to the same authorized pool. Unauthorized chunks
are therefore never candidates and can never reach the prompt context.

Retrieval is hybrid: dense (bge-small-en-v1.5, same embedder family as the
Yankee AI collection export) + BM25, fused by reciprocal rank fusion (k=60),
with an optional cross-encoder reranker.
"""
import json
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

COLLECTION_NAME = "medvault_v2"
EMBED_MODEL = "BAAI/bge-small-en-v1.5"
RERANK_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"
RRF_K = 60
# Query-side instruction recommended by the BGE model family.
BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


def _norm(s):
    return re.sub(r"[^a-z0-9.]+", " ", s.lower()).strip()


def _pick_device():
    dev = os.environ.get("MEDVAULT_DEVICE")
    if dev:
        return dev
    import torch
    return "cuda" if torch.cuda.is_available() else "cpu"


@dataclass
class Hit:
    chunk_id: str
    doc_id: str
    patient_id: str
    text: str
    dense: float = 0.0
    bm25: float = 0.0
    rrf: float = 0.0
    rerank: float | None = None
    kind: str = ""


def _read_index_meta(index_dir):
    mp = Path(index_dir) / "index_meta.json"
    if not mp.exists():
        return {}
    try:
        obj = json.loads(mp.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _write_index_meta_atomic(index_dir, meta):
    mp = Path(index_dir) / "index_meta.json"
    tmp = mp.with_name(mp.name + ".tmp")
    tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    os.replace(tmp, mp)


def _live_doc_seq(doc_id):
    text = str(doc_id or "")
    if not text.startswith("doc_ing_"):
        return 0
    suffix = text[len("doc_ing_"):]
    return int(suffix) if suffix.isdigit() else 0


def _chunks_from_notes(data_dir):
    """Yield (chunk_id, document, metadata) triples from data_v2/notes.jsonl."""
    out = []
    notes = [json.loads(l) for l in open(os.path.join(data_dir, "notes.jsonl"), encoding="utf-8") if l.strip()]
    for n in notes:
        doc_id = n["id"]
        kind = n.get("kind", "")
        for i, c in enumerate(n["chunks"]):
            text = c.get("text", "").strip()
            if not text:
                continue
            cid = f"{doc_id}__{i}"
            out.append((cid, text, {
                "doc_id": doc_id,
                "patient_id": c["patient_id"],
                "chunk_idx": i,
                "kind": kind,
                # Yankee AI collection import keys: raw Chroma / v3 export grouping,
                # display labels, and stable MedVault identity after ID reassignment.
                "file_reference_id": doc_id,
                "file_name": f"{doc_id}.txt",
                "file_type": "text/plain",
                "chunk_index": i,
                "medvault_chunk_id": cid,
            }))
    return out


def build_index(data_dir, index_dir, collection=COLLECTION_NAME, embed_model=EMBED_MODEL,
                device=None, batch=64):
    """Build (or rebuild) the persistent ChromaDB collection from the corpus.

    Direct identifiers are stripped at ingestion (`privacy.sanitize_for_index`)
    and the resulting documents are scanned before embedding; the build fails
    if any direct identifier remains.  Raw notes stay in the source data dir
    and never need to be written into the vector store.
    """
    import chromadb
    from sentence_transformers import SentenceTransformer
    from .privacy import prepare_registry, sanitize_for_index, scan_pii

    device = device or _pick_device()
    registry_rows = []
    rp = Path(data_dir) / "registry.json"
    if rp.exists():
        registry_rows = json.loads(rp.read_text(encoding="utf-8"))
    prepared = prepare_registry(registry_rows)
    chunks = _chunks_from_notes(data_dir)
    ids = [c[0] for c in chunks]
    raw_docs = [c[1] for c in chunks]
    metas = [c[2] for c in chunks]
    redaction_counts = {}
    docs = []
    for text in raw_docs:
        clean, counts = sanitize_for_index(text, registry_rows, prepared=prepared)
        docs.append(clean)
        for k, v in counts.items():
            redaction_counts[k] = redaction_counts.get(k, 0) + v
    pii_scan = scan_pii(docs, registry_rows)
    if not pii_scan["ok"]:
        raise RuntimeError("index-time PII scan failed: %d hits" % pii_scan["total_hits"])

    t0 = time.time()
    st = SentenceTransformer(embed_model, device=device)
    embs = st.encode(docs, normalize_embeddings=True, batch_size=batch,
                     show_progress_bar=False).astype(np.float32).tolist()
    t_embed = time.time() - t0

    os.makedirs(index_dir, exist_ok=True)
    client = chromadb.PersistentClient(path=str(index_dir))
    try:
        client.delete_collection(collection)
    except Exception:
        pass
    col = client.create_collection(
        collection,
        metadata={
            "hnsw:space": "cosine",
            "hnsw:M": 32,
            "hnsw:construction_ef": 128,
            "hnsw:search_ef": 128,
            "embed_model": embed_model,
        },
    )
    t1 = time.time()
    for s in range(0, len(ids), batch):
        col.add(ids=ids[s:s + batch], documents=docs[s:s + batch],
                metadatas=metas[s:s + batch], embeddings=embs[s:s + batch])
    t_add = time.time() - t1

    meta = {
        "collection": collection,
        "embed_model": embed_model,
        "n_chunks": len(ids),
        "n_docs": len({m["doc_id"] for m in metas}),
        "n_patients": len({m["patient_id"] for m in metas}),
        "embed_seconds": round(t_embed, 1),
        "index_seconds": round(t_add, 1),
        "hnsw": {"space": "cosine", "M": 32, "construction_ef": 128, "search_ef": 128},
        "pii_redacted_at_ingest": True,
        "pii_redaction_counts": redaction_counts,
        "index_pii_scan": {"ok": pii_scan["ok"], "total_hits": pii_scan["total_hits"],
                           "n_texts": pii_scan["n_texts"]},
    }
    Path(index_dir, "index_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def verify_index_privacy(index_dir, registry_rows=None, collection=COLLECTION_NAME):
    """Re-open a persisted collection and scan its stored documents for PII."""
    import chromadb
    from .privacy import scan_pii

    meta = {}
    mp = Path(index_dir) / "index_meta.json"
    if mp.exists():
        meta = json.loads(mp.read_text(encoding="utf-8"))
    if meta.get("collection"):
        collection = meta["collection"]
    client = chromadb.PersistentClient(path=str(index_dir))
    col = client.get_collection(collection)
    data = col.get(include=["documents"])
    report = scan_pii(data["documents"], registry_rows)
    report["collection"] = collection
    report["embed_model"] = meta.get("embed_model")
    report["pii_redacted_at_ingest"] = bool(meta.get("pii_redacted_at_ingest"))
    report["ok"] = bool(report["ok"] and report["pii_redacted_at_ingest"])
    return report


class MedVaultIndex:
    """Read-side wrapper: hybrid search restricted to an authorized patient scope."""

    def __init__(self, index_dir, collection=COLLECTION_NAME, embed_model=EMBED_MODEL,
                 device=None, need_reranker=False):
        import chromadb
        from rank_bm25 import BM25Okapi
        from sentence_transformers import SentenceTransformer

        self.index_dir = str(index_dir)
        # index_meta.json records the embedder the collection was actually built with.
        meta = {}
        mpath = Path(index_dir) / "index_meta.json"
        if mpath.exists():
            try:
                meta = json.loads(mpath.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        if collection == COLLECTION_NAME and meta.get("collection"):
            collection = meta["collection"]
        self.embed_model = meta.get("embed_model", embed_model)
        self.query_prefix = (BGE_QUERY_PREFIX if "bge" in self.embed_model.lower() else "")
        self.client = chromadb.PersistentClient(path=str(index_dir))
        self.collection = self.client.get_collection(collection)
        self.collection_name = collection

        data = self.collection.get(include=["documents", "metadatas"])
        self.ids = list(data["ids"])
        docs_by_id = dict(zip(self.ids, data["documents"]))
        meta_by_id = dict(zip(self.ids, data["metadatas"]))
        self.texts = [docs_by_id[i] for i in self.ids]
        self.metas = [meta_by_id[i] for i in self.ids]
        self.pos = {cid: i for i, cid in enumerate(self.ids)}
        self.by_patient = {}
        for i, m in enumerate(self.metas):
            self.by_patient.setdefault(m["patient_id"], []).append(i)
        self.doc_of = [m["doc_id"] for m in self.metas]
        self.patient_of = [m["patient_id"] for m in self.metas]
        # Bumped by add_note/retract_note so derived caches (cohort catalog,
        # agent-facing read models) invalidate without cross-role sharing.
        self.revision = 1
        # FastAPI runs sync routes in a threadpool; live ingest/retract mutate
        # the in-memory arrays and BM25 statistics that search/scope_chunks
        # read, so all index reads and mutations share one re-entrant lock.
        self._lock = threading.RLock()

        # BM25 statistics over the corpus (language statistics only, no scope data).
        tokens = [_norm(t).split() for t in self.texts]
        self.bm25 = BM25Okapi(tokens)

        self.device = device or _pick_device()
        self.embedder = SentenceTransformer(self.embed_model, device=self.device)
        self.reranker = None
        # Weight of the BM25 signal in RRF hybrid fusion (dense weight = 1.0).
        # Exposed for ablation; tuned once on a fixed, pre-declared benchmark.
        self.bm25_weight = float(os.environ.get("MEDVAULT_BM25_WEIGHT", "1.0"))
        if need_reranker:
            from sentence_transformers import CrossEncoder
            self.reranker = CrossEncoder(RERANK_MODEL, device=self.device)

    def _pool(self, scope, restrict_patients=None):
        allowed = set(scope)
        if restrict_patients is not None:
            allowed &= set(restrict_patients)
        pool = []
        for p in allowed:
            pool.extend(self.by_patient.get(p, []))
        return sorted(pool), allowed

    def search(self, question, scope, restrict_patients=None, k=5, candidate_k=40,
               rerank=False, mode="dense", bm25_weight=None):
        """Top-k over the authorized pool only.

        mode: "dense" (product default after benchmark comparison), "hybrid"
        (dense + BM25 fused by RRF, opt-in for scope-wide lexical search) or
        "bm25".
        bm25_weight: optional override for BM25's RRF weight (dense is 1.0).
        Returns (hits, info) where info holds timing/debug fields.
        """
        t0 = time.time()
        with self._lock:
            pool, allowed = self._pool(scope, restrict_patients)
        if not pool or not allowed:
            return [], {"allowed_patients": len(allowed), "pool_chunks": 0, "mode": mode}

        # Embedding can be slow; compute it outside the index lock, then
        # re-read the pool under the lock because a live ingest/retract may
        # have changed the in-memory arrays in the meantime.
        qe = self.embedder.encode([self.query_prefix + question],
                                  normalize_embeddings=True)[0].astype(np.float32)
        with self._lock:
            pool, allowed = self._pool(scope, restrict_patients)
            if not pool or not allowed:
                return [], {"allowed_patients": len(allowed), "pool_chunks": 0, "mode": mode}
            nres = min(candidate_k, len(pool))
            if len(allowed) == 1:
                where = {"patient_id": next(iter(allowed))}
            else:
                where = {"patient_id": {"$in": sorted(allowed)}}
            qr = self.collection.query(
                query_embeddings=[qe.tolist()], n_results=nres, where=where,
                include=["metadatas", "documents", "distances"])
            dense_ids = qr["ids"][0]
            dense_sim = {cid: 1.0 - float(dist) for cid, dist in zip(dense_ids, qr["distances"][0])}

            # --- BM25 over the same authorized pool ---
            b_scores = self.bm25.get_scores(_norm(question).split())
            b_rank = sorted(pool, key=lambda i: -b_scores[i])[:nres]
            bm25_ids = [self.ids[i] for i in b_rank if b_scores[i] > 0]
            bm25_val = {self.ids[i]: float(b_scores[i]) for i in b_rank}

            # --- rank fusion (or single-signal ranking for the benchmark modes) ---
            bw = self.bm25_weight if bm25_weight is None else float(bm25_weight)
            rrf = {}
            if mode in ("hybrid", "dense"):
                for r, cid in enumerate(dense_ids):
                    rrf[cid] = rrf.get(cid, 0.0) + 1.0 / (RRF_K + r)
            if mode in ("hybrid", "bm25"):
                for r, cid in enumerate(bm25_ids):
                    rrf[cid] = rrf.get(cid, 0.0) + bw / (RRF_K + r)
            # Every returned hit needs a dense score (used by the relevance gate); chunks
            # found by BM25 alone fall back to a full-pool dense lookup below if needed.
            missing = [cid for cid in rrf if cid not in dense_sim]
            if missing:
                # small: only happens in bm25 mode or when BM25 surfaces chunks outside dense top-k
                gp = self.collection.get(ids=missing, include=["embeddings"])
                if gp.get("embeddings") is not None and len(gp["embeddings"]):
                    import numpy as _np
                    vecs = _np.asarray(gp["embeddings"], dtype=_np.float32)
                    dense_sim.update({cid: float(_np.dot(vecs[i], qe))
                                      for i, cid in enumerate(gp["ids"])})
            fused = sorted(rrf.items(), key=lambda kv: (-kv[1], -dense_sim.get(kv[0], 0.0)))

            hits = []
            for cid, score in fused[: max(k * 4 if rerank else k, k)]:
                i = self.pos[cid]
                hits.append(Hit(chunk_id=cid, doc_id=self.doc_of[i], patient_id=self.patient_of[i],
                                text=self.texts[i], dense=dense_sim.get(cid, 0.0),
                                bm25=bm25_val.get(cid, 0.0), rrf=score,
                                kind=str(self.metas[i].get("kind", "") or "")))
            allowed_n = len(allowed)
            pool_n = len(pool)

        if rerank and len(hits) > 1:
            if self.reranker is None:
                from sentence_transformers import CrossEncoder
                self.reranker = CrossEncoder(RERANK_MODEL, device=self.device)
            scores = self.reranker.predict([[question, h.text] for h in hits])
            for h, s in zip(hits, scores):
                h.rerank = float(s)
            hits.sort(key=lambda h: -h.rerank)
        hits = hits[:k]
        info = {"allowed_patients": allowed_n, "pool_chunks": pool_n,
                "top_dense": max((h.dense for h in hits), default=0.0),
                "mode": mode, "ms": round((time.time() - t0) * 1000, 1)}
        return hits, info

    def scope_chunks(self, scope):
        """Return every chunk in the caller's authorized scope (no ranking)."""
        allowed = set(scope)
        hits = []
        with self._lock:
            for i, pid in enumerate(self.patient_of):
                if pid in allowed:
                    hits.append(Hit(chunk_id=self.ids[i], doc_id=self.doc_of[i],
                                    patient_id=pid, text=self.texts[i],
                                    kind=str(self.metas[i].get("kind", "") or "")))
        return hits

    def add_note(self, patient_id, chunks, doc_id, extra_meta=None, scan_summary=None):
        """Embed and append already-sanitized chunks to the live collection.

        The in-memory read index is updated in place (ids, texts, patient map,
        BM25 statistics) so the new record is immediately retrievable, and
        ``index_meta.json`` is refreshed with the new counts and scan summary.
        Serialized with concurrent searches and retractions by ``self._lock``.
        """
        with self._lock:
            return self._add_note_locked(patient_id, chunks, doc_id,
                                         extra_meta=extra_meta,
                                         scan_summary=scan_summary)

    def _add_note_locked(self, patient_id, chunks, doc_id, extra_meta=None,
                         scan_summary=None):
        from datetime import datetime, timezone
        from rank_bm25 import BM25Okapi

        chunks = [c.strip() for c in (chunks or []) if c and c.strip()]
        if not chunks:
            raise ValueError("no chunks to add")
        embs = self.embedder.encode(chunks, normalize_embeddings=True,
                                    show_progress_bar=False).astype(np.float32).tolist()
        ids = [f"{doc_id}__{i}" for i in range(len(chunks))]
        metas = []
        for i in range(len(chunks)):
            meta = {"doc_id": doc_id, "patient_id": patient_id,
                    "chunk_idx": i, "kind": "ingested",
                    "file_reference_id": doc_id,
                    "file_name": f"{doc_id}.txt",
                    "file_type": "text/plain",
                    "chunk_index": i,
                    "medvault_chunk_id": ids[i]}
            if extra_meta:
                meta.update({k: v for k, v in extra_meta.items() if v is not None})
            metas.append(meta)
        self.collection.add(ids=ids, documents=chunks, metadatas=metas, embeddings=embs)

        for cid, text, meta in zip(ids, chunks, metas):
            idx = len(self.ids)
            self.ids.append(cid)
            self.texts.append(text)
            self.metas.append(meta)
            self.pos[cid] = idx
            self.by_patient.setdefault(patient_id, []).append(idx)
            self.doc_of.append(doc_id)
            self.patient_of.append(patient_id)

        # BM25 statistics over de-identified corpus text only; rebuild is cheap.
        tokens = [_norm(t).split() for t in self.texts]
        self.bm25 = BM25Okapi(tokens)
        self.revision = int(getattr(self, "revision", 1)) + 1

        meta = _read_index_meta(self.index_dir)
        meta.update({
            "n_chunks": len(self.ids),
            "n_docs": len(set(self.doc_of)),
            "n_patients": len(self.by_patient),
            "pii_redacted_at_ingest": True,
            "last_ingest_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "last_ingest_doc_id": doc_id,
            "last_ingest_patient_id": patient_id,
            "last_ingest_scan": scan_summary or {"ok": True, "n_texts": len(chunks),
                                                 "total_hits": 0},
        })
        meta["ingested_chunks"] = int(meta.get("ingested_chunks", 0)) + len(chunks)
        meta["last_live_doc_seq"] = max(
            int(meta.get("last_live_doc_seq", 0) or 0), _live_doc_seq(doc_id))
        _write_index_meta_atomic(self.index_dir, meta)
        return ids

    def retract_note(self, doc_id, patient_id=None):
        """Delete all chunks of one ingested note from Chroma and memory.

        Serialized with concurrent searches and live ingests by ``self._lock``.
        """
        with self._lock:
            return self._retract_note_locked(doc_id, patient_id=patient_id)

    def _retract_note_locked(self, doc_id, patient_id=None):
        """Delete chunks of one live note; caller must hold ``self._lock``.

        Only docs whose ids start with ``doc_ing_`` may be retracted here so
        the shipped synthetic corpus remains immutable.  The collection delete
        happens before the in-memory read model and BM25 statistics are rebuilt,
        and the index revision is bumped to invalidate derived caches.
        """
        from datetime import datetime, timezone
        from rank_bm25 import BM25Okapi

        doc_id = str(doc_id or "").strip()
        if not doc_id.startswith("doc_ing_"):
            raise ValueError("only live-ingested notes (doc_ing_*) can be retracted")
        idxs = [i for i, d in enumerate(self.doc_of)
                if d == doc_id and (patient_id is None or self.patient_of[i] == patient_id)]
        if not idxs:
            raise ValueError("note not found in the index")
        ids = [self.ids[i] for i in idxs]
        owner = self.patient_of[idxs[0]]
        self.collection.delete(ids=ids)

        drop = set(idxs)
        keep = [i for i in range(len(self.ids)) if i not in drop]
        self.ids = [self.ids[i] for i in keep]
        self.texts = [self.texts[i] for i in keep]
        self.metas = [self.metas[i] for i in keep]
        self.pos = {cid: i for i, cid in enumerate(self.ids)}
        self.by_patient = {}
        for i, m in enumerate(self.metas):
            self.by_patient.setdefault(m["patient_id"], []).append(i)
        self.doc_of = [m["doc_id"] for m in self.metas]
        self.patient_of = [m["patient_id"] for m in self.metas]
        self.bm25 = BM25Okapi([_norm(t).split() for t in self.texts])
        self.revision = int(getattr(self, "revision", 1)) + 1

        meta = _read_index_meta(self.index_dir)
        meta.update({
            "n_chunks": len(self.ids),
            "n_docs": len(set(self.doc_of)),
            "n_patients": len(self.by_patient),
            "last_retract_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "last_retract_doc_id": doc_id,
            "last_retract_patient_id": owner,
        })
        meta["ingested_chunks"] = max(0, int(meta.get("ingested_chunks", 0)) - len(ids))
        meta["retracted_chunks"] = int(meta.get("retracted_chunks", 0)) + len(ids)
        meta["last_live_doc_seq"] = max(
            int(meta.get("last_live_doc_seq", 0) or 0), _live_doc_seq(doc_id))
        _write_index_meta_atomic(self.index_dir, meta)
        return {"doc_id": doc_id, "patient_id": owner, "chunk_ids": ids,
                "n_removed": len(ids)}