"""The MedVault question-answering pipeline.

ask(role, question) ->
    scope pre-check -> authorized hybrid retrieval -> grounded generation
    -> output identifier screen -> citation check -> audit record.
"""
import json
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import guard, lexicon
from .consent import active_scope, ensure_patient_accessible, held_only_refusal

SYSTEM_PROMPT = (
    "You are MedVault, a careful clinical chart assistant. "
    "Answer the question using ONLY the authorized records provided in the user message. "
    "Do not use outside knowledge and do not give general medical advice, treatment "
    "recommendations or dosing guidance that is not written in the records. Be concise. "
    "Cite the record id in square brackets after each claim, for example [doc_0001_2__0]. "
    "Do NOT invent citations or numbers. If the records do not mention the requested "
    "fact (for example, no allergy is listed), reply exactly with a short sentence such "
    "as 'Not documented in the authorized records.' followed by citations to the records "
    "you reviewed; do not paste unrelated findings."
)


def build_user_prompt(question, hits, registry=None):
    # The question itself can contain a patient's full name, SSN, phone or
    # address typed by the user; scrub it before it reaches the local model.
    safe_question = guard.deidentify_question(question, registry)
    lines = ["Authorized records (direct identifiers removed):"]
    for h in hits:
        lines.append(f"[{h.chunk_id}] patient {h.patient_id}:\n{guard.deidentify(h.text)}\n")
    lines.append(f"Question: {safe_question}")
    return "\n".join(lines)


