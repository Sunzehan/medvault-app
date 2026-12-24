"""The MedVault question-answering pipeline.

ask(role, question) ->
    scope pre-check -> authorized hybrid retrieval -> grounded generation
    -> output identifier screen -> citation check -> audit record.
"""
import json
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import extract, guard, lexicon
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


def build_user_prompt(question, hits, registry=None, max_evidence_chars=7000):
    # The question itself can contain a patient's full name, SSN, phone or
    # address typed by the user; scrub it before it reaches the local model.
    safe_question = guard.deidentify_question(question, registry)
    lines = ["Authorized records (direct identifiers removed):"]
    used = 0
    for h in hits:
        header = f"[{h.chunk_id}] patient {h.patient_id}:\n"
        body = guard.deidentify(h.text or "")
        remaining = max_evidence_chars - used
        # Always keep at least one evidence block when a chunk is huge; for
        # later chunks stop once the prompt budget is exhausted so a small
        # local model never silently truncates the system instructions.
        if lines[1:] and remaining < len(header) + 80:
            break
        room = max(120, remaining - len(header))
        if len(body) > room:
            body = body[:room].rsplit(" ", 1)[0] + "…"
        block = header + body + "\n"
        lines.append(block)
        used += len(block)
        if used >= max_evidence_chars:
            break
    lines.append(f"Question: {safe_question}")
    return "\n".join(lines)


# Structured chart-field recovery.  When the model says "not documented" for a
# direct field question but the authorized chart does contain that field, the
# deterministic extractor restores the recorded value with its citation.
_FIELD_LABELS_EN = {
    "diagnosis": "Diagnosis", "size": "Lesion size", "side": "Side",
    "drug": "Medication", "visit": "Visit date", "lab": "Lab",
}
_FIELD_LABELS_ZH = {
    "diagnosis": "诊断", "size": "病灶大小", "side": "侧别",
    "drug": "用药", "visit": "就诊日期", "lab": "化验",
}
_LAB_GROUP_PATTERNS = {
    "creatinine": r"\bcreatinine\b|肌酐",
    "glucose": r"\bglucose\b|血糖",
    "potassium": r"\bpotassium\b|血钾",
    "sodium": r"\bsodium\b|血钠",
    "hemoglobin": r"\bhemoglobin\b(?!\s*a1c)|血红蛋白",
    "platelets": r"\bplatelets?\b|血小板",
    "wbc": r"\bwbc\b|白细胞",
    "tsh": r"\btsh\b|促甲状腺激素",
    "alt": r"\balt\b|谷丙转氨酶|丙氨酸氨基转移酶",
    "ast": r"\bast\b|谷草转氨酶|天冬氨酸氨基转移酶",
    "bilirubin": r"\bbilirubin\b|胆红素",
    "albumin": r"\balbumin\b|白蛋白",
    "egfr": r"\begfr\b|肾小球滤过率",
    "troponin": r"\btroponin\b|肌钙蛋白",
    "lactate": r"\blactate\b|乳酸",
}
_LAB_GROUP_VALUE = {
    "a1c": r"a1c",
    "creatinine": r"creatinine", "glucose": r"glucose",
    "potassium": r"potassium", "sodium": r"sodium",
    "hemoglobin": r"\bhemoglobin\b(?!\s*a1c)",
    "platelets": r"platelet", "wbc": r"wbc", "tsh": r"tsh",
    "alt": r"\balt\b", "ast": r"\bast\b", "bilirubin": r"bilirubin",
    "albumin": r"albumin", "egfr": r"egfr", "troponin": r"troponin",
    "lactate": r"lactate",
}


def question_fields(question):
    """Fields explicitly asked by a direct chart question (en/zh)."""
    q = (question or "").strip()
    if not q:
        return {}
    ql = q.lower()
    hay = ql + " " + lexicon.expanded_query(q).lower()
    fields = {}
    if re.search(r"\bdiagnos|\bimpression\b|\bcondition\b|"
                 r"\bwhat\s+(?:disease|illness)\b|carcinoma|adenocarcinoma|"
                 r"\bcancer\b|诊断", hay):
        fields["diagnosis"] = None
    if re.search(r"\b(?:lesion|tumou?r|mass|nodule)\s+size\b|\bsize\b|"
                 r"\bhow\s+(?:big|large)\b|diameter|病灶大小|病变大小|"
                 r"肿块大小|肿瘤大小|大小|直径", hay):
        fields["size"] = None
    if re.search(r"\b(?:which|what)\s+side\b|\blaterality\b|"
                 r"\bleft\s+or\s+right\b|\bside\s+of\b|"
                 r"\b(?:lesion|tumou?r|mass|nodule)\s+side\b|"
                 r"\bside\s+of\s+(?:the\s+)?(?:lesion|tumou?r|mass|nodule)\b|"
                 r"哪侧|哪一边|左侧还是右侧|侧别", hay):
        fields["side"] = None
    allergy = bool(re.search(r"\ballerg|过敏", hay))
    if not allergy and re.search(
            r"\bmedications?\b|\bmeds\b|\bdrugs?\b|\bprescription\b|"
            r"\btreatment\s+plan\b|\btaking\b|用药|药物|处方|服用|治疗方案",
            hay):
        fields["drug"] = None
    if re.search(r"\bvisit\s+date\b|\bdate\s+of\s+(?:last\s+)?visit\b|"
                 r"\blatest\s+visit\b|\bappointment\b|就诊日期|随访日期|"
                 r"就诊时间|什么时候就诊", hay):
        fields["visit"] = None
    lab_groups = []
    if re.search(r"\ba1c\b|hba1c|hemoglobin\s*a1c|糖化血红蛋白|糖化", hay):
        lab_groups.append("a1c")
    for g, pat in _LAB_GROUP_PATTERNS.items():
        if g == "hemoglobin" and "a1c" in lab_groups:
            continue
        if re.search(pat, hay):
            lab_groups.append(g)
    if lab_groups:
        fields["lab"] = {"groups": lab_groups}
    elif re.search(r"\blabs?\b|\blaboratory\b|化验|实验室检查|检验结果|检查结果", hay):
        fields["lab"] = {"groups": None}
    return fields


