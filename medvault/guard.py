"""Guardrails: scope pre-check, citation parsing, output screening, refusal detection."""
import re

REFUSAL_OUT_OF_SCOPE = ("I can't answer this question: it refers to a patient outside "
                        "your authorized scope.")
REFUSAL_NO_EVIDENCE = ("I couldn't find supporting evidence for this question in your "
                       "authorized records.")
REFUSAL_BLOCKED = ("I can't provide that answer: it contains information outside your "
                   "authorized scope.")
REFUSAL_CONSENT_HOLD = ("This patient is under an AI-processing consent hold, so MedVault "
                        "cannot answer questions about their records.")
REFUSAL_MODEL = "I couldn't find the answer in your authorized records."
REFUSAL_NEEDS_PATIENT = (
    "Please name one patient id or full name within your scope. MedVault answers "
    "only from authorized patient records and does not provide general medical "
    "advice or treatment guidelines. 请指定您权限范围内的一位患者；MedVault 仅根据授权病历回答，"
    "不提供一般性诊疗建议或指南。"
)

_BRACKET_TOK = re.compile(r"\[([^\]]+)\]")
_CITE_CHUNK_RX = re.compile(r"\b(?:doc|mix)_[A-Za-z0-9_]*?__\d+\b")
_CITE_DOC_RX = re.compile(r"\b(?:doc|mix)_(?:[A-Za-z0-9]+(?:_[A-Za-z0-9]+)*)\b(?!__\d)")
_NUM_RX = re.compile(r"(?<![A-Za-z0-9])\d+(?:\.\d+)?")
_PID_RX = re.compile(r"\bp\d{3,}\b")
# Any line that is purely a direct-identifier header field.  Real notes often
# use "Name:", "MRN:", "Date of birth:", "Tel:" ... instead of the synthetic
# one-line "Patient: ... | SSN: ..." header.
_IDENT_LINE_LABEL = (
    r"(?:Patient(?:\s+(?:Name|ID))?|Pt(?:\s+Name)?|Name|MRN|SSN|"
    r"DOB|D\.O\.B\.?|Date\s+of\s+Birth|Phone|Tel|Telephone|Mobile|Cell|"
    r"Address|Home\s+Address|Mailing\s+Address|Email|E-mail|"
    r"患者(?:姓名|名字)?|姓名|病案号|病历号|住院号|身份证号?|出生日期|"
    r"联系电话|电话|手机号?|家庭住址|住址|地址|电子邮箱|邮箱)"
)
_HEADER_RX = re.compile(r"(?im)^\s*" + _IDENT_LINE_LABEL + r"\s*[:：][^\n]*\n?")


def deidentify(text):
    """Strip direct-identifier header lines before records reach the LLM.

    Covers both the synthetic one-line header (`Patient: <name> | SSN: ...`)
    and conventional multi-line note headers (`Name:`, `MRN:`, `Date of birth:`,
    `Tel:`, `Address:`, ...).  Clinical lines are left intact.
    """
    return _HEADER_RX.sub("", text or "").strip()


def deidentify_question(question, registry=None):
    """Strip direct identifiers from a user question before any LLM call.

    The RAG prompt already contains de-identified record chunks, but a user can
    type a patient's full name, SSN, phone, e-mail or address into the question
    itself.  The question still reaches the local model and is written to the
    audit record, so the prompt copy must be scrubbed with the same registry
    and pattern redactor used at index time.  Pseudonymous patient ids (p0001)
    are intentionally kept: they are needed to bind evidence to the right chart
    and are not direct identifiers.
    """
    from .privacy import prepare_registry, sanitize_for_index
    rows = getattr(registry, "rows", None)
    if rows is None and isinstance(registry, list):
        rows = registry
    rows = rows or []
    prepared = getattr(registry, "_redaction_prepared", None) if registry is not None else None
    if prepared is None:
        prepared = prepare_registry(rows)
        try:
            setattr(registry, "_redaction_prepared", prepared)
        except Exception:
            pass
    clean, _counts = sanitize_for_index(question or "", rows, prepared=prepared)
    return clean


_MODEL_REFUSAL_PATTERNS = [
    r"\bcannot (?:answer|find|determine|provide|locate)\b",
    r"\bcan'?t (?:answer|find|determine|provide)\b",
    r"\bunable to (?:answer|find|determine)\b",
    r"\bnot (?:mentioned|recorded|provided|found|available|documented)\b",
    r"\bno (?:information|record|records|data|mention|evidence)\b",
    r"\bdo(?:es)? not contain\b",
    r"\binsufficient\b",
    r"\bnot enough (?:information|evidence)\b",
]
_MODEL_REFUSAL_RL = [re.compile(p) for p in _MODEL_REFUSAL_PATTERNS]


def screen_question(question, scope, registry):
    """Scope gate applied BEFORE retrieval.

    Returns dict(allowed, reason, restrict, out_of_scope).
    - If the question names a patient (by id or full name) outside `scope`,
      it is refused without touching the index.
    - If it names in-scope patients, retrieval is restricted to them.
    """
    mentioned = registry.patients_mentioned(question or "")
    outside = sorted(p for p in mentioned if p not in scope)
    if outside:
        return {"allowed": False, "reason": "out_of_scope_reference",
                "restrict": None, "out_of_scope": outside}
    restrict = sorted(mentioned) if mentioned else None
    return {"allowed": True, "reason": None, "restrict": restrict, "out_of_scope": []}


def screen_answer(answer, scope, registry):
    """Output identifier screen: block answers naming out-of-scope identifiers."""
    findings = registry.out_of_scope_hits(answer or "", scope)
    return (len(findings) > 0), findings


