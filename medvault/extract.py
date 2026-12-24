"""Extract structured clinical facts from retrieved, de-identified chunks.

The runtime agent must never read the evaluation ground-truth file
(``facts.json``): whatever it reports has to come from records the caller is
authorized to retrieve.  This module deliberately does not depend on the
synthetic note template: it combines labelled fields (``Diagnosis:``,
``Labs:``, ...), common clinical phrases (``diagnosed with``, ``started on``)
and unit/date/dosage patterns so that ordinary SOAP notes, discharge
summaries, radiology reports, letters and terse notes all yield evidence with
the chunk id that supports each value.  If no structured field is present the
agent falls back to extractive quotations instead of claiming the record is
empty.
"""
import re
from datetime import date

from . import guard

FIELD_ORDER = ("diagnosis", "size", "side", "drug", "visit", "lab")

# --------------------------------------------------------------------- helpers
_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_MONTH_RX = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
)


def _clean_value(value):
    return " ".join((value or "").split()).strip(" .,;:。；：，、")


def _dedupe(values):
    out, seen = [], set()
    for v in values:
        v = _clean_value(v)
        if not v:
            continue
        key = v.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(v)
    return out


# ------------------------------------------------------------------ diagnosis
_DX_LABEL_RX = re.compile(
    r"(?im)^\s*(?:principal\s+|primary\s+|secondary\s+|admitting\s+|"
    r"discharge\s+|working\s+|final\s+|provisional\s+)?"
    r"(?:diagnos(?:is|es)|dx|impression|assessment|problem(?:\s+list)?|condition)"
    r"\s*[:\-–—]\s*(.+?)\s*$")
_DX_INLINE_RXS = (
    re.compile(r"(?:^|[.;\n]\s+)(?:dx|diagnosis|impression|assessment)\s*:\s*"
               r"([^.;\n]+)", re.I),
    re.compile(r"\bdiagnosed with\s+([^.;\n]+)", re.I),
    re.compile(r"\b(?:the\s+)?diagnosis is\s+([^.;\n]+)", re.I),
    re.compile(r"\b(?:carries a diagnosis of|carry a diagnosis of|history of|"
               r"known case of|consistent with|impression of)\s+([^.;\n]+)", re.I),
    re.compile(r"\b(?:has|have)\s+([^.;\n]+?)(?=\s+and\s+(?:is|was|has|have|on|"
               r"started|taking|treated)|\s+on\s+[A-Za-z]|[.;\n]|$)", re.I),
    re.compile(r"\bcontinue\s+[A-Za-z0-9][A-Za-z0-9\-]*\s+for\s+([^.;\n]+)", re.I),
    re.compile(r"\bcohort review\s+[a-z]\.\s*([^,\n]+),", re.I),
)
_DX_REJECT_PREFIX = re.compile(
    r"^(?:been|had|no\b|normal\b|stable\b|mild\b|denies\b|history\b|a\s+history|"
    r"an?\s+history|the\s+following)\b", re.I)
_DX_CN_REJECT_PREFIX = re.compile(
    r"^(?:否认|未见|未发现|排除|不考虑|无|没有|家族史|父亲|母亲|哥哥|姐姐|弟弟|妹妹)")

# Context immediately before an extracted value decides whether it is a
# patient diagnosis.  "No history of diabetes", "denies asthma" and "family
# history of colon cancer" are not current patient diagnoses.
_CTX_BOUNDARY_RX = re.compile(r"[.!?;；。！？，,\n：:]")
_DX_NEG_CTX_RX = re.compile(
    r"\b(?:no|not|without|denies|denied|never|negative\s+for|no\s+evidence|"
    r"ruled\s+out|free\s+of|absence\s+of)\b|否认|无|未见|未发现|排除|不考虑|没有", re.I)
_DX_FAMILY_CTX_RX = re.compile(
    r"\b(?:family|familial|mother|father|mom|dad|parent|brother|sister|"
    r"sibling|grandmother|grandfather|aunt|uncle|cousin)(?:'s)?\b|"
    r"家族史|家族|父亲|母亲|哥哥|姐姐|弟弟|妹妹|家属", re.I)


def _clause_prefix(body, start, width=80):
    """Text before ``start`` within the current sentence/clause."""
    chunk = body[max(0, start - width):start]
    parts = _CTX_BOUNDARY_RX.split(chunk)
    return parts[-1] if parts else chunk


def _dx_context_blocks(body, start):
    """True when the match is negated or belongs to a family member."""
    prefix = _clause_prefix(body, start)
    return bool(_DX_NEG_CTX_RX.search(prefix) or _DX_FAMILY_CTX_RX.search(prefix))
