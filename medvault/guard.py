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
_NUM_RX = re.compile(r"\d+(?:\.\d+)?")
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