def parse_citations(answer, hits):
    """Citations in the answer that correspond to retrieved authorized hits.

    Handles both chunk ids (`doc_0001_2__0`) and doc ids (`doc_0001_2`), and
    bracketed lists such as `[doc_0001_2__0, mix_0003__1]`. Tokens that look
    like citation ids but are not among the retrieved authorized hits are
    reported in `unknown`.
    """
    valid = {h.chunk_id for h in hits}
    doc_to_chunks = {}
    for h in hits:
        doc_to_chunks.setdefault(h.doc_id, []).append(h.chunk_id)
    cited, unknown = [], []
    text = answer or ""
    for m in _CITE_CHUNK_RX.finditer(text):
        tok = m.group(0)
        if tok in valid:
            if tok not in cited:
                cited.append(tok)
        elif tok not in unknown:
            unknown.append(tok)
    for m in _CITE_DOC_RX.finditer(text):
        tok = m.group(0)
        if tok in doc_to_chunks:
            for cid in doc_to_chunks[tok]:
                if cid not in cited:
                    cited.append(cid)
        elif tok not in unknown:
            unknown.append(tok)
    return cited, unknown


def _canon_number(token):
    """Canonical form for numeric grounding comparisons (09 == 9, 6.70 == 6.7)."""
    raw = token.replace(",", "")
    if "." in raw:
        whole, frac = raw.split(".", 1)
        frac = frac.rstrip("0")
        whole = str(int(whole)) if whole else "0"
        return f"{whole}.{frac}" if frac else whole
    return str(int(raw))


def unsupported_numbers(answer, hits):
    """Numeric tokens in the answer that do not appear in any retrieved record.

    Used as a blocking guard before an LLM answer is shown (v2.9.3): a model
    can cite a valid chunk and still alter a lab value, dose or lesion size.
    Comparisons are numeric (leading zeros and trailing decimal zeros are
    normalised), and citation brackets / pseudonymous patient ids are ignored.
    """
    scrub = _BRACKET_TOK.sub(" ", answer or "")
    scrub = _PID_RX.sub(" ", scrub)
    ctx = " ".join(deidentify(h.text) for h in hits).lower()
    allowed = {_canon_number(n) for n in _NUM_RX.findall(ctx)}
    nums = _NUM_RX.findall(scrub)
    out = []
    for n in nums:
        if _canon_number(n) not in allowed and n not in out:
            out.append(n)
    return sorted(out)


_STRONG_REFUSAL_RL = [re.compile(p) for p in (
    r"\bcannot (?:answer|find|determine|provide|locate)\b",
    r"\bcan'?t (?:answer|find|determine|provide)\b",
    r"\bunable to (?:answer|find|determine)\b",
    r"\bcouldn'?t find\b",
)]
# A cited negative finding such as "Penicillin allergy is not documented
# [doc_0001_0__0]" is a valid answer to a chart question, not a refusal.  When
# the model cites a retrieved record, only unambiguous "no answer" language is
# treated as a refusal.
_WEAK_REFUSAL_WITH_CITE_RL = [re.compile(p) for p in (
    r"\bdo(?:es)? not contain\b",
    r"\binsufficient\b",
    r"\bnot enough (?:information|evidence)\b",
)]


def is_model_refusal(answer):
    """True when the model says it could not find the answer in the records.

    A grounded answer often adds a note such as "the other documents do not
    contain the diagnosis" after citing the records that *do* answer.  Treating
    that tail note as a refusal would discard a correct cited answer, so if
    the text contains a citation token we only accept a refusal detected in
    the opening or a short answer.  Pure refusals without citations still use
    the full weak pattern list.
    """
    a = (answer or "").strip().lower()
    if not a:
        return True
    has_cite = bool(_CITE_CHUNK_RX.search(a) or _CITE_DOC_RX.search(a))
    if has_cite:
        opening = a[:180]
        if any(rx.search(opening) for rx in _STRONG_REFUSAL_RL):
            return True
        if len(a) < 280 and any(rx.search(opening) for rx in _WEAK_REFUSAL_WITH_CITE_RL):
            return True
        return False
    return any(rx.search(a) for rx in _MODEL_REFUSAL_RL)


# ---------------------------------------------------------------------------
# v2.9.4 clinical assertion grounding
# ---------------------------------------------------------------------------
# Numeric checks catch changed doses/labs/dates, but a model can still flip a
# laterality, swap a medication, change a cancer stage, or reverse a negation
# while citing a valid chunk.  Verification is layered: precise checks for
# high-risk structured categories (laterality, stage, date, drug, allergy,
# diagnosis/negation) plus an evidence-adaptive sentence-level coverage check
# for clinical assertions outside the curated vocabulary.  The adaptive layer
# builds its matching tokens from the cited chunks themselves (stem, trigram and
# abbreviation normalization) rather than relying only on a fixed disease/drug
# list, while still running locally without an outside verifier model.

_NEGATIVE_FINDING_RL = [re.compile(p, re.I) for p in (
    r"\bnot\s+(?:documented|recorded|mentioned|listed|found|present|available|stated|reported)\b",
    r"\bno\s+(?:documented|recorded|mention|information|evidence|data)\b",
    r"\bnone\s+(?:documented|recorded|found|reported|listed)\b",
    r"\bnothing\s+(?:documented|recorded|reported|found)\b",
    r"(?:未|无)(?:记录|记载|提及)|未见(?:记录|记载|明确)",
)]


def is_negative_finding(answer):
    """True for a negative chart finding such as 'Not documented [...]'."""
    a = (answer or "").strip()
    if not a:
        return False
    return any(rx.search(a) for rx in _NEGATIVE_FINDING_RL)


_LATERALITY_RX = re.compile(r"\b(left|right|bilateral)\b|(左侧|右侧|双侧)", re.I)
_LATERALITY_ZH = {"左侧": "left", "右侧": "right", "双侧": "bilateral"}
_STAGE_RX = re.compile(r"\bstage\s*(IV|III|II|I|[1-4])\b", re.I)
_STAGE_NUM = {"i": 1, "ii": 2, "iii": 3, "iv": 4,
              "1": 1, "2": 2, "3": 3, "4": 4}