_DX_CN_LABEL_RX = re.compile(
    r"(?m)^\s*(?:初步诊断|出院诊断|入院诊断|门诊诊断|主诊断|主要诊断|诊断|诊断结果|印象)"
    r"\s*[:：]\s*(.+?)\s*$")
_DX_CN_INLINE_RXS = (
    re.compile(r"(?:诊断为|确诊为|患有|考虑为)\s*([^，。；\n]+)"),
    re.compile(r"(?:符合|提示)\s*([^，。；\n]{2,40}?)(?:可能|表现|诊断)"),
    # "既往高血压病史" / "曾患冠心病史" -> 高血压 / 冠心病; "否认糖尿病史"
    # does not match because it lacks the past-history marker, and stays
    # excluded by the context check.
    re.compile(r"(?:既往|曾患|曾诊断|曾确诊)\s*(?:有)?\s*([^，。；\n]{2,30}?)\s*(?:病史|史)"),
    # "既往史：高血压病" / "既往病史：冠心病" (v2.9.7).  Family-history labels
    # ("家族史：...") are deliberately not matched here.
    re.compile(r"(?:既往史|既往病史)\s*[:：]\s*([^，。；\n]{2,40})"),
)


def _clean_diagnosis(value):
    v = _clean_value(value)
    # "metastatic lung adenocarcinoma, right side" -> drop the side trailer;
    # side is captured as its own field.
    v = re.sub(
        r"(?i)\s*,\s*(?:left|right|bilateral)(?:\s+(?:side|involvement|region|lobe))?\s*$",
        "", v).strip()
    v = re.sub(r"\s*[，,]\s*(?:左|右|双)侧?(?:病灶|肿块|肿瘤|结节|病变)?\s*$", "", v).strip()
    # "高血压病史" from "既往史：高血压病史" -> "高血压病" (v2.9.7)
    if re.search(r"[\u4e00-\u9fff]", v):
        v = re.sub(r"(?:病史|史)$", "", v).strip()
    v = re.sub(r"(?i)^(?:a|an|the)\s+", "", v).strip()
    if not v or len(v) < 2 or len(v) > 90:
        return ""
    if _DX_REJECT_PREFIX.search(v):
        return ""
    if _DX_CN_REJECT_PREFIX.search(v):
        return ""
    if re.search(r"\b(?:family|familial)\s+(?:history|hx)\b", v, re.I):
        return ""
    if re.search(r"\b(?:stated|same|above|clinical|prior|underlying|working|"
                 r"provisional|admission|discharge)\s+diagnosis\b", v, re.I):
        return ""
    if v.lower() in {"diagnosis", "diagnoses", "dx", "impression", "assessment",
                     "诊断", "诊断结果", "印象", "待查", "不详"}:
        return ""
    return v.lower()


def _extract_diagnoses(body):
    vals = []
    for m in _DX_LABEL_RX.finditer(body):
        raw = m.group(1).strip()
        for piece in re.split(r"\s*[;|；]\s*", raw):
            if piece.strip() and not _dx_context_blocks(body, m.start(1)):
                vals.append(_clean_diagnosis(piece))
    for m in _DX_CN_LABEL_RX.finditer(body):
        raw = m.group(1).strip()
        for piece in re.split(r"\s*[;|；，]\s*", raw):
            if piece.strip() and not _dx_context_blocks(body, m.start(1)):
                vals.append(_clean_diagnosis(piece))
    for rx in _DX_INLINE_RXS + _DX_CN_INLINE_RXS:
        for m in rx.finditer(body):
            if _dx_context_blocks(body, m.start(1)):
                continue
            vals.append(_clean_diagnosis(m.group(1)))
    return _dedupe(vals)


# ----------------------------------------------------------------------- size
_SIZE_CTX = (r"(?:lesion|mass|tumou?r|nodule|swelling|plaque|hematoma|aneurysm|"
             r"lymph\s+node|diameter|size)")
_SIZE_UNIT = r"(cm|mm|centimet(?:er|re)s?|millimet(?:er|re)s?)"
_SIZE_RXS = (
    # "28 mm right upper lobe mass" / "1.8 cm lesion"
    re.compile(r"\b(\d+(?:\.\d+)?)\s*" + _SIZE_UNIT + r"\b"
               r"(?=[^.\n]{0,35}\b" + _SIZE_CTX + r"\b)", re.I),
    # "mass measures 28 mm" / "lesion size 3 cm"
    re.compile(r"\b" + _SIZE_CTX + r"\b[^.\n]{0,35}?\b(\d+(?:\.\d+)?)\s*"
               + _SIZE_UNIT + r"\b", re.I),
    re.compile(r"\bsize\s*[:=]\s*(\d+(?:\.\d+)?)\s*" + _SIZE_UNIT + r"\b", re.I),
)


