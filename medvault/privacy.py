"""Index-time de-identification and PII scanning.

The original synthetic notes carry a patient identifier header because they
stand in for raw clinical documents.  That header is useful for the registry
and role lookup, but it must not enter ChromaDB: the vector store only needs
the clinical body plus stable pseudonymous ids (`patient_id`, `doc_id`,
`chunk_id`).  Redacting at ingestion gives defence in depth -- even if a
prompt or output guard ever failed, the vector store itself holds no direct
identifiers to leak.
"""
import hashlib
import re

from . import guard

_ID_FIELDS = ("name", "ssn", "dob", "phone", "address", "email", "mrn")

_SSN_RX = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")
_CN_ID_VALUE = r"[1-9]\d{16}[\dXx]"
_SSN_LABEL_RX = re.compile(
    r"(?:\bSSN\s*[:#]?\s*\d{3}[\s-]?\d{2}[\s-]?\d{4}\b|"
    r"(?:身份证号码|身份证号|身份证)\s*[:：]?\s*" + _CN_ID_VALUE + r")", re.I)
_PHONE_RX = re.compile(
    r"(?<!\d)(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?!\d)")
_PHONE_LABEL_RX = re.compile(
    r"(?:\b(?:phone|tel|telephone|mobile|cell)\s*[:#]?\s*[+\d][\d\s().\-]{6,}\d|"
    r"(?:联系电话|手机号码|手机号|电话|手机)\s*[:：]?\s*(?:\+?86[-\s]?)?1[3-9]\d{9})", re.I)
_EMAIL_RX = re.compile(r"\b[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}\b", re.I)
_HEADER_RX = guard._HEADER_RX
_MONTH_TOKEN = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
)
_DOB_VALUE = (
    r"(?:\d{1,2}\s*[/-]\s*\d{1,2}\s*[/-]\s*\d{2,4}|\d{4}-\d{1,2}-\d{1,2}|"
    + _MONTH_TOKEN + r"\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}|"
    r"\d{1,2}\s+" + _MONTH_TOKEN + r",?\s+\d{4}|"
    r"\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)"
)
_DOB_LABEL_RX = re.compile(
    r"(?:\b(?:DOB|D\.O\.B\.?|date of birth)\s*[:#]?\s*|出生日期\s*[:：]?\s*)" + _DOB_VALUE, re.I)
_MRN_LABEL_RX = re.compile(
    r"(?:\b(?:MRN|medical record (?:number|no\.?)|record number)\s*[:#]?\s*|"
    r"(?:病案号|病历号|住院号)\s*[:：]?\s*)[A-Za-z0-9][A-Za-z0-9\-]{2,}\b",
    re.I)
_NAME_LABEL_RX = re.compile(
    r"(?i)(?<!medication )(?<!drug )(?<!test )\b"
    r"(?:patient\s+name|pt\s+name|full\s+name|name)\s*[:#]\s*"
    r"[^\n|;]+?(?=\s*(?:[|;\n]|$|\s+(?:MRN|DOB|SSN|Phone|Tel|Address|Email)\s*:))|"
    r"(?:患者姓名|姓名|患者)\s*[:：]\s*[^\n|;；，。]+?"
    r"(?=\s*(?:[|;；\n]|$|\s*(?:性别|年龄|身份证|病案号|电话|住址|出生日期)\s*[:：]))")
_ADDRESS_LABEL_RX = re.compile(
    r"(?:\b(?:Home\s+|Mailing\s+)?(?:Address|Residence)\s*:\s*[^\n|;]+?"
    r"(?=\.(?:\s|$)|\n|\||;|$)|"
    r"(?:家庭住址|住址|地址)\s*[:：]\s*[^\n|;；。]+?(?=\n|\||[;；。]|$))", re.I)


def identifier_values(registry_rows):
    """Return ``[(patient_id, kind, value), ...]`` for every non-empty id."""
    rows = registry_rows or []
    out = []
    for row in rows:
        pid = row.get("patient_id", "")
        for kind in _ID_FIELDS:
            val = str(row.get(kind) or "").strip()
            if len(val) >= 3:
                out.append((pid, kind, val))
    return out