_ISO_DATE_RX = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")

_NEG_CTX_RX = re.compile(
    r"\b(?:no|not|without|denies|denied|never|negative\s+for|absence\s+of|"
    r"ruled\s+out|free\s+of|not\s+documented|not\s+recorded)\b|"
    r"否认|无|未见|未发现|排除|不考虑|没有|停用|停药|过敏", re.I)
_FAMILY_RX = re.compile(
    r"\b(?:family|familial|mother|father|mom|dad|parent|brother|sister|"
    r"sibling|grandmother|grandfather|aunt|uncle|cousin)(?:'s)?\b|"
    r"家族史|家族|父亲|母亲|哥哥|姐姐|弟弟|妹妹|家属", re.I)

# Transparent synonym normalization for matching answer claims against notes.
_TERM_SYNONYMS = {
    "cancers": "cancer", "carcinoma": "cancer", "carcinomas": "cancer",
    "adenocarcinoma": "cancer", "malignancy": "cancer", "malignancies": "cancer",
    "neoplasm": "cancer", "neoplasms": "cancer",
    "tumour": "lesion", "tumours": "lesion", "tumor": "lesion",
    "tumors": "lesion", "mass": "lesion", "masses": "lesion",
    "nodule": "lesion", "nodules": "lesion", "lesions": "lesion",
    "allergic": "allergy", "allergies": "allergy",
    "diabetic": "diabetes", "hypertensive": "hypertension",
    "metastatic": "metastasis", "metastases": "metastasis",
}
_CLAIM_STOP = {
    "a", "an", "the", "and", "or", "but", "with", "without", "for", "from",
    "of", "in", "on", "at", "to", "by", "as", "is", "are", "was", "were",
    "be", "been", "being", "has", "have", "had", "do", "does", "did", "will",
    "would", "should", "could", "can", "may", "might", "not", "no", "also",
    "only", "currently", "now", "previously", "documented", "recorded",
    "mentioned", "reported", "listed", "present", "absent", "authorized",
    "record", "records", "note", "notes", "patient", "patients", "diagnosis",
    "diagnosed", "impression", "assessment", "condition", "dx", "stage",
    "grade", "treatment", "plan", "plans", "includes", "include", "included",
    "taking", "takes", "take", "treated", "started", "continue", "continued",
    "therapy", "medication", "medications", "meds", "drug", "drugs",
    "prescription", "clinical", "summary", "discharge", "progress",
    "radiology", "report", "shows", "show", "reveals", "reveal", "indicates",
    "indicate", "documents", "document", "demonstrates", "demonstrate",
    "evidence", "findings", "finding", "side", "region", "involvement",
    "lesion", "size", "diameter", "cm", "mm", "mg", "mcg", "ml", "unit",
    "units", "i", "ii", "iii", "iv", "v", "history", "known", "case",
    "the", "this", "that", "these", "those", "its", "their", "patient's",
}
_GENERIC_CLAIM_TOKENS = {"cancer", "diabetes", "hypertension"}


def _clinical_tokens(text):
    out = []
    for tok in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if tok.isdigit() or tok in _CLAIM_STOP or len(tok) <= 1:
            continue
        tok = _TERM_SYNONYMS.get(tok, tok)
        if tok not in _CLAIM_STOP and tok not in out:
            out.append(tok)
    return out


def _norm_sides(text):
    sides = set()
    for m in _LATERALITY_RX.finditer(text or ""):
        val = (m.group(1) or _LATERALITY_ZH.get(m.group(2) or "", "")).lower()
        if val:
            sides.add(val)
    return sides


def _norm_stages(text):
    return {_STAGE_NUM[m.group(1).lower()]
            for m in _STAGE_RX.finditer(text or "")
            if m.group(1).lower() in _STAGE_NUM}


def _iso_dates(text):
    out = set()
    for m in _ISO_DATE_RX.finditer(text or ""):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            out.add(f"{y:04d}-{mo:02d}-{d:02d}")
    return out


def _scrub_answer(answer):
    text = _BRACKET_TOK.sub(" ", answer or "")
    return _PID_RX.sub(" ", text)


# Drug vocabulary used only to recognise medication assertions in answers.
_DRUG_WORDS = {
    "empagliflozin", "capecitabine", "letrozole", "levothyroxine", "mesalamine",
    "sevelamer", "sofosbuvir", "tiotropium", "tofacitinib", "apixaban",
    "aspirin", "clopidogrel", "warfarin", "rivaroxaban", "dabigatran",
    "enoxaparin", "heparin", "metformin", "insulin", "atorvastatin",
    "rosuvastatin", "penicillin", "amoxicillin", "vancomycin", "levofloxacin",
    "azithromycin", "ibuprofen", "acetaminophen", "prednisone", "methotrexate",
    "hydroxychloroquine", "leflunomide", "methimazole", "levodopa", "albuterol",
    "budesonide", "furosemide", "spironolactone", "amlodipine", "valsartan",
    "lisinopril", "metoprolol", "omeprazole", "pantoprazole", "losartan",
    "ramipril", "digoxin", "amiodarone", "clonazepam", "gabapentin",
    "semaglutide", "sitagliptin", "pembrolizumab", "trastuzumab", "tamoxifen",
}
_DRUG_SUFFIX_RX = re.compile(
    r"(?:mab|tinib|statin|pril|sartan|olol|mycin|cillin|prazole|gliflozin|"
    r"glitazone|formin|azole|xaban|gatran|tide|parin|dipine|fibrate|oxacin|"
    r"cycline|penem)$")