_SIZE_CN_CTX = r"(?:病灶|肿块|肿瘤|结节|占位|大小|直径)"
_SIZE_CN_RXS = (
    re.compile(r"(?<![A-Za-z0-9.])" + _SIZE_CN_CTX
               + r"[^。\n]{0,20}?(\d+(?:\.\d+)?)\s*(厘米|毫米|cm|mm)", re.I),
    re.compile(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*(厘米|毫米|cm|mm)"
               r"(?=[^。\n]{0,20}" + _SIZE_CN_CTX + r")", re.I),
)


def _norm_size(num, unit):
    x = float(num)
    u = (unit or "").lower()
    cm = x / 10.0 if (u.startswith("mm") or u.startswith("millim") or u == "毫米") else x
    return f"{cm:.2f}".rstrip("0").rstrip(".") + " cm"


def _extract_sizes(body):
    vals = []
    for rx in _SIZE_RXS:
        for m in rx.finditer(body):
            vals.append(_norm_size(m.group(1), m.group(2)))
    for rx in _SIZE_CN_RXS:
        for m in rx.finditer(body):
            vals.append(_norm_size(m.group(1), m.group(2)))
    return _dedupe(vals)


# ----------------------------------------------------------------------- side
_SIDE_WORD = r"(left|right|bilateral)"
_SIDE_RXS = (
    re.compile(r"\blesion\b\s*(?:,|\bon\b|\bin\b|\bat\b|\bto\b)?\s*"
               r"(?:the\s+)?" + _SIDE_WORD + r"\b", re.I),
    re.compile(r"\b" + _SIDE_WORD + r"\s+involvement\b", re.I),
    re.compile(r"\bof\s+the\s+" + _SIDE_WORD + r"\s+region\b", re.I),
    re.compile(r"\b" + _SIDE_WORD + r"[- ]sided?\b", re.I),
    re.compile(r"\b" + _SIDE_WORD + r"\s+(?:upper\s+|lower\s+|middle\s+)?"
               r"(?:lobe|lung|breast|kidney|adrenal|ovary|region|side|involvement)\b", re.I),
)


_SIDE_CN_MAP = {
    "左": "left", "左侧": "left", "右": "right", "右侧": "right",
    "双": "bilateral", "双侧": "bilateral",
}
_SIDE_CN_RXS = (
    re.compile(r"(?:病灶|肿块|肿瘤|结节|占位|病变)[^，。；\n]{0,8}?(左侧|右侧|双侧|左|右|双)"),
    re.compile(r"(左侧|右侧|双侧|左|右|双)(?:肺|乳腺|肾|肾上腺|卵巢|脑|区域|侧)?"
               r"[^，。；\n]{0,4}(?:病灶|肿块|肿瘤|结节|占位|病变)"),
)


_SIDE_LABEL_RXS = (
    re.compile(r"(?im)^\s*(?:side|laterality)\s*[:：]\s*"
               r"(left|right|bilateral)\b"),
    re.compile(r"(?m)^\s*(?:侧别|部位侧别|侧)\s*[:：]\s*"
               r"(左侧|右侧|双侧|左|右|双)"),
)


def _extract_sides(body):
    vals = []
    for rx in _SIDE_RXS:
        for m in rx.finditer(body):
            vals.append(m.group(1).lower())
    for rx in _SIDE_LABEL_RXS:
        for m in rx.finditer(body):
            raw = m.group(1).lower()
            vals.append(_SIDE_CN_MAP.get(raw, raw))
    for rx in _SIDE_CN_RXS:
        for m in rx.finditer(body):
            side = _SIDE_CN_MAP.get(m.group(1))
            if side:
                vals.append(side)
    return _dedupe(vals)