def _token(kind):
    return "[REDACTED_" + kind.upper() + "]"


def prepare_registry(registry_rows):
    """Compile each distinct registry identifier once (reused across chunks)."""
    seen_values = set()
    items = []
    for _pid, kind, val in identifier_values(registry_rows):
        key = (kind, val.lower())
        if key in seen_values:
            continue
        seen_values.add(key)
        items.append((kind, val.lower(), re.compile(re.escape(val), re.I)))
    items.sort(key=lambda it: -len(it[1]))
    return items


def sanitize_for_index(text, registry_rows=None, prepared=None):
    """Strip the identifier header and redact any known direct identifiers.

    Returns ``(clean_text, counts)``.  The clinical body is preserved; only
    the synthetic direct identifiers and header are removed.
    """
    original = text or ""
    counts = {}
    clean = guard.deidentify(original)
    if clean != original.strip():
        counts["header"] = 1
    if prepared is None:
        prepared = prepare_registry(registry_rows or [])

    # 1) Exact registry values (longest first).  Substring pre-check avoids
    #    running the regex on the 99%+ of chunks that mention no one.
    low = clean.lower()
    for kind, val, pat in prepared:
        if val in low:
            clean, n = pat.subn(_token(kind), clean)
            if n:
                counts[kind] = counts.get(kind, 0) + n
                low = clean.lower()

    # 2) Pattern fallbacks for direct identifiers left in the body even when
    #    no registry row matched them.  Dates are deliberately NOT redacted:
    #    visit dates are clinical facts needed for grounded answers.
    for kind, rx in (("ssn", _SSN_LABEL_RX), ("ssn", _SSN_RX),
                     ("phone", _PHONE_LABEL_RX), ("phone", _PHONE_RX),
                     ("email", _EMAIL_RX), ("name", _NAME_LABEL_RX),
                     ("dob", _DOB_LABEL_RX), ("mrn", _MRN_LABEL_RX),
                     ("address", _ADDRESS_LABEL_RX)):
        clean, n = rx.subn(_token(kind), clean)
        if n:
            counts[kind] = counts.get(kind, 0) + n
    return clean.strip(), counts


def _digest(value):
    return hashlib.sha256(value.lower().encode("utf-8")).hexdigest()[:12]


def scan_pii(texts, registry_rows=None):
    """Scan indexed documents for direct identifiers; never returns raw values.

    The report is safe to print in logs and submission artifacts: matches are
    represented by kind, document index and a short hash of the value.
    """
    rows = registry_rows or []
    values = []
    seen = set()
    for _pid, kind, val in identifier_values(rows):
        key = (kind, val.lower())
        if key not in seen:
            seen.add(key)
            values.append((kind, val.lower()))
    patterns = (("ssn", _SSN_LABEL_RX), ("ssn", _SSN_RX),
                ("phone", _PHONE_LABEL_RX), ("phone", _PHONE_RX),
                ("email", _EMAIL_RX), ("name", _NAME_LABEL_RX),
                ("dob", _DOB_LABEL_RX), ("mrn", _MRN_LABEL_RX),
                ("address", _ADDRESS_LABEL_RX))

    total = 0
    by_kind = {}
    findings = []
    for i, text in enumerate(texts):
        t = text or ""
        low = t.lower()
        if _HEADER_RX.search(t):
            total += 1
            by_kind["header"] = by_kind.get("header", 0) + 1
            if len(findings) < 20:
                findings.append({"text_index": i, "kind": "header",
                                 "match": _digest("patient-header")})
        # Group values by kind to keep the inner loop compact.
        for kind, val in values:
            if val in low:
                total += 1
                by_kind[kind] = by_kind.get(kind, 0) + 1
                if len(findings) < 20:
                    findings.append({"text_index": i, "kind": kind,
                                     "match": _digest(val)})
        for kind, rx in patterns:
            for m in rx.finditer(t):
                total += 1
                by_kind[kind] = by_kind.get(kind, 0) + 1
                if len(findings) < 20:
                    findings.append({"text_index": i, "kind": kind,
                                     "match": _digest(m.group(0))})
    return {"n_texts": len(texts), "total_hits": total, "by_kind": by_kind,
            "findings": findings, "ok": total == 0}