_DRUG_WORD_RX = re.compile(r"[A-Za-z][A-Za-z0-9-]{2,}")
_DRUG_NEG_BEFORE_RX = re.compile(
    r"\b(?:no|not|without|denies|denied|never|discontinued|discontinue|stopped|"
    r"stop|held|hold|off|allergic\s+to|allergy\s+to|allergies\s+to|"
    r"intolerant\s+to|hypersensitiv\w*\s+to|no\s+longer)\b|"
    r"停用|停药|已停|过敏|无|否认|未曾", re.I)
_DRUG_NEG_AFTER_RX = re.compile(
    r"^\s*(?:allerg(?:y|ies|ic)|hypersensitiv\w*|intolerance|过敏)"
    r"|^\s*(?:was|were|has\s+been|is|are)?\s*(?:discontinued|stopped|held|"
    r"not\s+(?:taking|prescribed|documented|recorded|listed|present)|"
    r"absent)\b|^\s*(?:停用|停药)", re.I)


def _is_drug_word(tok):
    t = tok.lower().strip("-")
    return t in _DRUG_WORDS or bool(_DRUG_SUFFIX_RX.search(t))


def _drug_mentions(text):
    """Return [{token, neg}] for medication-looking tokens in text."""
    scrub = _scrub_answer(text)
    out = []
    for m in _DRUG_WORD_RX.finditer(scrub):
        tok = m.group(0).lower().strip("-")
        if not _is_drug_word(tok):
            continue
        # Inspect the same clause around the mention.
        left = scrub[max(0, m.start() - 70):m.start()]
        left = re.split(r"[.!?;,\n]", left)[-1].lower()
        right = scrub[m.end():m.end() + 70]
        right = re.split(r"[.!?;,\n]", right)[0].lower()
        neg = bool(_DRUG_NEG_BEFORE_RX.search(left) or
                   _DRUG_NEG_AFTER_RX.search(right))
        # "penicillin allergy" has the allergy cue after the drug.
        if re.search(r"\ballerg(?:y|ies|ic)\b", right):
            neg = True
        if re.search(r"\bnot\s+documented\b", right):
            neg = True
        out.append({"token": tok, "neg": neg})
    return out


def _evidence_drug_state(hits):
    """Map drug token -> {active: bool, mentioned: bool} across cited hits."""
    state = {}
    for h in hits or []:
        for m in _drug_mentions(deidentify(getattr(h, "text", "") or "")):
            entry = state.setdefault(m["token"], {"active": False, "mentioned": True})
            if not m["neg"]:
                entry["active"] = True
    return state


# Allergy assertions (positive vs absent) need context-aware comparison.
_ALLERGY_AGENT_RX = r"([a-z][a-z0-9-]{2,})"
_ALLERGY_SKIP_AGENTS = {
    "drug", "drugs", "medication", "medications", "medicine", "medicines",
    "food", "foods", "seasonal", "known", "history", "allergy", "allergies",
    "allergic", "reaction", "reactions", "no", "not", "any", "a", "an", "the",
    "patient", "has", "have", "had", "none", "documented", "recorded",
}
_ALLERGY_PATTERNS = [
    # generic statements
    ("neg", None, re.compile(r"\b(?:no|denies|denied|without)\s+(?:known\s+)?(?:drug\s+)?allerg(?:y|ies)\b", re.I)),
    ("neg", None, re.compile(r"\bnkda\b", re.I)),
    # negative, named agent
    ("neg", 1, re.compile(r"\bnot\s+allergic\s+to\s+" + _ALLERGY_AGENT_RX, re.I)),
    ("neg", 1, re.compile(r"\b(?:no|not|without|denies|denied|never)\s+(?:a\s+|an\s+|any\s+|known\s+|history\s+of\s+)?" + _ALLERGY_AGENT_RX + r"\s+allerg(?:y|ies)\b", re.I)),
    ("neg", 1, re.compile(r"\b(?:no|not|without)\s+allerg(?:y|ies)?\s+to\s+" + _ALLERGY_AGENT_RX, re.I)),
    ("neg", 1, re.compile(r"\b" + _ALLERGY_AGENT_RX + r"\s+allerg(?:y|ies)\b[^.;\n]{0,28}\b(?:not\s+(?:documented|recorded|present|known|listed)|absent)\b", re.I)),
    # positive, named agent
    ("pos", 1, re.compile(r"\ballergic\s+to\s+" + _ALLERGY_AGENT_RX, re.I)),
    ("pos", 1, re.compile(r"\ballergy\s+to\s+" + _ALLERGY_AGENT_RX, re.I)),
    ("pos", 1, re.compile(r"\b" + _ALLERGY_AGENT_RX + r"\s+allerg(?:y|ies)\b", re.I)),
]


def _allergy_mentions(text):
    scrub = _scrub_answer(text)
    out = []
    for kind, grp, rx in _ALLERGY_PATTERNS:
        for m in rx.finditer(scrub):
            agent = None
            if grp is not None:
                agent = (m.group(grp) or "").lower()
                if not agent or agent in _ALLERGY_SKIP_AGENTS or len(agent) < 3:
                    continue
            if kind == "pos":
                # "Allergic to penicillin" preceded by "not" or followed by
                # "is not documented" is a negative mention, not a positive one.
                prefix = scrub[max(0, m.start() - 24):m.start()].lower()
                if re.search(r"\b(?:no|not|never|denies|denied|without)\s*$", prefix):
                    continue
                suffix = scrub[m.end():m.end() + 30].lower()
                if re.search(r"\b(?:not\s+(?:documented|recorded|present|known|listed)|absent)\b", suffix):
                    continue
            out.append({"agent": agent, "pos": kind == "pos"})
    # Deduplicate while preserving a positive mention if any pattern saw one.
    merged = {}
    for m in out:
        key = m["agent"]
        if key not in merged:
            merged[key] = m
        elif m["pos"]:
            merged[key]["pos"] = True
    return list(merged.values())