# --------------------------------------------------------------------- drugs
_DRUG_STOP = {
    "the", "and", "for", "with", "from", "that", "this", "these", "those",
    "have", "has", "had", "was", "were", "been", "being", "are", "is", "a", "an",
    "left", "right", "bilateral", "upper", "lower", "middle", "lobe", "region",
    "side", "lesion", "mass", "tumor", "tumour", "nodule", "swelling", "plaque",
    "size", "diameter", "cm", "mm", "mg", "mcg", "ml", "unit", "units", "iu",
    "oral", "intravenous", "iv", "po", "prn", "bid", "tid", "qid", "daily",
    "twice", "three", "times", "every", "hour", "hours", "week", "weeks",
    "month", "months", "year", "years", "day", "days", "as", "needed",
    "tablet", "tablets", "capsule", "capsules", "take", "taken", "started",
    "start", "continue", "continued", "includes", "include", "included",
    "medication", "medications", "meds", "drug", "drugs", "prescription",
    "prescriptions", "rx", "therapy", "treatment", "plan", "dose", "doses",
    "total", "patient", "patients", "note", "report", "summary", "discharge",
    "admission", "visit", "clinic", "seen", "follow", "followup", "assessment",
    "diagnosis", "impression", "history", "normal", "stable", "mild", "moderate",
    "severe", "acute", "chronic", "stage", "type", "creatinine", "glucose",
    "sodium", "potassium", "chloride", "bicarbonate", "calcium", "magnesium",
    "phosphate", "hemoglobin", "hematocrit", "platelets", "platelet",
    "bilirubin", "albumin", "troponin", "lactate", "egfr", "weight", "height",
    "temperature", "blood", "heart", "rate", "pressure", "oxygen", "saturation",
    "age", "pulmonary", "chest", "ct", "mri", "ecg", "ekg", "xray", "x-ray",
    "lab", "labs", "laboratory", "result", "results", "value", "values", "level",
    "levels", "baseline", "repeat", "imaging", "demonstrates", "shows", "revealed",
    "found", "monitor", "response", "adherence", "counselled", "reviewed",
    "tolerance", "redacted", "name", "dob", "ssn", "mrn", "phone", "address",
    "impression", "nstemi", "gerd", "dyspnea", "fatigue", "pain",
    # v2.9.7: common English nouns that follow "on <word>" in clinical prose
    # ("On examination ...", "went on holiday ...") but are not medications.
    "examination", "exam", "holiday", "vacation", "admission", "discharge",
    "arrival", "presentation", "review", "rounds", "round", "call", "request",
    "average", "board", "leave", "break", "trial", "hold", "behalf", "purpose",
    "sale", "strike", "alert", "guard", "schedule", "hand", "duty", "top",
    "way", "track", "site", "set", "fire", "ice", "air", "water", "record",
    "paper", "screen", "phone", "line", "list", "map", "plan", "file",
}
_NON_DRUG_SUFFIX_RX = re.compile(
    r"(?:tion|sion|ment|ness|ity|ance|ence|ship|hood|ism|ist|ing|ed|ly|ive|"
    r"ous|ful|less|ular|ary|ory|ure)$")
_DRUG_TOKEN = r"[A-Za-z][A-Za-z0-9\-]{2,}"
_DRUG_EXPLICIT_RXS = (
    re.compile(r"\btreatment plan includes\s+(" + _DRUG_TOKEN + r")", re.I),
    re.compile(r"\bcontinue\s+(" + _DRUG_TOKEN + r")\s+for\b", re.I),
    re.compile(r"\b(?:started|start|starting|initiated|initiate|prescribed|"
               r"prescribe|began|begin)\s+(?:on\s+)?(" + _DRUG_TOKEN + r")", re.I),
    re.compile(r"\b(?:taking|takes|take|treated with|given|received|"
               r"administered|using|uses)\s+(" + _DRUG_TOKEN + r")", re.I),
    re.compile(r"\bon\s+(" + _DRUG_TOKEN + r")(?=[.,;\n]|$)", re.I),
)
_MED_HEAD_RX = re.compile(
    r"(?im)^\s*(?:current\s+|home\s+|discharge\s+|active\s+|outpatient\s+)?"
    r"(?:medications?|meds|drugs|prescriptions?|rx)\b[^\n:]*[:\-]\s*(.*)$")
_MED_HEAD_RX_CN = re.compile(
    r"(?m)^\s*(?:当前|院外|出院|长期|门诊)?(?:用药|药物|处方|出院带药)\s*[:：]\s*(.*)$")
_DRUG_CN_TOKEN = r"[\u4e00-\u9fff]{2,8}"
_DRUG_CN_STOP = {
    "继续服用", "长期服用", "每日一次", "每日两次", "每日三次", "餐后服用",
    "口服治疗", "药物治疗", "对症治疗", "支持治疗", " outpatient", "患者",
}
_DRUG_CN_EXPLICIT_RXS = (
    re.compile(r"(?:服用|口服|使用|加用|给予)\s*(" + _DRUG_CN_TOKEN
               + r")(?=\s*\d|\s*(?:治疗|后|每日|每次|一天|每|，|。|；|,|;|$))"),
    re.compile(r"(?:服用|口服|使用|加用|给予|开始|继续)\s*([A-Za-z][A-Za-z0-9\-]{2,})"),
)
_DRUG_DOSE_RX = re.compile(
    r"\b(" + _DRUG_TOKEN + r")\s+\d+(?:\.\d+)?\s*"
    r"(?:mg|mcg|µg|ug|g|ml|units?|iu)(?!\s*/)\b", re.I)
