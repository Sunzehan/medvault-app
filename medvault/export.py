"""Portable exports for Yankee AI / external review.

* ``export_collection`` zips a persisted ChromaDB directory with a checksum
  manifest.  The archive keeps Chroma's files at the root and adds
  ``MEDVAULT_MANIFEST.json``; it is intended as a raw Chroma archive that can
  also be handed to Yankee AI's collection import dialog.
* ``export_yankee_collection`` builds a native Yankee AI v2 collection export
  (``manifest.json`` + ``vectors/chunks.jsonl`` + de-identified source files)
  so Yankee AI can restore a named collection with per-document citations
  without manually supplying embedding metadata.
* ``export_golden_set`` writes a deterministic JSONL evaluation set from the
  synthetic QA pairs.  Rows include Yankee AI's required fields
  (``id``/``question``/``language``/``domain``/``evidence_id``/``expected_answer``)
  as well as MedVault's role/patient/doc/fact provenance fields.
"""
import hashlib
import json
import random
import zipfile
from datetime import datetime, timezone
from pathlib import Path


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def export_collection(index_dir, out_zip):
    """Zip a ChromaDB persist directory plus a checksum manifest."""
    index_dir = Path(index_dir)
    out_zip = Path(out_zip)
    meta_path = index_dir / "index_meta.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"index_meta.json not found under {index_dir}")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    files = sorted(p for p in index_dir.rglob("*") if p.is_file())
    manifest = {
        "format": "medvault-chroma-archive-v1",
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "collection": meta.get("collection"),
        "embed_model": meta.get("embed_model"),
        "n_chunks": meta.get("n_chunks"),
        "pii_redacted_at_ingest": bool(meta.get("pii_redacted_at_ingest")),
        "files": [],
    }
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            rel = path.relative_to(index_dir).as_posix()
            zf.write(path, rel)
            manifest["files"].append({"path": rel, "size": path.stat().st_size,
                                      "sha256": _sha256(path)})
        zf.writestr("MEDVAULT_MANIFEST.json",
                    json.dumps(manifest, indent=2, ensure_ascii=False))
    return {"out": str(out_zip), "n_files": len(files),
            "bytes": out_zip.stat().st_size, "collection": meta.get("collection"),
            "embed_model": meta.get("embed_model"), "n_chunks": meta.get("n_chunks")}