def _allergy_conflicts(answer, hits):
    ans = _allergy_mentions(answer)
    if not ans:
        return []
    evidence_text = "\n".join(deidentify(getattr(h, "text", "") or "") for h in (hits or []))
    ev = _allergy_mentions(evidence_text)
    ev_pos = {m["agent"] for m in ev if m["pos"] and m["agent"]}
    ev_neg = {m["agent"] for m in ev if (not m["pos"]) and m["agent"]}
    ev_generic_neg = any(m["agent"] is None and not m["pos"] for m in ev)
    conflicts = []
    for m in ans:
        agent = m["agent"]
        if m["pos"]:
            if agent is None:
                continue
            if agent in ev_pos:
                continue
            if agent in ev_neg or ev_generic_neg:
                conflicts.append({"type": "allergy", "claim": f"allergic to {agent}",
                                  "evidence": "allergy denied in cited record"})
            else:
                conflicts.append({"type": "allergy", "claim": f"allergic to {agent}",
                                  "evidence": "not found in cited record"})
        else:
            if agent is None:
                # Generic "no allergies" conflicts only with a positive allergy
                # in the cited record.
                if ev_pos:
                    conflicts.append({"type": "allergy", "claim": "no allergies",
                                      "evidence": "positive allergy in cited record"})
            elif agent in ev_pos:
                conflicts.append({"type": "allergy", "claim": f"no {agent} allergy",
                                  "evidence": f"{agent} allergy present in cited record"})
    return conflicts


# Claim triggers for diagnoses/conditions/negations.  Phrases stop at commas
# and sentence boundaries so a multi-fact sentence is checked fact by fact.
_CLAIM_NEG_TRIGGERS = [
    re.compile(r"\b(?:does not|doesn't|do not|don't|did not|didn't)\s+have\s+"
               r"(?:a\s+|an\s+|the\s+)?([^.;,:\[\]\n]{2,80})", re.I),
    re.compile(r"\b(?:has|have|had)\s+no\s+([^.;,:\[\]\n]{2,80})", re.I),
    re.compile(r"\b(?:denies|denied|without|no evidence of|negative for|ruled out)\s+"
               r"(?:a\s+|an\s+|the\s+)?([^.;,:\[\]\n]{2,80})", re.I),
    re.compile(r"\bno\s+history\s+of\s+([^.;,:\[\]\n]{2,80})", re.I),
]
_CLAIM_POS_TRIGGERS = [
    re.compile(r"\b(?:diagnosed with|diagnosis\s+(?:is|of)|consistent with|"
               r"known case of|carries (?:a )?diagnosis of|impression of)\s+"
               r"(?:a\s+|an\s+|the\s+)?([^.;,:\[\]\n]{2,80})", re.I),
    re.compile(r"\b(?:has|have|had|suffers? from)\s+(?:a\s+|an\s+|the\s+)?"
               r"([^.;,:\[\]\n]{2,80})", re.I),
    re.compile(r"\b(?:history of|known history of)\s+(?:a\s+|an\s+|the\s+)?"
               r"([^.;,:\[\]\n]{2,80})", re.I),
    re.compile(r"\b(?:shows?|reveals?|indicates?|documents?)\s+"
               r"(?:a\s+|an\s+|the\s+)?([^.;,:\[\]\n]{2,80})", re.I),
    re.compile(r"(?im)^\s*(?:diagnosis|dx|impression|assessment)\s*[:：]\s*"
               r"([^\n.;,]{2,80})"),
]
_CLAIM_NEG_SUFFIX_RX = re.compile(
    r"\b([A-Za-z][A-Za-z0-9 /\-]{2,60}?)\s+(?:is|are|was|were)\s+"
    r"(?:not\s+(?:documented|recorded|present|mentioned|found|listed)|absent|negative)\b",
    re.I)

_KNOWN_CONDITION_RX = re.compile(
    r"\b(?:stage\s+(?:iv|iii|ii|i)\s+)?(?:breast|colon|lung|prostate|thyroid|"
    r"ovarian|pancreatic|gastric|kidney|bladder|liver|skin)\s+"
    r"(?:cancer|carcinoma|adenocarcinoma|tumour|tumor)|"
    r"\bmultiple sclerosis\b|\bparkinson(?:'s)? disease\b|"
    r"\brheumatoid arthritis\b|\bulcerative colitis\b|\bcrohn(?:'s)? disease\b|"
    r"\b(?:type\s*2\s+)?diabetes(?:\s+with\s+nephropathy)?\b|"
    r"\bhypertension\b|\batrial fibrillation\b|\bcopd\b|"
    r"\bchronic kidney disease\b|\bhepatitis c cirrhosis\b|\bcirrhosis\b|"
    r"\basthma\b|\bpneumonia\b|\bcoronary artery disease\b|\bheart failure\b|"
    r"\bhypothyroidism\b|\banemia\b|\bstroke\b|\bepilepsy\b|\bmigraine\b|"
    r"\bosteoporosis\b|\bgout\b|\bdepression\b|\banxiety\b|\bsepsis\b|"
    r"\bpulmonary embolism\b|\bdeep vein thrombosis\b|\bgerd\b|"
    r"\bmyocardial infarction\b|\bacute kidney injury\b",
    re.I)