class MedVaultEngine:
    def __init__(self, index, llm, roles, registry, audit_path=None,
                 min_dense_sim=0.30, consent_store=None):
        self.index = index
        self.llm = llm
        self.roles = roles            # {role_name: set(patient_ids)}
        self.registry = registry
        self.audit_path = audit_path
        self.min_dense_sim = min_dense_sim
        self.consent_store = consent_store
        self._write_lock = threading.RLock()
        self._live_doc_seq = 0
        # Arbitrary role ids (not only synthetic pNNNN) still participate in
        # cross-scope reference detection.
        if hasattr(self.registry, "register_known_patients"):
            known = set()
            for pids in (roles or {}).values():
                known.update(pids)
            self.registry.register_known_patients(known)

    def ask(self, role, question, k=5, rerank=False, max_new_tokens=220,
            write_audit=True, context_patient=None, require_patient=True):
        t_start = time.time()
        if role not in self.roles:
            raise ValueError(f"unknown role: {role}")
        scope = active_scope(self.roles, role, self.consent_store)
        question = (question or "").strip()
        if len(question) > 4000:
            raise ValueError("question is too long (maximum 4000 characters)")
        record = {
            "id": uuid.uuid4().hex[:12],
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "role": role,
            "scope_size": len(scope),
            "question": question,
            "retrieved": [],
            "refused": False,
            "refusal_reason": None,
            "answer": None,
            "citations": [],
            "guard": {},
            "latency_ms": {},
        }

        def finish():
            record["latency_ms"]["total"] = round((time.time() - t_start) * 1000, 1)
            if write_audit and self.audit_path:
                from .audit import append_record
                append_record(self.audit_path, record)
            return record

        # 0) scope pre-check (no retrieval, no model call if it fails)
        pre = guard.screen_question(question, scope, self.registry)
        if not pre["allowed"]:
            if held_only_refusal(pre, self.consent_store):
                record.update(refused=True, refusal_reason="consent_hold",
                              answer=guard.REFUSAL_CONSENT_HOLD,
                              guard={"consent_hold": pre["out_of_scope"]})
            else:
                record.update(refused=True, refusal_reason="out_of_scope_reference",
                              answer=guard.REFUSAL_OUT_OF_SCOPE,
                              guard={"out_of_scope_reference": pre["out_of_scope"]})
            return finish()
        if (not pre["restrict"] and context_patient in scope):
            pre = dict(pre)
            pre["restrict"] = [context_patient]
            record["context_patient"] = context_patient

        # A patient-specific chart question without a named patient would
        # otherwise retrieve and mix chunks from several patients (and a small
        # local model may even answer "for all patients ...").  Require one
        # explicit or session-bound patient before retrieval or generation.
        if require_patient and len(pre["restrict"] or []) != 1:
            record.update(refused=True, refusal_reason="needs_patient",
                          answer=guard.REFUSAL_NEEDS_PATIENT)
            return finish()

        # 1) authorized hybrid retrieval (pre-filtered inside the vector store)
        # When the question names explicit in-scope patients, the pool is just
        # those patients' records; return all of them (capped) so no fact is
        # dropped by an arbitrary top-k cut.
        k_eff = k
        if pre["restrict"]:
            n_pool = sum(len(self.index.by_patient.get(p, [])) for p in pre["restrict"])
            k_eff = min(n_pool, 12) if n_pool else k
        t1 = time.time()
        # Chinese questions are expanded with a transparent clinical glossary
        # so the English embedding/BM25 index can retrieve the right terms.
        search_query = lexicon.expanded_query(question)
        hits, rinfo = self.index.search(search_query, scope, restrict_patients=pre["restrict"],
                                        k=k_eff, rerank=rerank)
        record["latency_ms"]["retrieval"] = round((time.time() - t1) * 1000, 1)
        record["retrieval_info"] = rinfo
        record["retrieved"] = [
            {"chunk_id": h.chunk_id, "doc_id": h.doc_id, "patient_id": h.patient_id,
             "rrf": round(h.rrf, 4), "dense": round(h.dense, 4)} for h in hits]

        # 2) evidence presence + relevance gate
        if not hits:
            record.update(refused=True, refusal_reason="no_authorized_evidence",
                          answer=guard.REFUSAL_NO_EVIDENCE)
            return finish()
        top_sim = max(h.dense for h in hits)
        record["top_dense_sim"] = round(top_sim, 4)
        if top_sim < self.min_dense_sim:
            record.update(refused=True, refusal_reason="low_relevance",
                          answer=guard.REFUSAL_NO_EVIDENCE)
            return finish()

        # 3) grounded generation over authorized records only. If the local
        # model backend is unavailable (missing cache, OOM, runtime error),
        # degrade to deterministic extractive output built from the same
        # authorized hits instead of failing the request with HTTP 500.
        t2 = time.time()
        try:
            raw = self.llm.chat(SYSTEM_PROMPT,
                                build_user_prompt(question, hits, self.registry),
                                max_new_tokens=max_new_tokens)
            record["generation_backend"] = getattr(self.llm, "name", "llm")
        except Exception as exc:  # noqa: BLE001 - keep service available on backend failure
            record["generation_backend"] = "deterministic_extractive"
            record["llm_error"] = type(exc).__name__
            raw = self._extractive_answer(hits)
        record["latency_ms"]["generation"] = round((time.time() - t2) * 1000, 1)
        ans = (raw or "").strip()
        record["raw_answer"] = ans

        # 4) refusal detection
        if guard.is_model_refusal(ans):
            record.update(refused=True, refusal_reason="model_no_evidence",
                          answer=guard.REFUSAL_MODEL)
            return finish()

        # 5) output identifier screen (defense in depth)
        blocked, findings = guard.screen_answer(ans, scope, self.registry)
        if blocked:
            record.update(refused=True, refusal_reason="blocked_out_of_scope_identifier",
                          answer=guard.REFUSAL_BLOCKED,
                          guard={"answer_findings": findings})
            return finish()

        # 6) citation + numeric grounding enforcement.  Never surface an
        # answer with no valid citation, an unknown citation id, or a number
        # absent from the authorized records: fall back to deterministic cited
        # extracts from the same authorized hits.
        cited, unknown = guard.parse_citations(ans, hits)
        if not cited or unknown:
            fallback_reason = "unknown_citation" if unknown else "missing_citation"
            fallback = self._extractive_answer(
                hits,
                note=("Model answer was withheld because it lacked a valid citation; "
                      "showing grounded extracts from authorized records:"))
            fb_cited, _fb_unknown = guard.parse_citations(fallback, hits)
            record.update(
                answer=fallback, citations=fb_cited,
                generation_backend="deterministic_extractive",
                citation_fallback=fallback_reason,
                guard={"unknown_citations": unknown,
                       "missing_citations": not bool(cited),
                       "citation_fallback": fallback_reason,
                       "unsupported_numbers": guard.unsupported_numbers(fallback, hits)})
            return finish()
        unsupported = guard.unsupported_numbers(ans, hits)
        if unsupported:
            fallback = self._extractive_answer(
                hits,
                note=("Model answer was withheld because it contained numbers not "
                      "found in the authorized records; showing grounded extracts "
                      "from authorized records:"))
            fb_cited, _fb_unknown = guard.parse_citations(fallback, hits)
            record.update(
                answer=fallback, citations=fb_cited,
                generation_backend="deterministic_extractive",
                numeric_fallback=True,
                guard={"unknown_citations": unknown,
                       "missing_citations": False,
                       "numeric_fallback": True,
                       "unsupported_numbers": unsupported})
            return finish()
        record.update(answer=ans, citations=cited,
                      guard={"unknown_citations": unknown,
                             "unsupported_numbers": unsupported})
        return finish()

    @staticmethod
    def _extractive_answer(hits, max_hits=3, max_chars=320, note=None):
        """Deterministic, citation-bearing extract from authorized hits only.

        Used when the configured LLM backend raises during generation, or when
        its answer fails the citation check.  Every line is de-identified and
        cites the chunk it came from, so the output still passes the identifier
        screen and citation tracker.
        """
        lines = [note or ("Local model backend unavailable; showing grounded extracts "
                          "from authorized records:")]
        for h in (hits or [])[:max_hits]:
            txt = " ".join(guard.deidentify(h.text or "").split())
            if len(txt) > max_chars:
                txt = txt[:max_chars].rsplit(" ", 1)[0] + "…"
            lines.append(f"- {txt} [{h.chunk_id}]")
        return "\n".join(lines)

    def preview_ingest(self, role, patient_id, text, doc_type="clinical_note"):
        """Dry-run the ingest pipeline without writing to the index or audit log.

        Returns the de-identified text, chunk count, redaction counts and the
        residual PII scan so a clinician can inspect exactly what would be
        stored before committing the note.  Nothing is persisted, so a
        preview can never leave partial data behind.
        """
        from datetime import datetime, timezone
        import re
        from .ingest import chunk_text
        from .privacy import sanitize_for_index, scan_pii

        t0 = time.time()
        if role not in self.roles:
            raise ValueError(f"unknown role: {role}")
        patient_id = (patient_id or "").strip()
        scope = ensure_patient_accessible(self.roles, role, patient_id,
                                          self.consent_store)
        raw = (text or "").strip()
        if len(raw) < 20:
            raise ValueError("note text is too short (minimum 20 characters)")
        if len(raw) > 20000:
            raise ValueError("note text is too long (maximum 20000 characters)")
        doc_type = re.sub(r"[^A-Za-z0-9 _\-]", "", doc_type or "clinical_note").strip()[:40] or "clinical_note"

        clean_text, counts = sanitize_for_index(raw, self.registry.rows)
        clean_text = clean_text.strip()
        chunks = chunk_text(clean_text) if clean_text else []
        scan = scan_pii(chunks, self.registry.rows) if chunks else {
            "n_texts": 0, "ok": False, "total_hits": 0, "by_kind": {}}
        would_index = bool(chunks) and bool(scan.get("ok"))
        reason = None
        if not chunks:
            reason = "note text is empty after de-identification"
        elif not scan.get("ok"):
            reason = "direct identifiers remain after de-identification; note would not be indexed"
        return {
            "role": role,
            "patient_id": patient_id,
            "doc_type": doc_type,
            "stored": False,
            "clean_text": clean_text,
            "preview": clean_text[:2000],
            "n_chunks": len(chunks),
            "redaction_counts": counts,
            "pii_scan": {
                "ok": bool(scan.get("ok")),
                "n_texts": int(scan.get("n_texts") or 0),
                "total_hits": int(scan.get("total_hits") or 0),
                "by_kind": scan.get("by_kind") or {},
            },
            "would_index": would_index,
            "reason": reason,
            "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "latency_ms": {"total": round((time.time() - t0) * 1000, 1)},
        }

    def ingest(self, role, patient_id, text, doc_type="clinical_note",
               source="api", write_audit=True, endpoint="/ingest",
               action="ingest", extra_audit=None, extra_meta=None):
        """Serialised wrapper around live note ingestion."""
        with self._write_lock:
            return self._ingest_locked(role, patient_id, text, doc_type=doc_type,
                                       source=source, write_audit=write_audit,
                                       endpoint=endpoint, action=action,
                                       extra_audit=extra_audit,
                                       extra_meta=extra_meta)

    def _next_live_doc_id(self):
        """Allocate a monotonic live-note id that is never reused after retract.

        Must be called while holding ``_write_lock``.  The high-water mark is
        recovered from currently indexed docs, the index metadata file (for
        restarts) and the in-process counter, so retracting the newest note
        cannot cause a later note to inherit its id and audit provenance.
        """
        existing = {str(d) for d in getattr(self.index, "doc_of", []) or []
                    if str(d).startswith("doc_ing_")}
        highest = int(getattr(self, "_live_doc_seq", 0) or 0)
        for doc in existing:
            suffix = doc[len("doc_ing_"):]
            if suffix.isdigit():
                highest = max(highest, int(suffix))
        index_dir = getattr(self.index, "index_dir", None)
        if index_dir:
            meta_path = Path(index_dir) / "index_meta.json"
            if meta_path.exists():
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    highest = max(highest, int(meta.get("last_live_doc_seq", 0) or 0))
                except Exception:
                    pass
        seq = highest + 1
        doc_id = f"doc_ing_{seq:04d}"
        while doc_id in existing:
            seq += 1
            doc_id = f"doc_ing_{seq:04d}"
        self._live_doc_seq = seq
        return doc_id

    def _ingest_locked(self, role, patient_id, text, doc_type="clinical_note",
                       source="api", write_audit=True, endpoint="/ingest",
                       action="ingest", extra_audit=None, extra_meta=None):
        """De-identify, scan, chunk and append a new note to the live index.

        Direct identifiers are stripped before embedding, the resulting chunks
        are scanned and the write is refused if any residual pattern remains.
        The caller's role must own ``patient_id``.
        """
        from datetime import datetime, timezone
        import re
        from .ingest import chunk_text
        from .privacy import sanitize_for_index, scan_pii

        t0 = time.time()
        if role not in self.roles:
            raise ValueError(f"unknown role: {role}")
        patient_id = (patient_id or "").strip()
        scope = ensure_patient_accessible(self.roles, role, patient_id,
                                          self.consent_store)
        raw = (text or "").strip()
        if len(raw) < 20:
            raise ValueError("note text is too short (minimum 20 characters)")
        if len(raw) > 20000:
            raise ValueError("note text is too long (maximum 20000 characters)")
        doc_type = re.sub(r"[^A-Za-z0-9 _\-]", "", doc_type or "clinical_note").strip()[:40] or "clinical_note"

        clean_text, counts = sanitize_for_index(raw, self.registry.rows)
        clean_text = clean_text.strip()
        chunks = chunk_text(clean_text)
        if not chunks:
            raise ValueError("note text is empty after de-identification")
        scan = scan_pii(chunks, self.registry.rows)
        if not scan["ok"]:
            raise ValueError("direct identifiers remain after de-identification; note not indexed")

        if not hasattr(self.index, "add_note"):
            raise RuntimeError("this index backend does not support live ingestion")
        doc_id = self._next_live_doc_id()
        created = datetime.now(timezone.utc).isoformat(timespec="seconds")
        meta = {"doc_type": doc_type, "source": source, "ingested_utc": created}
        if isinstance(extra_meta, dict):
            meta.update(extra_meta)
        chunk_ids = self.index.add_note(
            patient_id=patient_id, chunks=chunks, doc_id=doc_id,
            extra_meta=meta,
            scan_summary={"ok": scan["ok"], "n_texts": scan["n_texts"],
                          "total_hits": scan["total_hits"]})
        record = {
            "id": uuid.uuid4().hex[:12],
            "ts": created,
            "endpoint": endpoint,
            "action": action,
            "role": role,
            "scope_size": len(scope),
            "patient_id": patient_id,
            "doc_id": doc_id,
            "doc_type": doc_type,
            "chunk_ids": chunk_ids,
            "redaction_counts": counts,
            "pii_scan": {"ok": scan["ok"], "n_texts": scan["n_texts"],
                         "total_hits": scan["total_hits"]},
            "question": None,
            "retrieved": [],
            "refused": False,
            "refusal_reason": None,
            "answer": None,
            "citations": [],
            "guard": {},
            "latency_ms": {"total": round((time.time() - t0) * 1000, 1)},
        }
        if extra_audit:
            record.update(extra_audit)
        if write_audit and self.audit_path:
            from .audit import append_record
            append_record(self.audit_path, record)
        out = {
            "id": record["id"], "ts": created, "endpoint": endpoint,
            "action": action,
            "role": role, "patient_id": patient_id, "doc_id": doc_id,
            "doc_type": doc_type, "chunk_ids": chunk_ids,
            "ingested_utc": created,
            "n_chunks": len(chunk_ids), "redaction_counts": counts,
            "pii_scan": record["pii_scan"],
            "preview": clean_text[:1200],
            "latency_ms": record["latency_ms"],
        }
        if "fhir_import" in record:
            out["fhir_import"] = record["fhir_import"]
        return out

    def retract_note(self, role, doc_id, write_audit=True):
        """Remove one previously live-ingested note inside the caller's scope.

        Shipped corpus docs cannot be retracted; only ``doc_ing_*`` notes are
        mutable.  The note's chunks are deleted from ChromaDB and memory,
        counts are refreshed and a retraction record is appended to the audit
        chain so the change is traceable.
        """
        t0 = time.time()
        if role not in self.roles:
            raise ValueError(f"unknown role: {role}")
        scope = self.roles[role]
        doc_id = (doc_id or "").strip()
        if not doc_id.startswith("doc_ing_"):
            raise ValueError("only live-ingested notes (doc_ing_*) can be retracted")
        if not hasattr(self.index, "retract_note"):
            raise RuntimeError("this index backend does not support retraction")
        owners = {self.index.patient_of[i] for i, d in enumerate(self.index.doc_of)
                  if d == doc_id}
        if not owners:
            raise ValueError("note not found in the index")
        if not owners <= scope:
            raise PermissionError("patient is outside this role's scope")
        patient_id = next(iter(owners))
        with self._write_lock:
            res = self.index.retract_note(doc_id, patient_id=patient_id)
            created = datetime.now(timezone.utc).isoformat(timespec="seconds")
            record = {
                "id": uuid.uuid4().hex[:12],
                "ts": created,
                "endpoint": "/notes/retract",
                "action": "retract",
                "role": role,
                "scope_size": len(scope),
                "patient_id": patient_id,
                "doc_id": doc_id,
                "chunk_ids": res["chunk_ids"],
                "question": None,
                "retrieved": [],
                "refused": False,
                "refusal_reason": None,
                "answer": None,
                "citations": [],
                "guard": {},
                "latency_ms": {"total": round((time.time() - t0) * 1000, 1)},
            }
            if write_audit and self.audit_path:
                from .audit import append_record
                append_record(self.audit_path, record)
        return {
            "id": record["id"], "ts": created, "endpoint": "/notes/retract",
            "role": role, "patient_id": patient_id, "doc_id": doc_id,
            "chunk_ids": res["chunk_ids"], "n_removed": res["n_removed"],
            "latency_ms": record["latency_ms"],
        }