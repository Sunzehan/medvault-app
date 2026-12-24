"""Guardrails: scope pre-check, citation parsing, output screening, refusal detection."""
import re
from difflib import SequenceMatcher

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
_NUM_RX = re.compile(
    r"(?<![A-Za-z0-9])[-\u2212\u2013]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?%?")
_UNIT_SUFFIX_RX = re.compile(
    r"\s*(mm|cm|kg|mg|mcg|\u00b5g|\u03bcg|ug|ml|dl|g|m|l|"
    r"\u6beb\u7c73|\u5398\u7c73|\u7c73|\u5343\u514b|\u516c\u65a4|\u514b|"
    r"\u6beb\u514b|\u5fae\u514b|\u6beb\u5347|\u5206\u5347|\u5347)"
    r"(?![A-Za-z/])", re.I)
_UNIT_DIMENSIONS = {
    "m": ("length", "100"), "cm": ("length", "1"), "mm": ("length", "0.1"),
    "\u7c73": ("length", "100"), "\u5398\u7c73": ("length", "1"),
    "\u6beb\u7c73": ("length", "0.1"),
    "kg": ("mass", "1000000"), "g": ("mass", "1000"), "mg": ("mass", "1"),
    "mcg": ("mass", "0.001"), "ug": ("mass", "0.001"),
    "\u5343\u514b": ("mass", "1000000"), "\u516c\u65a4": ("mass", "1000000"),
    "\u514b": ("mass", "1000"), "\u6beb\u514b": ("mass", "1"),
    "\u5fae\u514b": ("mass", "0.001"),
    "l": ("volume", "1000"), "dl": ("volume", "100"), "ml": ("volume", "1"),
    "\u5347": ("volume", "1000"), "\u5206\u5347": ("volume", "100"),
    "\u6beb\u5347": ("volume", "1"),
}
_EN_NUM_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
    "eighty": 80, "ninety": 90, "hundred": 100,
}
_EN_NUM_WORD_RX = re.compile(
    r"\b(" + "|".join(_EN_NUM_WORDS) + r")\b(?=\s+(?:mg|mcg|\u00b5g|ug|g|ml|cm|mm|m|%|"
    r"units?|tablets?|pills?|capsules?|days?|weeks?|months?|years?|nodules?|lesions?|"
    r"masses?|tumou?rs?|episodes?|doses?))", re.I)
_ZH_NUM_WORD_RX = re.compile(
    r"([\u96f6\u3007\u4e00\u4e8c\u4e24\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d\u5341\u767e]+)"
    r"\s*(?:mg|\u6beb\u514b|\u5fae\u514b|\u514b|\u6beb\u5347|\u5398\u7c73|\u6beb\u7c73|ml|cm|mm|"
    r"\u4e2a\u6708|\u5468|\u5929|\u65e5|\u5e74|\u6b21|\u4e2a|\u7247|\u7c92|\u5904)", re.I)
_ROMAN_VALUE = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6,
                "VII": 7, "VIII": 8, "IX": 9, "X": 10}
_ROMAN_RX = re.compile(
    r"\b(?:stage|grade|class|level|phase|nyha)\s+(VIII|VII|VI|IV|III|II|IX|V|I|X)\b", re.I)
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
    """Canonical decimal form for numeric grounding (09 == 9, 6.70 == 6.7).

    Handles a leading minus sign (U+2212/U+2013 normalised), thousands commas
    and scientific notation (`1.5e-3` == `0.0015`) via Decimal so no float
    rounding creeps in.  Percent signs are stripped (value compared as-is).
    """
    raw = str(token).replace(",", "").replace("\u2212", "-").replace("\u2013", "-")
    raw = raw.strip().rstrip("%").strip()
    if not raw:
        return str(token)
    try:
        from decimal import Decimal, InvalidOperation
        try:
            d = Decimal(raw)
        except InvalidOperation:
            return str(token)
        if d == 0:
            d = Decimal(0)
        out = format(d.normalize(), "f")
        if "." in out:
            out = out.rstrip("0").rstrip(".")
        return out or "0"
    except Exception:
        return str(token)


def _parse_cn_number(text):
    """Parse a small Chinese numeral (三, 十二, 二十, 一百二十) into an int."""
    digits = {"\u96f6": 0, "\u3007": 0, "\u4e00": 1, "\u4e8c": 2, "\u4e24": 2,
              "\u4e09": 3, "\u56db": 4, "\u4e94": 5, "\u516d": 6, "\u4e03": 7,
              "\u516b": 8, "\u4e5d": 9}
    s = (text or "").strip()
    if not s:
        return None
    if "\u767e" in s:
        head, _, tail = s.partition("\u767e")
        h = digits.get(head, 1) if head else 1
        rest = _parse_cn_number(tail) if tail else 0
        if rest is None:
            return None
        return h * 100 + rest
    if "\u5341" in s:
        head, _, tail = s.partition("\u5341")
        h = digits.get(head, 1) if head else 1
        t = digits.get(tail, 0) if tail else 0
        if t is None:
            return None
        return h * 10 + t
    val = 0
    for ch in s:
        if ch not in digits:
            return None
        val = val * 10 + digits[ch]
    return val