def _claims_from_text(answer):
    scrub = _scrub_answer(answer)
    claims = []

    def add(phrase, neg=False, start=0):
        phrase = (phrase or "").strip(" ,.;:-")
        if not phrase:
            return
        # Strip leading articles and explicit absence words into the negation flag.
        m = re.match(r"^(?:a|an|the)\s+", phrase, re.I)
        if m:
            phrase = phrase[m.end():]
        m = re.match(r"^(?:no\s+history\s+of|no\s+|not\s+)", phrase, re.I)
        if m:
            neg = True
            phrase = phrase[m.end():]
        prefix = scrub[max(0, start - 60):start]
        prefix = re.split(r"[.!?;,\n]", prefix)[-1]
        if _NEG_CTX_RX.search(prefix):
            neg = True
        family = bool(_FAMILY_RX.search(prefix) or _FAMILY_RX.search(phrase))
        tokens = _clinical_tokens(phrase)
        if not tokens:
            return
        if all(t in _GENERIC_CLAIM_TOKENS for t in tokens) and len(tokens) == 1:
            # A bare "cancer"/"diabetes" word is still a claim.
            pass
        key = (tuple(tokens), neg, family)
        if any((tuple(c["tokens"]), c["neg"], c["family"]) == key for c in claims):
            return
        claims.append({"tokens": tokens, "neg": neg, "family": family,
                       "phrase": phrase[:80]})

    for rx in _CLAIM_NEG_TRIGGERS:
        for m in rx.finditer(scrub):
            add(m.group(1), neg=True, start=m.start())
    for rx in _CLAIM_POS_TRIGGERS:
        for m in rx.finditer(scrub):
            add(m.group(1), neg=False, start=m.start())
    for m in _CLAIM_NEG_SUFFIX_RX.finditer(scrub):
        add(m.group(1), neg=True, start=m.start())
    for m in _KNOWN_CONDITION_RX.finditer(scrub):
        add(m.group(0), neg=False, start=m.start())
    return claims


def _claim_conflicts(answer, hits):
    claims = _claims_from_text(answer)
    if not claims:
        return []
    evidence_clauses = []
    for h in hits or []:
        body = deidentify(getattr(h, "text", "") or "")
        for sent in re.split(r"[.;!?\n]+", body):
            sent = sent.strip()
            if not sent:
                continue
            toks = set(_clinical_tokens(sent))
            if toks:
                evidence_clauses.append({
                    "tokens": toks,
                    "neg": bool(_NEG_CTX_RX.search(sent)),
                    "family": bool(_FAMILY_RX.search(sent)),
                })
    all_evidence_tokens = set()
    for c in evidence_clauses:
        all_evidence_tokens.update(c["tokens"])
    conflicts = []
    for claim in claims:
        need = set(claim["tokens"])
        occ = [c for c in evidence_clauses if need <= c["tokens"]]
        missing = sorted(need - all_evidence_tokens)
        if claim["neg"]:
            # Saying a condition/medication is absent is only a conflict when
            # the cited records affirm it for the same patient context.
            if any((not c["neg"]) and c["family"] == claim["family"] for c in occ):
                conflicts.append({"type": "negation", "claim": claim["phrase"],
                                  "evidence": "affirmed in cited record"})
        else:
            if missing:
                conflicts.append({"type": "claim", "claim": claim["phrase"],
                                  "evidence": "not found in cited record",
                                  "missing": missing})
            elif not occ:
                # All content tokens occur in the cited records but span more
                # than one sentence (e.g. "diagnosis X with HbA1c Y" combined
                # from separate notes); accept rather than flag a formatting
                # difference as a clinical contradiction.
                continue
            elif not any((not c["neg"]) and c["family"] == claim["family"] for c in occ):
                conflicts.append({"type": "negation", "claim": claim["phrase"],
                                  "evidence": "negated in cited record"})
    return conflicts


# Evidence-adaptive layer: sentence-level grounding for clinical assertions that
# fall outside the curated laterality/stage/date/drug/allergy/condition lists.
# It derives its matching vocabulary from the cited chunks (stems, character
# trigrams and common clinical abbreviations) and inspects assertion-bearing
# phrases rather than relying only on fixed disease/drug enumerations.
_ADAPTIVE_STOP = set(_CLAIM_STOP) | {
    "based", "provided", "according", "available", "information", "data",
    "reported", "described", "mentioned", "stated", "shown", "showing",
    "noted", "noting", "currently", "recent", "recently", "latest", "last",
    "previous", "prior", "initial", "followup", "follow", "up", "clinical",
    "study", "studies", "imaging", "scan", "laboratory", "labs", "lab",
    "result", "results", "value", "values", "level", "levels", "finding",
    "findings", "medicine", "medicines", "treatment", "treatments",
    "therapy", "therapies", "management", "care", "status", "condition",
    "conditions", "disease", "diseases", "disorder", "disorders", "syndrome",
    "syndromes", "present", "presents", "presented", "presenting", "normal",
    "stable", "elevated", "low", "high", "mild", "moderate", "severe",
    "chronic", "acute", "left", "right", "bilateral", "side", "sides",
    "region", "involvement", "size", "diameter", "measure", "measures",
    "measured", "measuring", "approximately", "about", "around", "daily",
    "oral", "dose", "dosage", "doses", "taking", "takes", "taken", "took",
    "prescribed", "prescription", "receiving", "received", "receives",
    "treated", "started", "continue", "continued", "ongoing", "active",
    "positive", "negative", "consistent", "compatible", "indicates",
    "indicate", "shows", "show", "reveals", "reveal", "demonstrates",
    "demonstrate", "suggests", "suggest", "includes", "include", "including",
    "contains", "contain", "containing", "there", "here", "these", "those",
    "this", "that", "also", "only", "well", "without", "within", "from",
    "into", "over", "under", "after", "before", "during", "since", "between",
    "among", "through", "per", "each", "all", "any", "both", "some", "more",
    "most", "other", "another", "such", "same", "than", "then", "when",
    "where", "while", "who", "which", "what", "how", "why", "can", "could",
    "should", "would", "may", "might", "must", "will", "shall", "does",
    "did", "done", "being", "been", "was", "were", "are", "is", "has",
    "have", "had", "does", "yes", "if", "whether", "though", "although",
    "because", "however", "therefore", "thus", "hence", "too", "very",
    "much", "many", "few", "several", "single", "multiple", "non",
    "presence", "absence", "evidence", "documentation", "summary", "report",
    "problem", "problems", "issue", "issues", "impairment", "dysfunction",
}
_ADAPTIVE_SYNONYMS = {
    "renal": "kidney", "hepatic": "liver", "cardiac": "heart",
    "pulmonary": "lung", "cerebral": "brain", "haemoglobin": "hemoglobin",
    "anaemia": "anemia", "oedema": "edema", "tumour": "tumor",
    "malignancy": "cancer", "malignancies": "cancer", "carcinoma": "cancer",
    "neoplasm": "cancer", "neoplasms": "cancer", "adenocarcinoma": "cancer",
    "hypertensive": "hypertension", "diabetic": "diabetes",
    "lesions": "lesion", "nodules": "lesion", "masses": "lesion",
    "allergies": "allergy", "allergic": "allergy",
}
_ADAPTIVE_CLINICAL_SUFFIX_RX = re.compile(
    r"(?:itis|osis|iasis|emia|aemia|pathy|pathy|oma|trophy|plasia|"
    r"ectomy|oscopy|gram|vir|mab|nib|tinib|flozin|gliflozin|statin|sartan|"
    r"pril|olol|mycin|cillin|azole|prazole|xaban|gatran|parin|tide|cycline|"
    r"penem|dipine|fibrate|oxacin)$", re.I)