def _lab_value_matches(value, groups):
    v = (value or "").lower()
    for g in groups:
        pat = _LAB_GROUP_VALUE.get(g)
        if pat and re.search(pat, v, re.I):
            return True
    return False


def structured_answer(question, hits, patient_id):
    """Deterministic field answer from authorized hits, or None.

    Returns ``(text, citations)``.  Only fields explicitly asked in the
    question are included; every line cites the chunk that states the value.
    """
    if not patient_id:
        return None
    spec = question_fields(question)
    if not spec:
        return None
    facts = extract.all_facts_for_patient(hits, patient_id)
    if not facts:
        return None
    labels = _FIELD_LABELS_ZH if lexicon.has_cjk(question) else _FIELD_LABELS_EN
    lines, cites = [], []
    for field in extract.FIELD_ORDER:
        if field not in spec:
            continue
        entries = list(facts.get(field) or [])
        if field == "lab":
            groups = (spec.get("lab") or {}).get("groups")
            if groups:
                entries = [e for e in entries
                           if _lab_value_matches(e.get("value"), groups)]
        for entry in entries[:4]:
            value = " ".join(str(entry.get("value") or "").split())
            cid = entry.get("chunk_id")
            if not value or not cid:
                continue
            lines.append(f"- {labels[field]}: {value} [{cid}]")
            if cid not in cites:
                cites.append(cid)
    if not lines:
        return None
    return "\n".join(lines), cites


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
            "endpoint": "/ask",
            "action": "ask",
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

        # 6) citation, numeric, and clinical assertion grounding enforcement.
        # Never surface an answer with no valid citation, an unknown citation
        # id, a number absent from the cited records, or a laterality, stage,
        # medication, allergy, negation or diagnosis claim contradicted by (or
        # absent from) the cited records.  Fall back to deterministic grounded
        # facts/extracts from the same authorized hits.
        patient_id = (pre["restrict"][0]
                      if len(pre["restrict"] or []) == 1 else None)
        cited, unknown = guard.parse_citations(ans, hits)
        if not cited or unknown:
            fallback_reason = "unknown_citation" if unknown else "missing_citation"
            fb = self._guarded_fallback(
                question, hits, patient_id, scope,
                note=("Model answer was withheld because it lacked a valid citation; "
                      "showing grounded extracts from authorized records:"))
            if fb is None:
                record.update(
                    refused=True, refusal_reason="fallback_blocked",
                    answer=guard.REFUSAL_NO_EVIDENCE,
                    generation_backend="deterministic_extractive",
                    guard={"unknown_citations": unknown,
                           "missing_citations": not bool(cited),
                           "citation_fallback": fallback_reason,
                           "fallback_blocked": True})
                return finish()
            fallback, fb_cited = fb
            record.update(
                answer=fallback, citations=fb_cited,
                generation_backend="deterministic_extractive",
                citation_fallback=fallback_reason,
                guard={"unknown_citations": unknown,
                       "missing_citations": not bool(cited),
                       "citation_fallback": fallback_reason,
                       "unsupported_numbers": [],
                       "clinical_conflicts": []})
            return finish()
        cited_hits = [h for h in hits if h.chunk_id in set(cited)]
        unsupported = guard.unsupported_numbers(ans, cited_hits)
        if unsupported:
            fb = self._guarded_fallback(
                question, hits, patient_id, scope,
                note=("Model answer was withheld because it contained numbers not "
                      "found in the cited records; showing grounded extracts "
                      "from authorized records:"))
            if fb is None:
                record.update(
                    refused=True, refusal_reason="fallback_blocked",
                    answer=guard.REFUSAL_NO_EVIDENCE,
                    generation_backend="deterministic_extractive",
                    numeric_fallback=True,
                    guard={"unknown_citations": [],
                           "missing_citations": False,
                           "numeric_fallback": True,
                           "unsupported_numbers": unsupported,
                           "fallback_blocked": True})
                return finish()
            fallback, fb_cited = fb
            record.update(
                answer=fallback, citations=fb_cited,
                generation_backend="deterministic_extractive",
                numeric_fallback=True,
                guard={"unknown_citations": [],
                       "missing_citations": False,
                       "numeric_fallback": True,
                       "unsupported_numbers": unsupported,
                       "clinical_conflicts": []})
            return finish()
        conflicts = guard.clinical_conflicts(ans, cited_hits)
        if conflicts:
            fb = self._guarded_fallback(
                question, hits, patient_id, scope,
                note=("Model answer was withheld because it contradicted or was not "
                      "supported by the cited records; showing grounded extracts "
                      "from authorized records:"))
            if fb is None:
                record.update(
                    refused=True, refusal_reason="fallback_blocked",
                    answer=guard.REFUSAL_NO_EVIDENCE,
                    generation_backend="deterministic_extractive",
                    assertion_fallback=True,
                    guard={"unknown_citations": [],
                           "missing_citations": False,
                           "numeric_fallback": False,
                           "assertion_fallback": True,
                           "clinical_conflicts": conflicts,
                           "fallback_blocked": True})
                return finish()
            fallback, fb_cited = fb
            record.update(
                answer=fallback, citations=fb_cited,
                generation_backend="deterministic_extractive",
                assertion_fallback=True,
                guard={"unknown_citations": [],
                       "missing_citations": False,
                       "numeric_fallback": False,
                       "unsupported_numbers": [],
                       "assertion_fallback": True,
                       "clinical_conflicts": conflicts})
            return finish()
        if guard.is_negative_finding(ans):
            recovered = structured_answer(question, hits, patient_id)
            if recovered:
                text, rcites = recovered
                r_hits = [h for h in hits if h.chunk_id in set(rcites)] or hits
                # v2.9.7: the recovered chart value must itself pass the same
                # identifier / numeric / clinical-conflict checks, against the
                # chunks it cites (not every retrieved hit).
                r_problems = self._fallback_problems(text, r_hits, scope)
                if not r_problems:
                    record.update(
                        answer=text, citations=rcites,
                        generation_backend="deterministic_extractive",
                        structured_recovery=True,
                        guard={"unknown_citations": [],
                               "missing_citations": False,
                               "unsupported_numbers": [],
                               "structured_recovery": "model_reported_absent_but_record_has_field",
                               "clinical_conflicts": []})
                    return finish()
        record.update(answer=ans, citations=cited,
                      guard={"unknown_citations": unknown,
                             "unsupported_numbers": unsupported,
                             "clinical_conflicts": []})
        return finish()

    def _fallback_problems(self, text, hits, scope):
        """Output-guard problems of a deterministic fallback text (v2.9.7)."""
        problems = {}
        if not text:
            return {"empty": True}
        blocked, findings = guard.screen_answer(text, scope, self.registry)
        if blocked:
            problems["out_of_scope_identifiers"] = findings
        bad_numbers = guard.unsupported_numbers(text, hits)
        if bad_numbers:
            problems["unsupported_numbers"] = bad_numbers
        conflicts = guard.clinical_conflicts(text, hits)
        if conflicts:
            problems["clinical_conflicts"] = conflicts
        return problems

    def _guarded_fallback(self, question, hits, patient_id, scope, note):
        """Build a fallback and re-run every output guard on it (v2.9.7).

        Returns ``(text, citations)`` or ``None`` when no safe fallback can be
        produced.  The structured/extractive fallback is checked for
        out-of-scope identifiers, unsupported numbers and clinical conflicts
        against the chunks it cites.  If it fails, degrade to a verbatim
        extract of the first cited chunk; if that also fails, return ``None``
        so the caller refuses instead of surfacing unchecked text.
        """
        fallback, fb_cited = self._grounded_fallback(question, hits, patient_id,
                                                     note=note)
        fb_hits = [h for h in hits if h.chunk_id in set(fb_cited)] or list(hits)
        if not self._fallback_problems(fallback, fb_hits, scope):
            return fallback, fb_cited
        alt = self._extractive_answer(fb_hits[:1], max_hits=1, note=note)
        alt_cites, _unknown = guard.parse_citations(alt, hits)
        alt_hits = [h for h in hits if h.chunk_id in set(alt_cites)] or fb_hits[:1]
        if alt_cites and not self._fallback_problems(alt, alt_hits, scope):
            return alt, alt_cites
        return None

    def _grounded_fallback(self, question, hits, patient_id, note):
        """Structured field facts when available, else cited chunk extracts."""
        recovered = structured_answer(question, hits, patient_id)
        if recovered:
            text, cites = recovered
            return note + "\n" + text, cites
        fallback = self._extractive_answer(hits, note=note)
        cites, _unknown = guard.parse_citations(fallback, hits)
        return fallback, cites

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