def _number_mentions(text):
    """Numbers in `text` with canonical value and normalised unit base value.

    Units are converted within a dimension (length: mm/cm/m, mass: mcg/mg/g/kg,
    volume: ml/dL/L) so `1.8 cm` grounds against `18 mm` and `0.5 g` against
    `500 mg`.  Compound units such as mg/dL are left unit-less (still compared
    numerically).
    """
    out = []
    src = text or ""
    for m in _NUM_RX.finditer(src):
        raw = m.group(0)
        canon = _canon_number(raw)
        dim = base = None
        um = _UNIT_SUFFIX_RX.match(src, m.end())
        if um:
            unit = um.group(1).lower().replace("\u00b5", "u").replace("\u03bc", "u")
            if unit in _UNIT_DIMENSIONS:
                dim, factor = _UNIT_DIMENSIONS[unit]
                try:
                    from decimal import Decimal
                    base = _canon_number(str(Decimal(canon) * Decimal(factor)))
                except Exception:
                    dim = base = None
        out.append({"raw": raw, "canon": canon, "dim": dim, "base": base})
    return out


def _allowed_number_keys(text):
    """All canonical numeric values (incl. words/Chinese/Roman) in evidence."""
    allowed = set()
    units = set()
    for n in _number_mentions(text):
        allowed.add(n["canon"])
        if n["dim"]:
            units.add((n["dim"], n["base"]))
    for w in _EN_NUM_WORD_RX.finditer(text or ""):
        allowed.add(str(_EN_NUM_WORDS[w.group(1).lower()]))
    for w in _ZH_NUM_WORD_RX.finditer(text or ""):
        v = _parse_cn_number(w.group(1))
        if v is not None:
            allowed.add(str(v))
    for w in _ROMAN_RX.finditer(text or ""):
        if w.group(1).upper() in _ROMAN_VALUE:
            allowed.add(str(_ROMAN_VALUE[w.group(1).upper()]))
    return allowed, units


def _strip_dates(text):
    """Remove recognised date mentions before numeric comparison (v2.9.7).

    Dates are enforced separately by the date guard; leaving their component
    numbers in the numeric check would flag e.g. `2027-05-14` against an
    evidence date written as `14 May 2027`.
    """
    t = text or ""
    for rx in (_MDY_NAME_RX, _DMY_NAME_RX, _ISO_DATE_RX, _US_DATE_RX, _ZH_DATE_RX):
        t = rx.sub(" ", t)
    return t


def unsupported_numbers(answer, hits):
    """Numeric tokens in the answer that do not appear in any retrieved record.

    Used as a blocking guard before an LLM answer is shown (v2.9.3; hardened in
    v2.9.7): a model can cite a valid chunk and still alter a lab value, dose,
    date or lesion size.  Comparisons normalise sign, thousands commas, trailing
    zeros, scientific notation, English/Chinese number words, contextual Roman
    numerals (stage/grade III) and common unit conversions (cm/mm, g/mg/mcg,
    ml/dL/L).  A dropped minus sign or a changed unit-magnitude value is
    therefore flagged instead of passing numerically.
    """
    scrub = _BRACKET_TOK.sub(" ", answer or "")
    scrub = _PID_RX.sub(" ", scrub)
    scrub = _strip_dates(scrub)
    ctx = " ".join(deidentify(h.text) for h in hits)
    allowed, allowed_units = _allowed_number_keys(ctx)
    out = []
    for n in _number_mentions(scrub):
        ok = n["canon"] in allowed
        if not ok and n["dim"] and (n["dim"], n["base"]) in allowed_units:
            ok = True
        if not ok and n["raw"] not in out:
            out.append(n["raw"])
    for w in _EN_NUM_WORD_RX.finditer(scrub):
        v = _EN_NUM_WORDS[w.group(1).lower()]
        if str(v) not in allowed:
            raw = w.group(0)
            if raw not in out:
                out.append(raw)
    for w in _ZH_NUM_WORD_RX.finditer(scrub):
        v = _parse_cn_number(w.group(1))
        if v is not None and str(v) not in allowed:
            raw = w.group(1)
            if raw not in out:
                out.append(raw)
    for w in _ROMAN_RX.finditer(scrub):
        key = w.group(1).upper()
        if key in _ROMAN_VALUE and str(_ROMAN_VALUE[key]) not in allowed:
            raw = w.group(1)
            if raw not in out:
                out.append(raw)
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
    cites = [m.start() for m in _CITE_CHUNK_RX.finditer(a)]
    cites += [m.start() for m in _CITE_DOC_RX.finditer(a)]
    has_cite = bool(cites)
    if has_cite:
        opening = a[:180]
        if any(rx.search(opening) for rx in _STRONG_REFUSAL_RL):
            return True
        # A weak "does not contain" phrase only counts as a refusal when it
        # comes BEFORE any citation (i.e. the model is declining to answer),
        # not as a tail note such as "Note: the other documents do not contain
        # the diagnosis." after a cited answer (v2.9.7; previously any short
        # answer (<280 chars) with such a tail note was discarded).
        first_cite = min(cites)
        for rx in _WEAK_REFUSAL_WITH_CITE_RL:
            m = rx.search(a)
            if m and m.start() < 180 and m.start() < first_cite:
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
_STAGE_RX = re.compile(r"\bstage\s*(IV|III|II|I|0|5|[1-4])\b", re.I)
_STAGE_NUM = {"i": 1, "ii": 2, "iii": 3, "iv": 4,
              "0": 0, "1": 1, "2": 2, "3": 3, "4": 4, "5": 5}