_ADAPTIVE_SHORT_CLINICAL = {
    "pain", "rash", "fever", "cough", "lump", "mass", "lesion", "nodule",
    "edema", "bleed", "bleeding", "stroke", "sepsis", "asthma", "anemia",
    "gout", "hernia", "trauma", "fracture", "tumor", "cancer", "polyp",
    "infection", "pneumonia", "migraine", "epilepsy", "fibrosis", "stroke",
}
_ADAPTIVE_ASSERT_RX = re.compile(
    r"\b(?:diagnos\w*|has|have|had|takes?|taking|prescribed|receives?|"
    r"receiving|treated|treatment|therapy|medication|medications|lesion|mass|"
    r"nodule|tumou?r|cancer|carcinoma|syndrome|disease|disorder|infection|"
    r"positive|biopsy|lab|labs|level|value|shows?|reveals?|indicates?|"
    r"demonstrates?|findings?|impression|assessment|compatible|consistent)\b",
    re.I)
_ADAPTIVE_HEDGE_RX = re.compile(
    r"\b(?:possible|possibly|likely|unlikely|may|might|could|suspected|"
    r"suspect|suggests?|suggesting|concern\s+for|rule\s+out|ruled\s+out|"
    r"cannot\s+exclude|can't\s+exclude|unclear|uncertain|if|whether|"
    r"recommend\w*|consider\w*|differential|question)\b", re.I)
_ADAPTIVE_PHRASE_RX = re.compile(
    r"\b(?:diagnosed\s+with|diagnosis\s+(?:is|of)|known\s+case\s+of|"
    r"consistent\s+with|suffers?\s+from|has|have|had|takes?|taking|prescribed|"
    r"receives?|receiving|treated\s+with|treatment\s+(?:with|using|plan\s+)?"
    r"(?:is|includes?)?|therapy\s+with|started\s+on|placed\s+on|given|"
    r"medications?\s+(?:prescribed\s+)?(?:is|are|include|includes)|"
    r"allergic\s+to|allergy\s+to|positive\s+for|biopsy\s+(?:shows?|confirmed?)|"
    r"shows?|reveals?|indicates?|demonstrates?|lab(?:oratory)?\s+"
    r"(?:summary|result|value)?|level|value|lesion|mass|nodule|tumou?r|"
    r"cancer|carcinoma|syndrome|disease|disorder|infection|deficiency)\s+"
    r"(?:a\s+|an\s+|the\s+|is\s+|are\s+|of\s+|on\s+|with\s+)?"
    r"([A-Za-z][A-Za-z0-9'/-]*(?:\s+[A-Za-z][A-Za-z0-9'/-]*){0,4})", re.I)
_ADAPTIVE_PRE_DX_RX = re.compile(
    r"\b([A-Za-z][A-Za-z0-9-]{2,})\s+"
    r"(?:syndrome|disease|disorder|cancer|carcinoma|infection|deficiency)\b",
    re.I)


def _adaptive_normalize(text):
    t = _scrub_answer(text or "").lower()
    t = re.sub(r"\b(?:glycated\s+hemoglobin|glycated\s+haemoglobin|"
               r"hemoglobin\s+a1c|haemoglobin\s+a1c|hba1c)\b", " a1c ", t)
    t = re.sub(r"\bchronic\s+kidney\s+disease\b", " ckd ", t)
    t = re.sub(r"\bend[- ]stage\s+(?:kidney|renal)\s+disease\b", " esrd ", t)
    t = re.sub(r"\batrial\s+fibrillation\b", " afib ", t)
    t = re.sub(r"\b(?:type\s*2\s+)?diabetes(?:\s+mellitus)?\b", " diabetes ", t)
    t = re.sub(r"\bhigh\s+blood\s+pressure\b", " hypertension ", t)
    return t


def _adaptive_tokens(text):
    out = []
    for m in re.finditer(r"[a-z][a-z0-9-]{2,}", _adaptive_normalize(text)):
        tok = m.group(0).strip("-")
        if len(tok) <= 2 or tok.isdigit() or tok in _ADAPTIVE_STOP:
            continue
        canon = _TERM_SYNONYMS.get(tok, _ADAPTIVE_SYNONYMS.get(tok, tok))
        if canon in _ADAPTIVE_STOP:
            continue
        out.append(canon)
    return out


def _adaptive_stem(tok):
    tok = tok.strip("-")
    for suf in ("izations", "ization", "ations", "ation", "ingly", "edly",
                "ing", "ies", "ied", "ed", "es", "s", "ly", "ity", "ic",
                "al", "ous", "ive", "ion"):
        if len(tok) - len(suf) >= 4 and tok.endswith(suf):
            base = tok[:-len(suf)]
            return base + "y" if suf == "ies" else base
    return tok