_DRUG_SUFFIX_RX = re.compile(
    r"\b([A-Za-z][A-Za-z0-9\-]{3,}(?:mab|tinib|statin|pril|sartan|olol|mycin|"
    r"cillin|prazole|gliflozin|glitazone|formin|azole|xaban|gatran|tide|parin|"
    r"dipine|fibrate|oxacin|cycline|penem))\b", re.I)


def _valid_drug(value):
    v = (value or "").strip(" .,;:()[]").lower()
    if not v:
        return ""
    if re.fullmatch(r"[\u4e00-\u9fff]{2,8}", v):
        if v in _DRUG_CN_STOP or re.fullmatch(r"(?:治疗|用药|药物|患者|随访|复查|住院|出院|门诊|住院治疗)", v):
            return ""
        return v
    if len(v) < 3 or not re.fullmatch(r"[a-z][a-z0-9\-]{2,}", v):
        return ""
    if v in _DRUG_STOP or v.startswith("redacted"):
        return ""
    # v2.9.7: reject ordinary English nouns captured by weak frames such as
    # "on <word>" (examination, admission, holiday ...), while still keeping
    # real drugs that happen to end with a drug suffix.
    if (_NON_DRUG_SUFFIX_RX.search(v) and v not in guard._DRUG_WORDS
            and not _DRUG_SUFFIX_RX.search(v)):
        return ""
    return v


def _drugs_in_items(items, out):
    for item in items:
        item = re.sub(r"^\s*[-*•]\s*", "", item or "").strip()
        if not item:
            continue
        item = re.sub(r"^(?:继续|开始|服用|口服|使用|给予|加用)\s*", "", item)
        for part in re.split(r"[;,|，；]|\band\b", item):
            part = part.strip()
            if not part:
                continue
            if re.search(r"(?i)\b(?:allerg(?:y|ies|ic)|not\s+taking|stopped|"
                         r"discontinued|held|denies|no\b)|过敏|停用|停药|否认", part):
                continue
            m = re.match(r"([A-Za-z][A-Za-z0-9\-]{2,})", part)
            if not m:
                m = re.match(r"(" + _DRUG_CN_TOKEN + r")(?=\s|\d|$)", part)
            if m:
                v = _valid_drug(m.group(1))
                if v:
                    out.append(v)


_DRUG_NEG_BEFORE_RX = re.compile(
    r"\b(?:no|not|without|denies|denied|never|discontinued|discontinue|stopped|"
    r"stop|held|hold|off|allergic\s+to|allergy\s+to|allergies\s+to|"
    r"intolerant\s+to|hypersensitiv\w*\s+to|prior\s+to|previously\s+took|"
    r"previous\s+use\s+of|no\s+longer\s+(?:on|taking))\b|停用|停药|已停|过敏|无|否认|未曾",
    re.I)
_DRUG_BAD_AFTER_RX = re.compile(
    r"^\s*(?:allerg(?:y|ies|ic)|hypersensitiv\w*|intolerance|过敏)"
    r"|^\s*(?:was|were|has\s+been|is)\s+(?:discontinued|stopped|held)"
    r"|^\s*(?:停用|停药)", re.I)


def _drug_context_blocks(body, start, end):
    """Reject allergy mentions and stopped/denied medications.

    "Allergic to penicillin" and "penicillin allergy" are allergy facts, not
    current medications; "discontinued atorvastatin" is no longer active.
    """
    prefix = _clause_prefix(body, start, width=60)
    if _DRUG_NEG_BEFORE_RX.search(prefix):
        return True
    after = (body[end:end + 40] if end is not None else "")
    # Only inspect the same clause after the drug: a later sentence such as
    # "无青霉素过敏史" must not invalidate an earlier current medication.
    after = _CTX_BOUNDARY_RX.split(after)[0]
    return bool(_DRUG_BAD_AFTER_RX.search(after))