_ISO_DATE_RX = re.compile(r"\b(\d{4})[-/](\d{1,2})[-/](\d{1,2})\b")
_US_DATE_RX = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_MONTH_NAME_RX = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
                  r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
                  r"nov(?:ember)?|dec(?:ember)?)")
_MONTH_NUM = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
              "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
_MDY_NAME_RX = re.compile(
    rf"\b({_MONTH_NAME_RX})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I)
_DMY_NAME_RX = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_NAME_RX})\.?,?\s+(\d{{4}})\b", re.I)
_ZH_DATE_RX = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]")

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
    """Normalise dates to ISO YYYY-MM-DD (v2.9.7).

    Accepts ISO (`2026-01-19`), year-first slash (`2026/01/19`), US slash
    (`01/19/2026`), English month names (`January 19, 2026`, `19 Jan 2026`)
    and Chinese (`2026年1月19日` / `号`).  Invalid calendar dates are dropped.
    """
    from datetime import date

    out = set()

    def _add(y, mo, d):
        try:
            out.add(date(int(y), int(mo), int(d)).isoformat())
        except Exception:
            pass

    t = text or ""
    for m in _ISO_DATE_RX.finditer(t):
        _add(m.group(1), m.group(2), m.group(3))
    for m in _US_DATE_RX.finditer(t):
        _add(m.group(3), m.group(1), m.group(2))
    for m in _MDY_NAME_RX.finditer(t):
        key = m.group(1).lower()[:3]
        if key in _MONTH_NUM:
            _add(m.group(3), _MONTH_NUM[key], m.group(2))
    for m in _DMY_NAME_RX.finditer(t):
        key = m.group(2).lower()[:3]
        if key in _MONTH_NUM:
            _add(m.group(3), _MONTH_NUM[key], m.group(1))
    for m in _ZH_DATE_RX.finditer(t):
        _add(m.group(1), m.group(2), m.group(3))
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


