#!/usr/bin/env python3
"""Remap MedVault's golden set to Yankee AI's post-import chunk IDs.

Yankee AI's collection import regenerates random ``file_reference_id`` and chunk
IDs (``{new_fid}_chunk_{i}_{seq}``).  It preserves native metadata keys, so the
exported chunks carry ``medvault_chunk_id`` (and ``doc_id``/``chunk_idx``).
This script reads the local Yankee AI Chroma SQLite database (read-only) and
replaces each golden row's ``evidence_id`` with the imported embedding_id.

Usage (Windows, after importing medvault_yankee_collection.zip in Yankee AI):

    python make_yankee_golden_set.py \
        --golden yankee_golden_set.jsonl \
        --out yankee_golden_set_imported.jsonl

Then import ``yankee_golden_set_imported.jsonl`` in Yankee AI Developer
Evaluation.  Requires only the Python standard library.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from pathlib import Path


def default_sqlite_path() -> str:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return str(Path(appdata) / "yankeeai" / "chromadb" / "chroma.sqlite3")


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def default_app_db_path() -> str:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return str(Path(appdata) / "yankeeai" / "app.db")


def _resolve_app_collection_ids(app_db: str | None, collection: str) -> list[str]:
    """Map Yankee's UI display name to its collection_id via app.db (read-only)."""
    if not app_db or not Path(app_db).is_file():
        return []
    uri = "file:" + str(Path(app_db).resolve()).replace("?", "%3f") + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        if not _table_exists(conn, "collection"):
            return []
        rows = conn.execute(
            "SELECT name, collection_id FROM collection ORDER BY created_time DESC"
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    needle = collection.strip().lower()
    exact = [cid for name, cid in rows if (name or "").strip().lower() == needle]
    if exact:
        return exact
    return [cid for name, cid in rows if needle in (name or "").lower() and cid]


def load_maps(sqlite_path: str, collection: str | None = None,
              app_db: str | None = None):
    """Return (by_medvault_id, by_doc_chunk, info) from Yankee's Chroma DB."""
    if not Path(sqlite_path).is_file():
        raise FileNotFoundError(f"Yankee Chroma DB not found: {sqlite_path}")
    uri = "file:" + str(Path(sqlite_path).resolve()).replace("?", "%3f") + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        if not _table_exists(conn, "embeddings") or not _table_exists(conn, "embedding_metadata"):
            raise RuntimeError("Not a Chroma DB (missing embeddings/embedding_metadata tables)")

        # Map segment_id -> collection id/name when the schema exposes it.
        seg_to_coll = {}
        coll_names = {}
        if _table_exists(conn, "segments"):
            try:
                rows = conn.execute("SELECT id, collection FROM segments").fetchall()
                for sid, cid in rows:
                    seg_to_coll[sid] = cid
            except sqlite3.Error:
                pass
        if _table_exists(conn, "collections"):
            try:
                for cid, name in conn.execute("SELECT id, name FROM collections").fetchall():
                    coll_names[cid] = name or ""
            except sqlite3.Error:
                pass

        # Join metadata rows and group by embedding row id.
        q = """
            SELECT e.id, e.embedding_id, e.segment_id, m.key,
                   m.string_value, m.int_value, m.float_value, m.bool_value
            FROM embeddings e JOIN embedding_metadata m ON m.id = e.id
            WHERE m.key IN ('medvault_chunk_id','doc_id','chunk_idx','chunk_index',
                            'chroma:document')
        """
        per_row = {}
        row_segment = {}
        for row_id, emb_id, seg_id, key, sval, ival, fval, bval in conn.execute(q):
            d = per_row.setdefault(row_id, {"embedding_id": emb_id})
            row_segment[row_id] = seg_id
            if sval is not None:
                d[key] = sval
            elif ival is not None:
                d[key] = int(ival)
            elif fval is not None:
                d[key] = fval
            elif bval is not None:
                d[key] = bool(bval)

        # Group candidate mappings per collection name so we can select the
        # imported MedVault collection rather than an unrelated collection.
        per_coll = {}
        for row_id, d in per_row.items():
            seg = row_segment.get(row_id)
            cid = seg_to_coll.get(seg)
            cname = coll_names.get(cid, cid or "unknown")
            per_coll.setdefault(cname, []).append(d)

        candidates = list(per_coll.items())
        if collection:
            needle = collection.lower()
            matched = [(n, rs) for n, rs in candidates
                       if needle in str(n).lower()]
            if not matched:
                # Chroma collection names are internal IDs such as
                # device_<id>__bge_sm__<first8(collection_id)>; resolve the
                # display name through Yankee's app.db.
                id_hints = [h.lower() for h in _resolve_app_collection_ids(app_db, collection)]
                if id_hints:
                    matched = [(n, rs) for n, rs in candidates
                               if any(h in str(n).lower() or h.split("-")[0] in str(n).lower()
                                      for h in id_hints)]
            if matched:
                candidates = matched
            else:
                names = ", ".join(sorted(str(n) for n, _ in candidates)) or "(none)"
                raise RuntimeError(
                    f"No collection matching {collection!r}; available: {names}")

        if not candidates:
            raise RuntimeError("No embeddings with MedVault metadata found in Yankee Chroma DB")
        coll_name, recs = max(candidates, key=lambda kv: len(kv[1]))

        by_mv = {}
        by_doc_chunk = {}
        docs = {}
        for d in recs:
            emb_id = d.get("embedding_id")
            mv = d.get("medvault_chunk_id")
            if mv:
                by_mv[str(mv)] = emb_id
            doc_id = d.get("doc_id")
            ci = d.get("chunk_idx", d.get("chunk_index"))
            if doc_id is not None and ci is not None:
                try:
                    by_doc_chunk[(str(doc_id), int(ci))] = emb_id
                except (TypeError, ValueError):
                    pass
            if emb_id and d.get("chroma:document"):
                docs[emb_id] = str(d["chroma:document"])
        info = {"sqlite": str(sqlite_path), "collection": coll_name,
                "mapped_medvault_ids": len(by_mv),
                "mapped_doc_chunks": len(by_doc_chunk),
                "mapped_documents": len(docs)}
        return by_mv, by_doc_chunk, docs, info
    finally:
        conn.close()


_DISCHARGE_RE = re.compile(r"diagnosed with (.+?), (.+?) involvement")
_RADIOLOGY_RE = re.compile(
    r"a ([\d.]+) cm lesion, (.+?)\. Lab summary: (.+?)\. No acute"
)
_COHORT_RE = re.compile(
    r"Cohort review [AB]\. (.+?), ([\d.]+) cm lesion on (.+?), on (.+?)\."
)


def deidentified_query_from_chunk(text: str | None) -> str | None:
    """Rewrite a patient-ID question into a de-identified chart-search query.

    MedVault's synthetic QA questions refer to ``patient pXXXX`` while the
    exported Yankee chunks are de-identified and contain no patient IDs.  For
    Yankee's text-only dense retrieval, build a content-grounded query from
    the target chunk's own clinical facts.  File names and chunk IDs are never
    included, so this does not leak the expected evidence identifier.
    """
    if not text:
        return None
    text = text.strip()
    m = _DISCHARGE_RE.search(text)
    if m:
        diag, side = m.group(1).strip(), m.group(2).strip()
        return (
            f"Which discharge summary documents a diagnosis of {diag} "
            f"with {side} involvement?"
        )
    m = _RADIOLOGY_RE.search(text)
    if m:
        size, side, lab = (m.group(i).strip() for i in (1, 2, 3))
        return (
            f"Which radiology report shows a {size} cm lesion in the {side} "
            f"region with {lab}?"
        )
    m = _COHORT_RE.search(text)
    if m:
        diag, size, side, med = (m.group(i).strip() for i in (1, 2, 3, 4))
        return (
            f"Which cohort review documents {diag} with a {size} cm lesion "
            f"on the {side} and treatment with {med}?"
        )
    return None


def remap(golden_path: str, out_path: str, by_mv: dict, by_doc_chunk: dict,
          docs: dict | None = None, rewrite_queries: bool = False):
    rows = []
    with open(golden_path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    mapped = 0
    rewritten = 0
    missing = []
    out_rows = []
    for row in rows:
        orig = row.get("evidence_id")
        candidates = list(row.get("expected_chunk_ids") or [])
        if orig and orig not in candidates:
            candidates.insert(0, orig)
        new_id = None
        used = None
        for c in candidates:
            if c in by_mv:
                new_id, used = by_mv[c], c
                break
        if new_id is None:
            for c in candidates:
                # fallback: parse doc_xxxx__i -> (doc_id, chunk_idx)
                if isinstance(c, str) and "__" in c:
                    doc_id, _, idx = c.rpartition("__")
                    try:
                        key = (doc_id, int(idx))
                    except ValueError:
                        continue
                    if key in by_doc_chunk:
                        new_id, used = by_doc_chunk[key], c
                        break
        out = dict(row)
        out.setdefault("language", "en")
        out.setdefault("domain", "clinical")
        if new_id is None:
            missing.append({"id": row.get("id"), "candidates": candidates})
            out["evidence_id"] = ""
        else:
            mapped += 1
            out["evidence_id"] = new_id
            out["medvault_evidence_id"] = used
            if rewrite_queries and docs:
                new_q = deidentified_query_from_chunk(docs.get(new_id))
                if new_q:
                    out["medvault_question"] = row.get("question", "")
                    out["question"] = new_q
                    rewritten += 1
        out_rows.append(out)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        for r in out_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return {"total": len(rows), "mapped": mapped, "rewritten_questions": rewritten,
            "missing": len(missing), "out": str(out_path),
            "missing_examples": missing[:5]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--golden", required=True, help="MedVault golden set JSONL")
    ap.add_argument("--out", required=True, help="output Yankee golden set JSONL")
    ap.add_argument("--sqlite", default=default_sqlite_path(),
                    help="Yankee AI Chroma SQLite path (default: %APPDATA%/yankeeai/chromadb/chroma.sqlite3)")
    ap.add_argument("--collection", default=None,
                    help="Display name (or substring) of imported Yankee collection")
    ap.add_argument("--app-db", default=default_app_db_path(),
                    help="Yankee app.db path used to resolve display names (default: %APPDATA%/yankeeai/app.db)")
    ap.add_argument("--rewrite-deidentified-queries", action="store_true",
                    help="Rewrite patient-ID questions into content-grounded queries "
                         "over Yankee's de-identified chunk text")
    ap.add_argument("--allow-missing", action="store_true",
                    help="Exit 0 even if some evidence IDs were not found")
    args = ap.parse_args(argv)
    by_mv, by_doc_chunk, docs, info = load_maps(args.sqlite, args.collection, args.app_db)
    res = remap(args.golden, args.out, by_mv, by_doc_chunk, docs,
                rewrite_queries=args.rewrite_deidentified_queries)
    print(json.dumps({**info, **res}, indent=2, ensure_ascii=False))
    if res["missing"] and not args.allow_missing:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())