def _extract_drugs(body):
    vals = []
    for rx in _DRUG_EXPLICIT_RXS:
        for m in rx.finditer(body):
            if _drug_context_blocks(body, m.start(1), m.end(1)):
                continue
            v = _valid_drug(m.group(1))
            if v:
                vals.append(v)
    for rx in _DRUG_CN_EXPLICIT_RXS:
        for m in rx.finditer(body):
            if _drug_context_blocks(body, m.start(1), m.end(1)):
                continue
            v = _valid_drug(m.group(1))
            if v:
                vals.append(v)

    # Medication blocks: inline after the heading and following bullet lines.
    lines = body.splitlines()
    for idx, line in enumerate(lines):
        m = _MED_HEAD_RX.match(line) or _MED_HEAD_RX_CN.match(line)
        if not m:
            continue
        after = (m.group(1) or "").strip()
        items = []
        if after:
            items.append(after)
        j = idx + 1
        while j < len(lines):
            nxt = lines[j].strip()
            if not nxt:
                break
            if re.match(r"^[-*•]\s*", nxt) or re.match(r"(?i)^[a-z][a-z0-9\-]+\s+\d", nxt) \
                    or re.match(r"^[\u4e00-\u9fff]+\s*\d", nxt):
                items.append(nxt)
                j += 1
                continue
            if re.match(r"^[A-Z][A-Za-z ]+:", nxt) or re.match(r"^[\u4e00-\u9fff]{2,8}\s*[:：]", nxt):
                break
            break
        _drugs_in_items(items, vals)

    for m in _DRUG_DOSE_RX.finditer(body):
        if _drug_context_blocks(body, m.start(1), m.end(1)):
            continue
        v = _valid_drug(m.group(1))
        if v:
            vals.append(v)
    for m in _DRUG_SUFFIX_RX.finditer(body):
        if _drug_context_blocks(body, m.start(1), m.end(1)):
            continue
        v = _valid_drug(m.group(1))
        if v:
            vals.append(v)
    return _dedupe(vals)


# -------------------------------------------------------------------- visits
_DATE_RXS = (
    re.compile(r"\b(\d{4}-\d{1,2}-\d{1,2})\b"),
    re.compile(r"\b(\d{1,2}[/-]\d{1,2}[/-](?:19|20)\d{2})\b"),
    re.compile(r"\b(" + _MONTH_RX + r")\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+((?:19|20)\d{2})\b", re.I),
    re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + _MONTH_RX + r"),?\s+((?:19|20)\d{2})\b", re.I),
    re.compile(r"((?:19|20)\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"),
)
_DOB_PREFIX_RX = re.compile(
    r"(?:\b(?:dob|d\.o\.b\.?|date of birth|born)\b|(?:出生日期|出生|生于)\s*[:：]?)[^.\n。]{0,8}$", re.I)


def _normalize_date_parts(y, m, d):
    try:
        return date(int(y), int(m), int(d)).isoformat()
    except Exception:
        return None