_CLAIM_QUALIFIER_TOKENS = {
    "type", "mellitus", "form", "stage", "grade", "variant", "subtype",
    "nos", "unspecified", "disease", "disorder", "syndrome", "chronic", "acute",
}
_CLAIM_AFFIRM_RX = re.compile(
    r"\b(?:has|have|had|diagnosed|shows?|reveals?|indicates?|documents?|takes?|"
    r"taking|started|present|positive|confirmed|consistent\s+with|on)\b|"
    r"患有|确诊|服用|阳性|提示|有", re.I)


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
            # v2.9.7: negation/family scope is evaluated per comma clause, not
            # per sentence, so "Denies chest pain, has diabetes." keeps the
            # second clause affirmative.  A bare continuation without its own
            # verb ("Denies fever, cough") inherits the previous clause's flag.
            inherited_neg = inherited_family = False
            for part in re.split(r"[,，;；]+", sent):
                part = part.strip()
                if not part:
                    continue
                toks = set(_clinical_tokens(part))
                if not toks:
                    continue
                neg = bool(_NEG_CTX_RX.search(part))
                family = bool(_FAMILY_RX.search(part))
                if not neg and inherited_neg and not _CLAIM_AFFIRM_RX.search(part):
                    neg = True
                if not family and inherited_family and not _CLAIM_AFFIRM_RX.search(part):
                    family = True
                inherited_neg, inherited_family = neg, family
                evidence_clauses.append({"tokens": toks, "neg": neg,
                                         "family": family})
    all_evidence_tokens = set()
    for c in evidence_clauses:
        all_evidence_tokens.update(c["tokens"])
    conflicts = []
    for claim in claims:
        need = set(claim["tokens"])
        # Bare qualifier words (type / mellitus / stage / grade / disease ...)
        # describe a named condition but cannot be asserted on their own; they
        # are ignored when checking coverage so "Diabetes." is not rejected
        # against a note that says "type 2 diabetes mellitus".
        core = need - _CLAIM_QUALIFIER_TOKENS
        if not core:
            continue
        occ = [c for c in evidence_clauses if core <= c["tokens"]]
        missing = sorted(core - all_evidence_tokens)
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
# Discourse/framing/modifier words that are not clinical assertions by themselves.
# Keeping them out of the claim-token set lets the adaptive layer accept
# grounded paraphrases such as "new-onset ...", "upper lobe ..." or
# "switched to ..." without weakening the check on the clinical content words.
_ADAPTIVE_STOP |= {
    "new", "newly", "worsening", "worsened", "improving", "improved",
    "persistent", "intermittent", "recurrent", "recurring", "progressive",
    "unstable", "symptomatic", "asymptomatic", "unilateral", "bilateral",
    "upper", "lower", "distal", "proximal", "anterior", "posterior",
    "medial", "lateral", "superior", "inferior", "small", "large", "tiny",
    "poorly", "differentiated", "given", "administered", "initiated",
    "placed", "switched", "changed", "discontinued", "stopped", "held",
    "restarted", "medical", "surgical", "conservative", "topical", "local",
    "intravenous", "subcutaneous", "intramuscular", "tablet", "tablets",
    "capsule", "capsules", "pills", "pill", "twice", "once", "three",
    "times", "day", "days", "week", "weeks", "month", "months", "year",
    "years", "old", "age", "aged", "female", "male", "woman", "man",
    "adult", "mr", "mrs", "ms", "having", "undergoing", "undergone",
    "described", "noted", "documentation", "controlled", "uncontrolled",
    "medically", "optimally", "closely", "she", "he", "they", "we", "it",
    "her", "his", "their", "our", "regarding", "history", "physical",
    "examination", "exam", "impression", "plan", "assessment", "overall",
    "otherwise", "reportedly", "apparently", "clearly", "notably", "onset",
    "affect", "affects", "affected", "cause", "causes", "caused", "involve",
    "involves", "involved", "occur", "occurs", "occurred", "feature",
    "features", "manifest", "manifests", "lead", "leads", "require",
    "requires", "need", "needs", "respond", "responds", "responded",
    "failed", "failed", "seen", "note", "transitioned", "rotation",
    "rotated", "transition", "switch", "switching", "remains", "remain",
    "continue", "continuing", "initiate", "administer", "prescribe",
    "diagnose", "evaluate", "evaluated", "evaluation", "monitor",
    "monitored", "monitoring", "followed", "refer", "referred", "discussed",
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
    "shortness": "dyspnea", "dyspnoea": "dyspnea",
    "hyperglycaemia": "hyperglycemia", "hypoglycaemia": "hypoglycemia",
    "hyperlipidaemia": "hyperlipidemia", "hypercholesterolemia": "hyperlipidemia",
    "hypercholesterolaemia": "hyperlipidemia",
    "leukaemia": "leukemia", "anaemia": "anemia", "oedema": "edema",
    "paediatric": "pediatric", "haemophilia": "hemophilia",
}
_ADAPTIVE_CLINICAL_SUFFIX_RX = re.compile(
    r"(?:itis|osis|iasis|emia|aemia|pathy|oma|trophy|plasia|"
    r"ectomy|oscopy|gram|graphy|algia|odynia|penia|philia|megaly|spasm|"
    r"stenosis|sclerosis|malacia|necrosis|rrhage|rrhea|cele|ectasis|lysis|"
    r"tropin|uria|vir|mab|nib|tinib|flozin|gliflozin|statin|sartan|"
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
    r"\b(?:possible|possibly|likely|unlikely|probable|probably|presumed|"
    r"putative|may|might|could|suspected|suspect|suggests?|suggesting|"
    r"concern\s+for|rule\s+out|ruled\s+out|cannot\s+exclude|can't\s+exclude|"
    r"unclear|uncertain|if|whether|recommend\w*|consider\w*|differential|"
    r"question|working\s+diagnosis)\b", re.I)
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
# Additional assertion frames: medication switches/restarts, passive orders
# ("Trientine was started"), regimen contents, presentation and causation.
_ADAPTIVE_EXTRA_PHRASE_RX = re.compile(
    r"\b(?:(?:is|are|was|were|remains?|kept|maintained|continued|switched|"
    r"changed)\s+(?:on|to)\s+|(?:started|initiated|begun|placed|put)\s+"
    r"(?:on|with)\s+|(?:was|were|has\s+been|have\s+been|is|are)\s+"
    r"(?:given|administered|prescribed|started|initiated)\s+(?:on\s+|with\s+)?|"
    r"(?:regimen|treatment\s+plan|medication\s+list|medications?|therapy)\s+"
    r"(?:includes?|contains?|is|are|consists?\s+of)\s+|"
    r"(?:problem\s+list|diagnos[ie]s|conditions?|medical\s+history)\s+"
    r"(?:includes?|contains?|lists?)\s+|"
    r"(?:presented|presents?|presenting)\s+with\s+|"
    r"(?:complains?|complained|reports?|reported)\s+(?:of\s+)?|"
    r"(?:developed|develops?|experiencing|experiences?)\s+|"
    r"(?:secondary\s+to|due\s+to|caused\s+by|diagnosed\s+as)\s+)"
    r"(?:a\s+|an\s+|the\s+)?"
    r"([A-Za-z][A-Za-z0-9'/-]*(?:\s+[A-Za-z][A-Za-z0-9'/-]*){0,4})", re.I)