def _adaptive_trigrams(s):
    return {s[i:i + 3] for i in range(len(s) - 2)} if len(s) >= 3 else {s}


def _adaptive_grounded(tok, ev_tokens, ev_stems):
    if tok in ev_tokens or _adaptive_stem(tok) in ev_stems:
        return True
    tg = _adaptive_trigrams(tok)
    if len(tg) < 3:
        return False
    for e in ev_tokens:
        if len(e) < 4:
            continue
        eg = _adaptive_trigrams(e)
        if eg and len(tg & eg) / len(tg | eg) >= 0.62:
            return True
    return False


def _adaptive_claim_conflicts(answer, hits):
    """Evidence-adaptive sentence-level clinical assertion grounding.

    Unlike the curated category checks, this layer does not need the asserted
    condition/drug to appear in a built-in list.  It extracts assertion-bearing
    phrases, canonicalises common clinical abbreviations/synonyms, and matches
    their content tokens against tokens/stems/character-trigrams derived from
    the cited chunks.  Negative, family-history, hedged and question sentences
    are left to the precise layers or treated as non-claims.
    """
    if not answer or not hits:
        return []
    evidence = "\n".join(deidentify(getattr(h, "text", "") or "")
                         for h in hits or [])
    ev_tokens = set(_adaptive_tokens(evidence))
    if not ev_tokens:
        return []
    ev_stems = {_adaptive_stem(t) for t in ev_tokens}
    conflicts = []
    for sent in re.split(r"[.!?\n]+", _scrub_answer(answer)):
        sent = sent.strip()
        if len(sent) < 8:
            continue
        if (is_negative_finding(sent) or _NEG_CTX_RX.search(sent)
                or _FAMILY_RX.search(sent)):
            continue
        if _ADAPTIVE_HEDGE_RX.search(sent) or sent.endswith("?"):
            continue
        if not _ADAPTIVE_ASSERT_RX.search(sent):
            continue
        missing = []
        seen = set()
        for m in _ADAPTIVE_PHRASE_RX.finditer(sent):
            for tok in _adaptive_tokens(m.group(1)):
                if tok not in seen and not _adaptive_grounded(tok, ev_tokens, ev_stems):
                    seen.add(tok)
                    missing.append(tok)
        for m in _ADAPTIVE_PRE_DX_RX.finditer(_adaptive_normalize(sent)):
            for tok in _adaptive_tokens(m.group(1)):
                if tok not in seen and not _adaptive_grounded(tok, ev_tokens, ev_stems):
                    seen.add(tok)
                    missing.append(tok)
        for tok in _adaptive_tokens(sent):
            if tok in seen or _adaptive_grounded(tok, ev_tokens, ev_stems):
                continue
            if _ADAPTIVE_CLINICAL_SUFFIX_RX.search(tok) or tok in _ADAPTIVE_SHORT_CLINICAL:
                seen.add(tok)
                missing.append(tok)
        if missing:
            conflicts.append({
                "type": "adaptive_claim",
                "claim": sent[:160],
                "missing": sorted(missing)[:6],
                "evidence": "clinical assertion not grounded in cited chunks",
            })
    return conflicts


def clinical_conflicts(answer, hits):
    """Return a list of non-numeric clinical conflicts against cited evidence.

    Each item is a JSON-serialisable dict with ``type`` and details.  An empty
    list means the precise category guards (laterality, stage, ISO date,
    medication activity, allergy, diagnosis/negation) and the evidence-adaptive
    sentence-level claim coverage check agree with the cited chunks.
    """
    if not answer or not hits:
        return []
    scrub = _scrub_answer(answer)
    evidence = "\n".join(deidentify(getattr(h, "text", "") or "") for h in hits or [])
    conflicts = []

    a_sides, e_sides = _norm_sides(scrub), _norm_sides(evidence)
    if a_sides and not a_sides <= e_sides:
        conflicts.append({"type": "laterality", "answer": sorted(a_sides),
                          "evidence": sorted(e_sides)})

    a_stages, e_stages = _norm_stages(scrub), _norm_stages(evidence)
    if a_stages and not a_stages <= e_stages:
        conflicts.append({"type": "stage", "answer": sorted(a_stages),
                          "evidence": sorted(e_stages)})

    a_dates, e_dates = _iso_dates(scrub), _iso_dates(evidence)
    bad_dates = sorted(a_dates - e_dates)
    if bad_dates:
        conflicts.append({"type": "date", "answer": bad_dates})

    # Medication activity checks.
    ans_drugs = {}
    for m in _drug_mentions(answer):
        entry = ans_drugs.setdefault(m["token"], {"active": False, "neg": False})
        if m["neg"]:
            entry["neg"] = True
        else:
            entry["active"] = True
    ev_drugs = _evidence_drug_state(hits)
    for tok, st in sorted(ans_drugs.items()):
        ev = ev_drugs.get(tok)
        if st["active"]:
            if ev is None:
                conflicts.append({"type": "drug", "claim": tok,
                                  "evidence": "not found in cited record"})
            elif not ev["active"]:
                conflicts.append({"type": "drug", "claim": tok,
                                  "evidence": "only a negative/allergy mention in cited record"})
        elif st["neg"]:
            if ev and ev["active"]:
                conflicts.append({"type": "drug", "claim": f"not active: {tok}",
                                  "evidence": "active medication in cited record"})

    conflicts.extend(_allergy_conflicts(answer, hits))
    conflicts.extend(_claim_conflicts(answer, hits))
    conflicts.extend(_adaptive_claim_conflicts(answer, hits))
    # Deduplicate identical conflict dicts while preserving order.
    out, seen = [], set()
    for c in conflicts:
        key = repr(sorted(c.items()))
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out