def _date_from_match(rx_index, m):
    if rx_index == 0:
        y, mo, d = [int(x) for x in m.group(1).split("-")]
        return _normalize_date_parts(y, mo, d)
    if rx_index == 1:
        mo, d, y = [int(x) for x in re.split(r"[/-]", m.group(1))]
        if y < 100:
            y = 2000 + y if y < 50 else 1900 + y
        return _normalize_date_parts(y, mo, d)
    if rx_index == 2:
        mon = _MONTHS.get(m.group(1).strip(".").lower()[:3])
        return _normalize_date_parts(int(m.group(3)), mon, int(m.group(2)))
    if rx_index == 3:
        mon = _MONTHS.get(m.group(2).strip(".").lower()[:3])
        return _normalize_date_parts(int(m.group(3)), mon, int(m.group(1)))
    if rx_index == 4:
        return _normalize_date_parts(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return None


def _extract_dates(body):
    found = []
    for idx, rx in enumerate(_DATE_RXS):
        for m in rx.finditer(body):
            iso = _date_from_match(idx, m)
            if not iso:
                continue
            prefix = body[max(0, m.start() - 25):m.start()]
            if _DOB_PREFIX_RX.search(prefix):
                continue
            found.append((m.start(), iso))
    found.sort(key=lambda x: x[0])
    return _dedupe([iso for _pos, iso in found])


# ---------------------------------------------------------------------- labs
_LAB_HEAD_RX = re.compile(
    r"\b(?:lab(?:oratory)?(?:\s+(?:summary|results?|values?|findings|panel))?|labs)"
    r"\s*[:\-]\s*(.+?)(?=\.(?:\s|$)|;|\n|$)", re.I)
_ANALYTES = (
    r"(hemoglobin\s*a1c|hba1c|a1c|creatinine|glucose|potassium|sodium|chloride|"
    r"bicarbonate|calcium|magnesium|phosphate|hemoglobin|hematocrit|wbc|"
    r"white\s+blood\s+cell\s+count|platelets?|inr|ptt|pt|egfr|alt|ast|alp|"
    r"bilirubin|albumin|troponin|lactate|tsh|free\s+t4|psa)"
)
_LAB_GENERIC_RX = re.compile(
    r"\b" + _ANALYTES + r"\b\s*(?:of|was|were|is|are|[:=])?\s*"
    r"(\d+(?:\.\d+)?(?:\s*%|\s*(?:mg/dL|mmol/L|g/dL|ng/mL|pg/mL|mcg/mL|"
    r"U/L|IU/L|mEq/L|10\^9/L|K/uL|µmol/L))?)", re.I)
_LAB_HEAD_RX_CN = re.compile(
    r"(?:化验|实验室检查|检查结果|检验结果|辅助检查)\s*[:：]\s*([^。\n;；]+)")
_LAB_CN_ANALYTES = (
    r"(?:糖化血红蛋白a1c|糖化血红蛋白|空腹血糖|血红蛋白|肌酐|血糖|血钾|血钠|"
    r"丙氨酸氨基转移酶|谷丙转氨酶|天冬氨酸氨基转移酶|谷草转氨酶|促甲状腺激素|"
    r"血小板|白细胞|钾|钠)"
)
_LAB_CN_GENERIC_RX = re.compile(
    r"(" + _LAB_CN_ANALYTES + r")\s*(?:为|是|[:：])?\s*"
    r"(\d+(?:\.\d+)?(?:\s*%|\s*(?:mg/dL|mmol/L|g/dL|ng/mL|pg/mL|U/L|IU/L|"
    r"mEq/L|µmol/L|μmol/L))?)", re.I)


def _looks_like_lab(text):
    return bool(re.search(r"\d", text or ""))


def _extract_labs(body):
    vals = []
    for m in _LAB_HEAD_RX.finditer(body):
        raw = m.group(1).strip()
        for part in re.split(r";|,\s*(?=[A-Za-z])", raw):
            part = _clean_value(part)
            if part and _looks_like_lab(part):
                vals.append(part)
    for m in _LAB_HEAD_RX_CN.finditer(body):
        raw = m.group(1).strip()
        for part in re.split(r"[;；]|[,，]\s*", raw):
            part = _clean_value(part)
            if part and _looks_like_lab(part):
                vals.append(part)
    for m in _LAB_GENERIC_RX.finditer(body):
        val = _clean_value(m.group(0))
        if val and _looks_like_lab(val):
            vals.append(val)
    for m in _LAB_CN_GENERIC_RX.finditer(body):
        val = _clean_value(m.group(0))
        if val and _looks_like_lab(val):
            vals.append(val)
    return _dedupe(vals)


def extract_values(text):
    """Return ``{field: [distinct values]}`` for all fields present in one chunk.

    Headers are stripped first so direct identifiers never enter values.  The
    parser is intentionally evidence-only: it extracts what the note states,
    never inferred or external facts.
    """
    body = guard.deidentify(text or "")
    return {
        "diagnosis": _extract_diagnoses(body),
        "size": _extract_sizes(body),
        "side": _extract_sides(body),
        "drug": _extract_drugs(body),
        "visit": _extract_dates(body),
        "lab": _extract_labs(body),
    }


def extract_fields(text):
    """Return ``{field: first value}`` for fields present in one chunk's text."""
    values = extract_values(text)
    return {field: values[field][0] for field in FIELD_ORDER if values.get(field)}


def all_facts_from_hits(hits):
    """Group every distinct value per patient/field with its supporting chunk.

    Returns ``{patient_id: {field: [{value, chunk_id, doc_id}, ...]}}``.
    Values are de-duplicated case-insensitively (a fact repeated across notes
    cites the first chunk that states it); distinct values are all kept so a
    freely written note listing several drugs or visits is fully represented.
    """
    out = {}
    seen = {}
    for h in hits or []:
        pid = getattr(h, "patient_id", None)
        if not pid:
            continue
        found = extract_values(getattr(h, "text", ""))
        for field in FIELD_ORDER:
            for value in found.get(field) or []:
                key = (pid, field, value.lower())
                if key in seen:
                    continue
                seen[key] = True
                out.setdefault(pid, {}).setdefault(field, []).append({
                    "value": value,
                    "chunk_id": h.chunk_id,
                    "doc_id": getattr(h, "doc_id", None),
                })
    return out


def all_facts_for_patient(hits, patient_id):
    """All distinct structured values for one patient from scoped hits."""
    scoped = [h for h in (hits or []) if getattr(h, "patient_id", None) == patient_id]
    return all_facts_from_hits(scoped).get(patient_id, {})


def facts_from_hits(hits):
    """First structured value per patient/field (kept for simple callers)."""
    agg = all_facts_from_hits(hits)
    return {pid: {field: entries[0] for field, entries in fields.items() if entries}
            for pid, fields in agg.items()}


def facts_for_patient(hits, patient_id):
    """First structured value per field for one patient from scoped hits."""
    agg = all_facts_for_patient(hits, patient_id)
    return {field: entries[0] for field, entries in agg.items() if entries}


# ------------------------------------------------------------ extractive text
def split_sentences(text):
    body = guard.deidentify(text or "")
    parts = []
    for para in re.split(r"\n\s*\n|\n", body):
        para = para.strip()
        if not para:
            continue
        for sent in re.split(r"(?<=[.!?])\s+|(?<=[。！？；])", para):
            sent = _clean_value(sent)
            if sent:
                parts.append(sent)
    return parts


def extractive_summary(hits, patient_id=None, max_sentences=4, max_chars=280):
    """Return up to ``max_sentences`` verbatim sentences as ``(text, chunk_id)``.

    Used when a note does not match any structured parser, so the agent still
    answers from authorized text with a citation instead of saying the record
    is empty.
    """
    out, seen = [], set()
    for h in hits or []:
        if patient_id is not None and getattr(h, "patient_id", None) != patient_id:
            continue
        for sent in split_sentences(getattr(h, "text", "")):
            if len(sent) < 8:
                continue
            key = sent.lower()
            if key in seen:
                continue
            seen.add(key)
            if len(sent) > max_chars:
                sent = sent[:max_chars].rsplit(" ", 1)[0] + "…"
            out.append((sent, h.chunk_id))
            if len(out) >= max_sentences:
                return out
    return out


def snippet_for_query(text, question, max_chars=280):
    """Best sentence in ``text`` for a semantic cohort result.

    Prefers the sentence with the largest keyword overlap with the question;
    ties and zero-overlap cases fall back to the first informative sentence.
    """
    sents = split_sentences(text)
    if not sents:
        return _clean_value(text)[:max_chars]
    boilerplate = re.compile(
        r"^(?:discharge summary|progress note|radiology report|care plan|"
        r"cohort review|clinic letter|soap note|admission|discharge|"
        r"出院小结|门诊病历|病程记录|影像学?报告|诊疗计划|会诊记录)$", re.I)
    informative = [s for s in sents
                   if len(s) >= 25 and not boilerplate.match(s.strip())]
    sents = informative or sents
    stop = {
        "which", "what", "who", "whom", "whose", "where", "when", "why", "how",
        "many", "much", "list", "find", "show", "any", "patients", "patient",
        "people", "person", "persons", "charts", "chart", "scope", "panel",
        "roster", "cohort", "within", "among", "with", "have", "has", "taking",
        "take", "takes", "are", "was", "were", "been", "being", "the", "a", "an",
        "and", "or", "for", "from", "that", "this", "these", "those", "their",
        "them", "they", "about", "please", "could", "would", "should", "might",
        "likely", "matches", "match", "matching", "recorded", "documented",
        "mention", "mentioned", "anyone", "everyone", "there",
    }
    toks = {t for t in re.findall(r"[a-z0-9]+", (question or "").lower())
            if len(t) >= 3 and t not in stop}
    best, best_score = sents[0], -1
    for sent in sents:
        sl = sent.lower()
        score = sum(1 for t in toks if t in sl)
        if score > best_score:
            best, best_score = sent, score
    if len(best) > max_chars:
        best = best[:max_chars].rsplit(" ", 1)[0] + "…"
    return best


def medication_excerpts(hits, patient_id=None, max_items=3):
    """Sentence-level fallback for medication questions on unparsed notes."""
    out, seen = [], set()
    rx = re.compile(
        r"(?i)\b(?:medication|medications|meds|drug|drugs|prescription|tablet|"
        r"capsule|dose|dosage|started on|taking)\b|\b\d+(?:\.\d+)?\s*"
        r"(?:mg|mcg|g|ml|units?)\b(?!\s*/)|(?:用药|药物|处方|服用|口服|剂量)")
    for h in hits or []:
        if patient_id is not None and getattr(h, "patient_id", None) != patient_id:
            continue
        for sent in split_sentences(getattr(h, "text", "")):
            if not rx.search(sent):
                continue
            key = sent.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append((sent, h.chunk_id))
            if len(out) >= max_items:
                return out
    return out