_ADAPTIVE_PASSIVE_CLAIM_RX = re.compile(
    r"\b([A-Za-z][A-Za-z0-9'/-]*(?:\s+[A-Za-z][A-Za-z0-9'/-]*){0,3})\s+"
    r"(?:was|were|has\s+been|have\s+been|is|are)\s+"
    r"(?:started|initiated|prescribed|given|administered|continued|"
    r"restarted|switched|transitioned|rotated)\b", re.I)
_ADAPTIVE_SUBJECT_RX = re.compile(
    r"\b([A-Za-z][A-Za-z0-9'/-]*(?:\s+[A-Za-z][A-Za-z0-9'/-]*){0,3})\s+"
    r"(?:is|are|was|were)\s+(?:[A-Za-z][A-Za-z0-9'/-]*\s+){0,3}"
    r"(?:medication|medicine|drug|therapy|treatment|regimen)\b", re.I)
# Evidence-derived abbreviations, e.g. "Systemic lupus erythematosus (SLE)".
_ABBREV_AFTER_RX = re.compile(
    r"\b([A-Za-z][A-Za-z0-9'\-]*(?:\s+[A-Za-z][A-Za-z0-9'\-]*){0,5})\s*"
    r"\(([A-Z][A-Z0-9]{1,7})\)")
_ABBREV_BEFORE_RX = re.compile(
    r"\b([A-Z][A-Z0-9]{2,7})\s*\(([A-Za-z][A-Za-z0-9'\-]*"
    r"(?:\s+[A-Za-z][A-Za-z0-9'\-]*){1,4})\)")
# Lightweight Chinese assertion cues (used only when the cited evidence itself
# contains Chinese text, to avoid cross-lingual false positives).
_ZH_ASSERT_RX = re.compile(
    r"(?:患有|(?<![没未])有|诊断为?|确诊为?|检查提示|结果提示|提示|发现|表现为|"
    r"合并|伴发|继发于|服用|口服|使用|接受|给予|改用|加用|"
    r"治疗方案(?:为|含|包括)|用药(?:为|含|包括))")
_ZH_HEDGE_RX = re.compile(r"(?:可能|或许|疑似|考虑|不排除|待排|需排除|建议|如果|若|是否)")
_ZH_FRAMING = (
    "患者", "目前", "既往", "长期", "每日", "每次", "一天", "口服", "静脉",
    "治疗", "药物", "用药", "疾病", "综合征", "以及", "同时", "合并", "并发",
    "并且", "开始", "继续", "接受", "给予", "使用", "服用", "诊断为", "确诊为",
    "患有", "有", "的", "了", "在", "是", "为", "并", "和", "与", "及", "等",
    "后", "前", "时", "已", "一种", "方案", "包括", "含", "提示", "发现",
)


def _mine_abbreviations(text):
    """Mine document-local acronym definitions such as '... (SLE)' / 'SLE (...)'."""
    mapping = {}
    for m in _ABBREV_AFTER_RX.finditer(text or ""):
        phrase, acro = m.group(1).strip(), m.group(2).strip().lower()
        if len(acro) < 3 or phrase.lower() == acro:
            continue
        words = re.findall(r"[A-Za-z]+", phrase.lower())
        initials = "".join(w[0] for w in words)
        if not initials or acro[0] != initials[0]:
            continue
        mapping.setdefault(acro, phrase)
    for m in _ABBREV_BEFORE_RX.finditer(text or ""):
        acro, phrase = m.group(1).strip().lower(), m.group(2).strip()
        if len(acro) >= 3 and phrase.lower() != acro:
            mapping.setdefault(acro, phrase)
    return mapping


def _adaptive_normalize(text, abbreviations=None):
    t = _scrub_answer(text or "").lower()
    t = re.sub(r"\b(?:glycated\s+hemoglobin|glycated\s+haemoglobin|"
               r"hemoglobin\s+a1c|haemoglobin\s+a1c|hba1c)\b", " a1c ", t)
    t = re.sub(r"\bchronic\s+kidney\s+disease\b", " ckd ", t)
    t = re.sub(r"\bend[- ]stage\s+(?:kidney|renal)\s+disease\b", " esrd ", t)
    t = re.sub(r"\batrial\s+fibrillation\b", " afib ", t)
    t = re.sub(r"\b(?:type\s*2\s+)?diabetes(?:\s+mellitus)?\b", " diabetes ", t)
    t = re.sub(r"\b(?:high\s+blood\s+pressure|hypertensive\s+disease)\b",
               " hypertension ", t)
    t = re.sub(r"\b(?:shortness\s+of\s+breath|difficulty\s+breathing)\b",
               " dyspnea ", t)
    t = re.sub(r"\b(?:heart\s+attack|myocardial\s+infarction)\b",
               " myocardial_infarction ", t)
    t = re.sub(r"\bhigh\s+(?:blood\s+)?sugar\b", " hyperglycemia ", t)
    t = re.sub(r"\blow\s+(?:blood\s+)?sugar\b", " hypoglycemia ", t)
    t = re.sub(r"\bhigh\s+cholesterol\b", " hyperlipidemia ", t)
    t = re.sub(r"\bhuman\s+immunodeficiency\s+virus\b", " hiv ", t)
    # Apply document-local abbreviations learned from the cited chunks.
    if abbreviations:
        for acro, phrase in sorted(abbreviations.items(), key=lambda kv: -len(kv[0])):
            t = re.sub(r"(?<![a-z0-9])" + re.escape(acro) + r"(?![a-z0-9])",
                       " " + phrase.lower() + " ", t)
    return t