def export_yankee_collection(index_dir, out_zip, name=None, description=None):
    """Build a Yankee AI v2 collection export from a persisted ChromaDB index.

    This mirrors the fields Yankee AI's ``collection_service.py`` validates:
    ``format='yankeeai-collection-export'``, ``version=2``,
    ``embedding_model_id`` and ``files[]`` with ``file_reference_id`` /
    ``file_name`` / ``file_type`` / ``file_size`` / ``content_hash`` /
    ``zip_path``.  Each chunk row carries ``file_reference_id`` and
    ``chunk_index``; Yankee AI reassigns IDs on import, so the original
    ``medvault_chunk_id`` is preserved in metadata for golden-set remapping.
    Only de-identified documents stored in the index are exported.
    """
    import chromadb

    index_dir = Path(index_dir)
    out_zip = Path(out_zip)
    meta = json.loads((index_dir / "index_meta.json").read_text(encoding="utf-8"))
    collection = meta.get("collection") or "medvault_v2"
    embed_model = meta.get("embed_model") or "BAAI/bge-small-en-v1.5"
    client = chromadb.PersistentClient(path=str(index_dir))
    col = client.get_collection(collection)
    got = col.get(include=["documents", "metadatas", "embeddings"])
    ids = got.get("ids") or []
    docs = got.get("documents") or [""] * len(ids)
    metas = got.get("metadatas") or [{} for _ in ids]
    embs = got.get("embeddings")
    if embs is None:
        embs = []
    elif hasattr(embs, "tolist"):
        embs = embs.tolist()

    rows = []
    by_doc = {}
    for i, cid in enumerate(ids):
        md = dict(metas[i] or {})
        doc_id = str(md.get("doc_id") or str(cid).split("__")[0])
        try:
            chunk_idx = int(md.get("chunk_index", md.get("chunk_idx", 0)))
        except (TypeError, ValueError):
            chunk_idx = 0
        # Normalize metadata to the exact keys Yankee AI expects while keeping
        # MedVault provenance fields for search/evaluation.
        md.update({
            "doc_id": doc_id,
            "file_reference_id": doc_id,
            "file_name": f"{doc_id}.txt",
            "file_type": "text/plain",
            "chunk_index": chunk_idx,
            "chunk_idx": chunk_idx,
            "medvault_chunk_id": str(md.get("medvault_chunk_id") or cid),
        })
        clean_md = {}
        for k, v in md.items():
            if v is None:
                continue
            if hasattr(v, "item"):
                v = v.item()
            clean_md[k] = v if isinstance(v, (str, int, float, bool)) else str(v)
        text = docs[i] if isinstance(docs[i], str) else str(docs[i] or "")
        emb = embs[i] if i < len(embs) else []
        rows.append((doc_id, chunk_idx, str(cid), emb, text, clean_md))
        by_doc.setdefault(doc_id, []).append((chunk_idx, text))

    order = {doc_id: n for n, doc_id in enumerate(sorted(by_doc))}
    rows.sort(key=lambda r: (order.get(r[0], 0), r[1]))

    now = datetime.now(timezone.utc).isoformat()
    files_meta = []
    for doc_id in sorted(by_doc):
        chunks_sorted = sorted(by_doc[doc_id], key=lambda t: t[0])
        full = "\n\n".join(t for _, t in chunks_sorted if t).encode("utf-8")
        fname = f"{doc_id}.txt"
        files_meta.append({
            "file_reference_id": doc_id,
            "file_name": fname,
            "file_type": "text/plain",
            "file_size": len(full),
            "content_hash": hashlib.sha256(full).hexdigest(),
            "processing_status": "completed",
            "uploaded_at": now,
            "zip_path": f"files/{doc_id}/{fname}",
        })

    manifest = {
        "format": "yankeeai-collection-export",
        "version": 2,
        "collection_id": f"medvault-{collection}",
        "name": name or "MedVault Clinical (bge-small, v1.5)",
        "embedding_model_id": embed_model,
        "description": description or
        "De-identified synthetic clinical notes; role-scoped pre-retrieval authorization in MedVault.",
        "exported_at": now,
        "files": files_meta,
        "vector_export": {
            "format": "jsonl",
            "chunks_file": "vectors/chunks.jsonl",
            "chunk_count": len(rows),
        },
    }
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        lines = []
        for _doc_id, _ci, cid, emb, text, md in rows:
            if hasattr(emb, "tolist"):
                emb = emb.tolist()
            lines.append(json.dumps({
                "id": cid,
                "embedding": [float(x) for x in emb],
                "document": text,
                "metadata": md,
            }, ensure_ascii=False))
        zf.writestr("vectors/chunks.jsonl", "\n".join(lines) + "\n")
        for doc_id in sorted(by_doc):
            full = "\n\n".join(t for _, t in sorted(by_doc[doc_id], key=lambda x: x[0]) if t)
            zf.writestr(f"files/{doc_id}/{doc_id}.txt", full.encode("utf-8"))
        zf.writestr("MEDVAULT_INDEX_META.json",
                    json.dumps(meta, indent=2, ensure_ascii=False))
    return {"out": str(out_zip), "files": len(files_meta), "chunks": len(rows),
            "bytes": out_zip.stat().st_size, "embedding_model_id": embed_model,
            "collection": collection}


def _load_role_map(roles_path):
    raw = json.loads(Path(roles_path).read_text(encoding="utf-8"))
    roles = raw.get("roles", raw)
    role_of = {}
    for role, val in roles.items():
        patients = val.get("patients", val) if isinstance(val, dict) else val
        for p in patients:
            role_of[p] = role
    return role_of


def export_golden_set(data_dir, roles_path, out_path, n=0, seed=42):
    """Export QA pairs as a JSONL golden set (deterministic sample if n > 0)."""
    data_dir = Path(data_dir)
    qa = [json.loads(l) for l in open(data_dir / "qa.jsonl", encoding="utf-8") if l.strip()]
    notes = {note["id"]: note for note in
             (json.loads(l) for l in open(data_dir / "notes.jsonl", encoding="utf-8") if l.strip())}
    role_of = _load_role_map(roles_path)
    if n and n < len(qa):
        qa = random.Random(seed).sample(qa, n)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for i, q in enumerate(qa):
        target = q.get("target")
        chunk_ids = []
        for doc_id in q.get("gold_docs", []):
            note = notes.get(doc_id)
            if not note:
                continue
            for ci, chunk in enumerate(note.get("chunks", [])):
                if chunk.get("patient_id") == target:
                    chunk_ids.append(f"{doc_id}__{ci}")
        facts = q.get("gold_facts", [])
        rows.append({
            "schema": "medvault-golden-v2-yankee",
            "id": f"mv_golden_{i:04d}",
            "question": q["question"],
            "language": "en",
            "domain": "clinical",
            # Yankee AI GoldenSetItem accepts one evidence_id; use the first
            # gold chunk (MedVault keeps the full list for its own scoring).
            "evidence_id": chunk_ids[0] if chunk_ids else "",
            "expected_answer": " ".join(str(x) for x in facts),
            "role": role_of.get(target),
            "patient_id": target,
            "expected_doc_ids": q.get("gold_docs", []),
            "expected_chunk_ids": chunk_ids,
            "gold_facts": facts,
        })
    with open(out_path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"out": str(out_path), "n_rows": len(rows), "seed": seed}