def _adaptive_token_sequence(text, abbreviations=None):
    out = []
    for m in re.finditer(r"[a-z][a-z0-9]*", _adaptive_normalize(text, abbreviations)):
        tok = m.group(0)
        if len(tok) <= 2 or tok.isdigit() or tok in _ADAPTIVE_STOP:
            continue
        canon = _TERM_SYNONYMS.get(tok, _ADAPTIVE_SYNONYMS.get(tok, tok))
        if canon in _ADAPTIVE_STOP:
            continue
        out.append(canon)
    return out


def _adaptive_tokens(text, abbreviations=None):
    return _adaptive_token_sequence(text, abbreviations)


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
    if len(tg) >= 3:
        for e in ev_tokens:
            if len(e) < 4:
                continue
            eg = _adaptive_trigrams(e)
            if eg and len(tg & eg) / len(tg | eg) >= 0.62:
                return True
    # More flexible morphology: spelling variants, hyphenation/space changes,
    # derivational forms sharing a long clinical root, and singular/plural-like
    # containment.  Restricted to longer tokens to avoid matching short common
    # words by accident.
    if len(tok) >= 6:
        for e in ev_tokens:
            if len(e) < 6:
                continue
            shorter, longer = sorted((len(tok), len(e)))
            # v2.9.7: tightened so near-lookalike disease names (e.g.
            # pneumoconiosis vs pneumonitis, rheumatoid vs rheumatic) do not
            # ground each other; inflectional variants are handled by stems.
            if (tok in e or e in tok) and shorter / longer >= 0.88 and shorter >= 7:
                return True
            if abs(len(tok) - len(e)) <= 3 and SequenceMatcher(
                    None, tok, e).ratio() >= 0.92:
                return True
    return False


# Clause splitter: contrastive/punctuation boundaries and "and <verb>" so a
# negation/hedge in one clause does not hide an assertion in another clause.
_ADAPTIVE_CLAUSE_SPLIT_RX = re.compile(
    r"\s*(?:;\s*|,\s*(?:and|but|yet|however|although|though|whereas)\b\s*|"
    r"\s+(?:but|however|yet|although|though|whereas)\s+|"
    r",\s*(?:not|rather\s+than|instead\s+of)\b\s*|"
    r",\s*(?=(?:has|have|had|takes?|taking|receives?|receiving|is|are|was|"
    r"were|started|diagnosed|presented|presents|complains?|reports?|developed|"
    r"experiencing|switched|transitioned|rotated|continues?|remains?|on)\b)|"
    r"\band\s+(?=(?:takes?|taking|receives?|receiving|is|are|was|were|has|"
    r"have|had|started|prescribed|treated|given|administered|diagnosed|"
    r"presented|presents|complains?|reports?|developed|experiencing|switched|"
    r"transitioned|rotated|switching|continues?|remains?|on)\b))\s*", re.I)


def _adaptive_sentences(answer):
    """Split into sentences while keeping decimals ('1.3') and terminal '?'."""
    text = _scrub_answer(answer)
    out, buf = [], []
    for i, ch in enumerate(text):
        if ch == "\n":
            if buf:
                out.append("".join(buf).strip())
                buf = []
            continue
        if ch in ".!?":
            decimal = (ch == "." and 0 < i < len(text) - 1
                       and text[i - 1].isdigit() and text[i + 1].isdigit())
            buf.append(ch)
            if not decimal:
                out.append("".join(buf).strip())
                buf = []
            continue
        buf.append(ch)
    if buf:
        out.append("".join(buf).strip())
    return [s for s in out if s]


def _adaptive_initials(text):
    """Acronyms implied by consecutive words of the evidence (e.g. SLE, EDS).

    v2.9.7: requires at least two capitalized (or all-caps) words in the
    window, so ordinary lowercase prose no longer mints arbitrary 3-letter
    acronyms that would accept almost any expansion.
    """
    words = re.findall(r"[A-Za-z][A-Za-z0-9]*", text or "")
    out = set()
    for i in range(len(words)):
        for j in range(i + 2, min(len(words), i + 3) + 1):
            window = words[i:j]
            if sum(1 for w in window if w[0].isupper()) < 2:
                continue
            acro = "".join(w[0].lower() for w in window)
            if len(acro) >= 3:
                out.add(acro)
    return out


_RAW_SENTENCE_SPLIT_RX = re.compile(r"(?<=[.!?])\s+")


def _raw_sentences(text):
    """Split text into sentences WITHOUT stripping citation brackets.

    Decimal points ('1.3') are not treated as sentence ends.
    """
    out, buf = [], []
    s = text or ""
    for i, ch in enumerate(s):
        if ch == "\n":
            if buf:
                out.append("".join(buf).strip())
                buf = []
            continue
        if ch in ".!?":
            decimal = (ch == "." and 1 <= i < len(s) - 1
                       and s[i - 1].isdigit() and s[i + 1].isdigit())
            buf.append(ch)
            if not decimal:
                out.append("".join(buf).strip())
                buf = []
            continue
        buf.append(ch)
    if buf:
        out.append("".join(buf).strip())
    return [x for x in out if x]


def _hits_cited_in(sentence, hits):
    """Cited hits referenced inside one answer sentence (chunk or doc ids)."""
    text = sentence or ""
    ids = {m.group(0) for m in _CITE_CHUNK_RX.finditer(text)}
    doc_ids = {m.group(0) for m in _CITE_DOC_RX.finditer(text)}
    if not ids and not doc_ids:
        return []
    out = []
    for h in hits or []:
        if getattr(h, "chunk_id", None) in ids or getattr(h, "doc_id", None) in doc_ids:
            out.append(h)
    return out


def _adaptive_acronym_grounded(seq, ev_tokens):
    """Tokens covered by an answer expansion whose initials match an evidence acronym."""
    grounded = set()
    n = len(seq)
    for i in range(n):
        for j in range(i + 2, min(n, i + 5) + 1):
            acro = "".join(t[0] for t in seq[i:j])
            if len(acro) >= 3 and acro in ev_tokens:
                grounded.update(seq[i:j])
    return grounded


def _zh_grounded(span, evidence):
    """Ground a Chinese clinical entity against Chinese cited evidence.

    v2.9.7: tightened.  Short terms (<=5 distinct han characters, e.g.
    `慢性肾炎` vs evidence `慢性胃炎`) must match near-exactly; the old 0.75
    character / 0.67 bigram thresholds let one-character lookalikes through.
    """
    span = re.sub(r"\s+", "", span or "")
    if len(span) < 2:
        return True
    if span in evidence:
        return True
    chars = [c for c in span if "\u4e00" <= c <= "\u9fff"]
    if len(chars) < 2:
        return True
    ev_chars = {c for c in evidence if "\u4e00" <= c <= "\u9fff"}
    ratio = sum(1 for c in set(chars) if c in ev_chars) / len(set(chars))
    bigrams = {span[i:i + 2] for i in range(len(span) - 1)
               if all("\u4e00" <= c <= "\u9fff" for c in span[i:i + 2])}
    b_ratio = (sum(1 for b in bigrams if b in evidence) / len(bigrams)) if bigrams else 0.0
    if len(set(chars)) <= 5:
        return ratio >= 0.85 and b_ratio >= 0.85
    return ratio >= 0.85 and b_ratio >= 0.75


def _zh_adaptive_missing(clause, evidence):
    """Extract Chinese clinical entities after assertion cues and check grounding."""
    missing = []
    matches = list(_ZH_ASSERT_RX.finditer(clause or ""))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(clause)
        seg = clause[m.end():end]
        seg = re.split(r"[，,；;。.!?！？\n]", seg)[0].strip()
        for _ in range(3):
            changed = False
            for w in sorted(_ZH_FRAMING, key=len, reverse=True):
                if seg.startswith(w) and len(seg) > len(w):
                    seg = seg[len(w):].strip()
                    changed = True
                if seg.endswith(w) and len(seg) > len(w):
                    seg = seg[:-len(w)].strip()
                    changed = True
            if not changed:
                break
        parts = re.split(r"(?:并且|同时|以及|合并|并发|并|和|与|及|等|的|了|在|是|为)", seg)
        for part in parts:
            part = re.sub(r"[\s，,。;；:：()（）]", "", part)
            for _ in range(2):
                changed = False
                for w in sorted(_ZH_FRAMING, key=len, reverse=True):
                    if part.startswith(w) and len(part) > len(w):
                        part = part[len(w):]
                        changed = True
                    if part.endswith(w) and len(part) > len(w):
                        part = part[:-len(w)]
                        changed = True
                if not changed:
                    break
            if len(re.findall(r"[\u4e00-\u9fff]", part)) >= 2:
                if not _zh_grounded(part, evidence) and part not in missing:
                    missing.append(part)
    return missing


def _adaptive_clause_missing(clause, ev_tokens, ev_stems, abbreviations):
    """Return ungrounded clinical content words for one assertive clause."""
    triggered = bool(_ADAPTIVE_ASSERT_RX.search(clause)
                     or _ADAPTIVE_EXTRA_PHRASE_RX.search(clause)
                     or _ADAPTIVE_PASSIVE_CLAIM_RX.search(clause)
                     or _ADAPTIVE_SUBJECT_RX.search(clause))
    if not triggered:
        return []
    seq = _adaptive_token_sequence(clause, abbreviations)
    acronym_grounded = _adaptive_acronym_grounded(seq, ev_tokens)
    missing, seen = [], set()

    def consider(tok):
        if tok in seen or tok in acronym_grounded:
            return
        if _adaptive_grounded(tok, ev_tokens, ev_stems):
            return
        seen.add(tok)
        missing.append(tok)

    for rx in (_ADAPTIVE_PHRASE_RX, _ADAPTIVE_EXTRA_PHRASE_RX,
               _ADAPTIVE_PASSIVE_CLAIM_RX, _ADAPTIVE_SUBJECT_RX):
        for m in rx.finditer(clause):
            for tok in _adaptive_tokens(m.group(1), abbreviations):
                consider(tok)
    for m in _ADAPTIVE_PRE_DX_RX.finditer(_adaptive_normalize(clause, abbreviations)):
        for tok in _adaptive_tokens(m.group(1), abbreviations):
            consider(tok)
    for tok in seq:
        if _ADAPTIVE_CLINICAL_SUFFIX_RX.search(tok) or tok in _ADAPTIVE_SHORT_CLINICAL:
            consider(tok)
    return missing


def _adaptive_claim_conflicts(answer, hits):
    """Evidence-adaptive, clause-level clinical assertion grounding.

    Unlike the curated category checks, this layer does not depend on a fixed
    disease/drug enumeration.  It mines document-local abbreviations from the
    cited chunks, canonicalises common clinical paraphrases, checks both drug
    and condition assertions in either word order, and aligns clinical content
    tokens with the cited text using exact/stem, fuzzy-morphological and
    character-trigram matching.  Negation, family-history and hedging are
    evaluated per clause (a negative clause no longer masks a positive claim
    joined by 'but'/'and'), and question sentences are skipped.  When the cited
    evidence itself is Chinese, a lightweight Chinese entity check is applied;
    English-only evidence does not trigger that check, avoiding cross-lingual
    false positives on faithful translations.
    """
    if not answer or not hits:
        return []
    evidence = "\n".join(deidentify(getattr(h, "text", "") or "")
                         for h in hits or [])
    abbreviations = _mine_abbreviations(evidence)
    ev_tokens = set(_adaptive_tokens(evidence, abbreviations))
    ev_tokens.update(_adaptive_initials(evidence))
    # v2.9.7: any Chinese character in the cited evidence enables the Chinese
    # entity check (previously >= 8 characters silently skipped short notes).
    evidence_has_zh = bool(re.search(r"[\u4e00-\u9fff]", evidence))
    if not ev_tokens and not evidence_has_zh:
        return []
    ev_stems = {_adaptive_stem(t) for t in ev_tokens}
    conflicts = []
    for sent in _adaptive_sentences(answer):
        if len(sent) < 8 or sent.rstrip().endswith("?"):
            continue
        for clause in _ADAPTIVE_CLAUSE_SPLIT_RX.split(sent):
            clause = clause.strip(" ,;.!?")
            if len(clause) < 6:
                continue
            if (is_negative_finding(clause) or _NEG_CTX_RX.search(clause)
                    or _FAMILY_RX.search(clause)):
                continue
            if _ADAPTIVE_HEDGE_RX.search(clause) or _ZH_HEDGE_RX.search(clause):
                continue
            missing = _adaptive_clause_missing(clause, ev_tokens, ev_stems,
                                               abbreviations)
            if evidence_has_zh and _ZH_ASSERT_RX.search(clause):
                for frag in _zh_adaptive_missing(clause, evidence):
                    if frag not in missing:
                        missing.append(frag)
            missing = [tok for i, tok in enumerate(missing) if tok not in missing[:i]]
            if missing:
                conflicts.append({
                    "type": "adaptive_claim",
                    "claim": clause[:160],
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

    # v2.9.7: laterality is attributed per answer sentence to the chunks that
    # sentence cites, not to the union of every cited chunk.  A sentence citing
    # a left-side chunk cannot claim "right" just because another cited chunk
    # mentions a right-sided finding.
    a_sides, e_sides = _norm_sides(scrub), _norm_sides(evidence)
    side_conflicts = []
    for sent in _raw_sentences(answer):
        s_sides = _norm_sides(_scrub_answer(sent))
        if not s_sides:
            continue
        cited = _hits_cited_in(sent, hits)
        if cited:
            s_ev = set()
            for h in cited:
                s_ev |= _norm_sides(deidentify(getattr(h, "text", "") or ""))
        else:
            s_ev = e_sides
        if not s_sides <= s_ev:
            side_conflicts.append({"type": "laterality", "answer": sorted(s_sides),
                                   "evidence": sorted(s_ev)})
    if side_conflicts:
        conflicts.extend(side_conflicts)
    elif a_sides and not a_sides <= e_sides:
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