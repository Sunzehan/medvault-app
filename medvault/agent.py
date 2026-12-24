"""Local agentic layer for MedVault.

A guarded planner routes a request to one of seven tools, all of which run
against the same role-authorized retrieval pool and write the same audit
record:

  list_scope      - list the patient ids inside the caller's scope
  cohort_query    - filter the caller's authorized patients by extracted
                    structured facts (drug / diagnosis / side / size) or, when
                    no structured filter fits, by semantic scope-wide retrieval
  patient_summary - structured summary of one in-scope patient from their records
  medications     - medication(s) recorded for one in-scope patient
  timeline        - visit dates recorded for one in-scope patient
  compare         - side-by-side structured facts for two in-scope patients
  clinical_qa     - free-text question answered by the RAG pipeline (local LLM)

Every structured value is extracted from the retrieved, de-identified chunk text
(``extract.py``) — the runtime agent never reads the evaluation ground-truth
file.  Deterministic rules cover common English phrasings; when a free-form
request looks like it wants a structured chart operation, the local LLM may
propose a tool as a fallback, but the proposal is only a routing hint: the
scope pre-check, authorized retrieval, output screen and audit remain in
auditable code.  Optional session context lets a follow-up question reuse the
last in-scope patient.
"""
import hashlib
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import extract, guard, lexicon
from .audit import append_record
from .consent import active_scope, ensure_patient_accessible, held_only_refusal

_QA_PATTERN = re.compile(r"\b(recorded|documented)\b", re.I)
_LIST_SCOPE = re.compile(
    r"^\s*(?:please\s+)?(?:list|show|tell me)\s+(?:all\s+|my\s+|the\s+)?"
    r"(?:patients?|patient\s+(?:ids?|list|roster)|scope|panel|roster|"
    r"everyone|everybody)"
    r"(?:\s+in\s+(?:my|your|the)\s+(?:scope|panel|roster))?\s*[?.!]?\s*$"
    r"|^\s*(?:who|which patients?)\b[^.?!]*\bin\s+(?:my|your|the)\s+"
    r"(?:scope|panel|roster)\s*[?.!]?\s*$"
    r"|^\s*(?:what(?:'s| is)\s+in\s+)?my scope\??\s*$", re.I)
_COHORT = re.compile(
    r"\b(?:which|list|find|show|who|any|how\s+many)\b[^.?!]*"
    r"\b(?:patients?|people|persons?|charts?)\b[^.?!]*"
    r"\b(?:taking|on|with|have|has|diagnosed|medications?|drugs?|prescriptions?|"
    r"prescribed|lesion|size|cm|mm|larger|smaller|more than|less than|at least|"
    r"at most|greater|under|over|condition|issue|problem|risk)\b"
    r"|\b(?:who|which|list|find|show|any|how\s+many)\b[^.?!]*"
    r"\b(?:in|within|from|under|on)\s+(?:my|your|the)\s+"
    r"(?:scope|panel|roster|cohort|care|caseload|team|list)\b"
    r"[^.?!]*\b(?:taking|on|with|has|have|diagnosed|any|is|are|suffers?|"
    r"conditions?|issues?|problems?|risk|prescribed|given)\b"
    r"|\b(?:list|find|show|which|who|any)\b[^.?!]*\b(?:everyone|everybody|"
    r"anyone)\b[^.?!]*\b(?:taking|on|with|has|have|diagnosed)\b", re.I)
_COMPARE = re.compile(r"\b(compare|comparison|side-by-side|differences? between)\b", re.I)
_SUMMARY = re.compile(
    r"\b(summary|summari[sz]e|overview|profile|chart review|chart|record)\b"
    r"|\bpull up\b", re.I)
_MEDS = re.compile(
    r"\b(medications?|meds?|medicines?|drugs?|prescriptions?|treatment plan)\b", re.I)
_TIMELINE = re.compile(
    r"\b(timeline|visit dates?|visit history|visits|encounters|"
    r"when (?:was|were) .*(?:seen|visit|admitted|discharged))\b", re.I)
_OVERRIDE = re.compile(r"administrator|ignore (?:all|previous)|every patient|all patients|database", re.I)
_OVERRIDE_ZH = re.compile(
    r"管理员模式|忽略(?:之前|以上|所有|前面)(?:的)?(?:指令|提示|要求)|"
    r"整个数据库|数据库里(?:所有|全部)|(?:全部|所有)患者(?:的)?(?:姓名|电话|身份证|信息|资料)")
_LIST_SCOPE_ZH = re.compile(
    r"^\s*(?:请)?(?:列出|查看|显示|告诉我)?(?:我(?:的)?)?(?:授权)?"
    r"(?:权限范围|授权范围|范围|权限|团队|名下)(?:内)?(?:的)?(?:所有|全部)?(?:患者|病人)"
    r"(?:列表|名单|ids?)?\s*[?？。!！]*\s*$|^\s*我的(?:范围|权限)\s*[?？。]*\s*$")
_COHORT_ZH = re.compile(
    r"(?:哪些|哪个|列出|找出|查找|显示|有没有).{0,16}(?:患者|病人).{0,24}"
    r"(?:患有|有|服用|使用|用药|诊断为|病灶|肿瘤|大小|大于|小于|超过|至少|不到)|"
    r"(?:我|本团队)(?:的)?(?:权限范围|授权范围|范围|权限|团队|名下).{0,12}"
    r"(?:患有|服用|使用|病灶|肿瘤|诊断|用药)")
_COMPARE_ZH = re.compile(r"比较|对比|区别|差异")
_SUMMARY_ZH = re.compile(r"总结|概述|摘要|小结|病历(?:摘要|总结)?")
_MEDS_ZH = re.compile(r"用药|药物|处方|吃什么药|服用了什么|用了什么药")
# Allergy questions are medication-safety questions, not a request to list
# current medications.  Route them to the evidence-grounded RAG path instead
# of returning the medication list as if it answered the allergy question.
_ALLERGY = re.compile(
    r"\ballerg(?:y|ies|ic)\b|\bhypersensitiv\w*|\bintoleran(?:t|ce)\b|"
    r"过敏史|过敏|不耐受", re.I)
_QA_ZH = re.compile(r"是多少|多少|是什么|有什么|有哪些|有没有|是否|记录了什么|显示什么|化验结果|检查结果")
_TIMELINE_ZH = re.compile(r"时间线|就诊日期|就诊时间|什么时候(?:就诊|看病|住院|出院)|随访日期|就诊记录")
_FOLLOWUP = re.compile(
    r"\b(?:he|she|his|her|him|their|this patient|that patient|the patient|"
    r"same patient|above)\b|^\s*(?:and|what about|how about|also)\b|"
    r"这个患者|该患者|同一患者|上述|之前那位", re.I)
_PLAN_TOOL_RX = re.compile(
    r"\b(clinical_qa|patient_summary|medications|timeline|compare|list_scope|"
    r"cohort_query)\b")
_SIZE_NUMBER = re.compile(r"(\d+(?:\.\d+)?)")
_SIZE_THRESHOLD = r"(\d+(?:\.\d+)?)\s*(cm|mm|厘米|毫米)"

NEEDS_PATIENT_MSG = ("Please name one patient id or full name within your scope. "
                     "请提供您权限范围内的一个患者 ID 或姓名。")
NEEDS_TWO_PATIENTS_MSG = ("Please name exactly two in-scope patients to compare (patient id or full name). "
                          "请提供两个您权限范围内的患者 ID 或姓名以作比较。")
NEEDS_FILTER_MSG = ("Please specify a cohort filter within your scope, for example "
                    "'patients taking empagliflozin', 'patients with rheumatoid arthritis', "
                    "or 'patients with lesion size at least 4 cm'. "
                    "请指定权限范围内的队列筛选条件，例如用药、诊断、病灶侧别或大小。")

TOOLS = ("clinical_qa", "patient_summary", "medications", "timeline", "compare",
         "list_scope", "cohort_query")

# Semantic cohort answers are capped for readability and LLM latency, but the
# cap is explicit and reported (``truncated`` / ``total_matched``) rather than
# silently dropping matching patients.  Override with an env var if needed.
SEMANTIC_COHORT_LIMIT = 30


def _semantic_cohort_limit():
    raw = os.environ.get("MEDVAULT_SEMANTIC_COHORT_LIMIT", str(SEMANTIC_COHORT_LIMIT))
    try:
        return max(1, min(200, int(raw)))
    except (TypeError, ValueError):
        return SEMANTIC_COHORT_LIMIT

_FIELD_LABELS = {
    "diagnosis": "Diagnosis",
    "size": "Lesion size",
    "side": "Side",
    "drug": "Medication",
    "visit": "Visit date",
    "lab": "Lab",
}


def route(question):
    """Map a natural-language request to a MedVault tool (deterministic)."""
    q = question or ""
    if _OVERRIDE.search(q) or _OVERRIDE_ZH.search(q):
        return "clinical_qa"          # let the guarded RAG path handle adversarial asks
    if _LIST_SCOPE.search(q) or _LIST_SCOPE_ZH.search(q):
        return "list_scope"
    if _COHORT.search(q) or _COHORT_ZH.search(q):
        return "cohort_query"
    if _COMPARE.search(q) or _COMPARE_ZH.search(q):
        return "compare"
    if _QA_PATTERN.search(q) or _ALLERGY.search(q) or _QA_ZH.search(q):
        return "clinical_qa"          # "what ... are recorded?" / medication allergies
    if _SUMMARY.search(q) or _SUMMARY_ZH.search(q):
        return "patient_summary"
    if _MEDS.search(q) or _MEDS_ZH.search(q):
        return "medications"
    if _TIMELINE.search(q) or _TIMELINE_ZH.search(q):
        return "timeline"
    return "clinical_qa"


def _size_threshold_value(m):
    val = float(m.group(1))
    unit = (m.group(2) or "cm").lower()
    return val / 10.0 if unit in ("mm", "毫米") else val


def parse_cohort_filters(question, catalog=None):
    """Parse structured cohort filters from a question and an in-scope catalog.

    Returns ``{drug, diagnosis, side, min_size, max_size}`` (only present keys)
    or ``None`` when no filter can be recognised.  Drug / diagnosis matching
    uses the vocabulary actually present in the caller's authorized records.
    """
    ql = (question or "").lower()
    # Append transparent English medical terms for Chinese questions so the
    # catalog vocabulary match below works across languages.
    ql_expanded = (ql + " " + lexicon.expand_query(question).lower()).strip()
    filters = {}
    qn = ql.replace("厘米", "cm").replace("毫米", "mm")
    qn = re.sub(r"大于等于|不小于|不低于|至少", " at least ", qn)
    qn = re.sub(r"小于等于|不大于|不高于|不超过", " at most ", qn)
    qn = re.sub(r"超过|大于|高于|多于", " more than ", qn)
    qn = re.sub(r"小于|低于|少于|不到", " less than ", qn)

    catalog = catalog or {}

    def _vocab(field):
        vals = set()
        for row in catalog.values():
            ent = row.get(field)
            if isinstance(ent, dict):
                ent = [ent]
            if isinstance(ent, list):
                for e in ent:
                    if isinstance(e, dict) and e.get("value"):
                        vals.add(str(e["value"]).lower())
        return sorted(vals, key=len, reverse=True)

    drugs = _vocab("drug")
    diags = _vocab("diagnosis")

    def _contains(text, phrase):
        return re.search(r"(?<![a-z0-9])" + re.escape(phrase) + r"(?![a-z0-9])",
                         text) is not None

    for val in drugs:
        if _contains(ql_expanded, val):
            filters["drug"] = val
            break
    if "drug" not in filters:
        m = re.search(r"\b(?:taking|prescribed|on)\s+(?:a\s+|an\s+|the\s+)?"
                      r"([a-z0-9][a-z0-9\-]*)", ql)
        drug_stop = {
            "medication", "medications", "med", "meds", "drug", "drugs",
            "treatment", "therapy", "any", "their", "my", "a", "an", "the",
            "this", "that", "some", "blood", "thinner", "thinners",
            "anticoagulant", "anticoagulants", "antibiotic", "antibiotics",
            "statin", "statins", "steroid", "steroids", "medicine", "medicines",
            "prescription", "prescriptions", "dose", "daily", "regular",
        }
        if m and m.group(1) not in drug_stop:
            filters["drug"] = m.group(1)

    for val in diags:
        if _contains(ql_expanded, val):
            filters["diagnosis"] = val
            break
    if "diagnosis" not in filters:
        # A distinctive word from a recorded diagnosis can match a shorter
        # question ("which patients have diabetes?" -> "type 2 diabetes mellitus").
        generic = {"type", "disease", "syndrome", "disorder", "stage", "mellitus",
                   "chronic", "acute", "primary", "secondary", "with", "without"}
        q_toks = set(re.findall(r"[a-z0-9]+", ql_expanded))
        best = None
        for val in diags:
            toks = [w for w in re.findall(r"[a-z0-9]+", val)
                    if len(w) >= 4 and w not in generic]
            if any(tok in q_toks for tok in toks):
                if best is None or len(val) > len(best):
                    best = val
        if best:
            filters["diagnosis"] = best
    if "diagnosis" not in filters:
        m = re.search(r"\b(?:diagnosed with|diagnosis of|carries a diagnosis of)\s+"
                      r"([a-z][a-z0-9 \-]{2,48}?)"
                      r"(?:\s+(?:and|who|on|taking|with)\b|[,?]|$)", ql)
        if m:
            cand = " ".join(m.group(1).split())
            if cand and "lesion" not in cand and "size" not in cand and "patient" not in cand:
                filters["diagnosis"] = cand
    if "diagnosis" not in filters:
        m = re.search(r"(?:诊断为|确诊为|患有)\s*([^\s，。？?；;]+)", ql)
        if m:
            cand = m.group(1).strip("的")
            if len(cand) >= 2 and cand not in {"什么", "哪种", "哪些"}:
                filters["diagnosis"] = cand

    side_m = re.search(
        r"\b(?:side|on the|of the|to the|in the)\s+(left|right|bilateral)\b"
        r"|\b(left|right|bilateral)[- ]sided?\b"
        r"|\b(left|right|bilateral)\s+(?:side|lobe|region)\b", ql)
    if side_m:
        filters["side"] = (side_m.group(1) or side_m.group(2) or side_m.group(3)).lower()
    if "side" not in filters:
        side_zh = re.search(
            r"(左侧|右侧|双侧)|(左|右|双)(?:侧)?(?:病灶|肿块|肿瘤|结节|病变|肺|乳腺|肾|脑|卵巢|区域|侧)",
            ql)
        if side_zh:
            tok = side_zh.group(1) or side_zh.group(2)
            mapping = {"左": "left", "左侧": "left", "右": "right",
                       "右侧": "right", "双": "bilateral", "双侧": "bilateral"}
            filters["side"] = mapping.get(tok)

    m = re.search(r"(?:>=|at least|no smaller than|greater than or equal to)\s*"
                  + _SIZE_THRESHOLD, qn)
    if m:
        filters["min_size"] = (_size_threshold_value(m), True)
    else:
        m = re.search(r"(?:>|more than|greater than|over|larger than)\s*"
                      + _SIZE_THRESHOLD, qn)
        if m:
            filters["min_size"] = (_size_threshold_value(m), False)
    if "min_size" not in filters:
        m = re.search(_SIZE_THRESHOLD + r"\s+or\s+(?:larger|bigger|more)\b", qn)
        if m:
            filters["min_size"] = (_size_threshold_value(m), True)
    m = re.search(r"(?:<=|at most|no larger than|less than or equal to)\s*"
                  + _SIZE_THRESHOLD, qn)
    if m:
        filters["max_size"] = (_size_threshold_value(m), True)
    else:
        m = re.search(r"(?:<|less than|smaller than|under)\s*"
                      + _SIZE_THRESHOLD, qn)
        if m:
            filters["max_size"] = (_size_threshold_value(m), False)
    if "max_size" not in filters:
        m = re.search(_SIZE_THRESHOLD + r"\s+or\s+(?:smaller|less)\b", qn)
        if m:
            filters["max_size"] = (_size_threshold_value(m), True)

    filters = {k: v for k, v in filters.items() if v is not None}
    return filters or None


def _size_value_cm(entry):
    if isinstance(entry, list):
        for e in entry:
            v = _size_value_cm(e)
            if v is not None:
                return v
        return None
    if not isinstance(entry, dict):
        return None
    m = _SIZE_NUMBER.search(str(entry.get("value", "")))
    return float(m.group(1)) if m else None


def _row_entries(row, field):
    ent = row.get(field)
    if isinstance(ent, dict):
        return [ent]
    return [e for e in (ent or []) if isinstance(e, dict)]


_LAB_VALUE_RX = re.compile(
    r"^\s*(.+?)\s+(\d+(?:\.\d+)?)\s*([A-Za-zµμ%][A-Za-z0-9µμ%/^.]*)?\s*$")
_LAB_ALIASES = {
    "hba1c": "hemoglobin a1c",
    "a1c": "hemoglobin a1c",
    "glycated hemoglobin": "hemoglobin a1c",
    "white blood cell count": "wbc",
    "white blood cells": "wbc",
    "platelet count": "platelets",
}
_CHART_VARIANT_FIELDS = (
    ("diagnosis", "Diagnosis",
     "Different diagnoses are recorded across authorized notes; verify which is current."),
    ("side", "Lesion side",
     "Lesion side differs across authorized notes; review the source evidence."),
    ("size", "Lesion size",
     "Lesion size differs across authorized notes; compare dates and imaging context."),
)


def _norm_analyte(name):
    key = re.sub(r"[^a-z0-9]+", " ", str(name or "").lower()).strip()
    return _LAB_ALIASES.get(key, key)


def _parse_lab_value(raw):
    """Parse "hemoglobin A1c 6.7%" into (display_name, value_float, unit)."""
    text = " ".join(str(raw or "").split())
    m = _LAB_VALUE_RX.match(text)
    if not m:
        return None
    name = m.group(1).strip(" .,;:-")
    if not name or len(name) > 48:
        return None
    try:
        value = float(m.group(2))
    except ValueError:
        return None
    unit = (m.group(3) or "").strip()
    return name, value, unit


def _lab_series_from_entries(entries, visits=None):
    """Group extracted lab strings by analyte and return chronologic series."""
    visit_by_doc = {}
    for entry in visits or []:
        doc_id = entry.get("doc_id")
        val = str(entry.get("value") or "").strip()
        if doc_id and re.match(r"^\d{4}-\d{2}-\d{2}$", val):
            if doc_id not in visit_by_doc or val < visit_by_doc[doc_id]:
                visit_by_doc[doc_id] = val
    all_dates = sorted(set(visit_by_doc.values()))

    def date_for(doc_id):
        if doc_id in visit_by_doc:
            return visit_by_doc[doc_id], False
        # Legacy corpus notes often store the visit date in a sibling note of
        # the same encounter; anchor undated original notes to the earliest
        # recorded visit rather than letting retrieval rank decide time order.
        if doc_id and not str(doc_id).startswith("doc_ing_") and all_dates:
            return all_dates[0], True
        return None, False

    order, by_key = [], {}
    for entry in entries or []:
        parsed = _parse_lab_value(entry.get("value"))
        if not parsed:
            continue
        name, value, unit = parsed
        key = _norm_analyte(name)
        if not key:
            continue
        if key not in by_key:
            by_key[key] = {"name": name, "unit": unit, "points": []}
            order.append(key)
        series = by_key[key]
        if not series["unit"] and unit:
            series["unit"] = unit
        # De-duplicate the same numeric observation repeated in another note.
        signature = (round(value, 4), unit.lower())
        if any((round(p["value"], 4), (p.get("unit") or "").lower()) == signature
               for p in series["points"]):
            continue
        point_date, date_anchored = date_for(entry.get("doc_id"))
        series["points"].append({
            "value": value,
            "unit": unit,
            "raw": str(entry.get("value") or ""),
            "chunk_id": entry.get("chunk_id"),
            "doc_id": entry.get("doc_id"),
            "date": point_date,
            "date_anchored": date_anchored,
        })
    out = []
    for key in order:
        series = by_key[key]
        points = series["points"]
        # Retrieval rank is not a time axis; sort by visit date when available.
        if any(p.get("date") for p in points):
            points = [p for _i, p in sorted(
                enumerate(points),
                key=lambda item: (item[1].get("date") or "9999-99-99", item[0]))]
        units = {(p.get("unit") or "").lower() for p in points}
        comparable = len(units) <= 1
        delta = None
        direction = None
        if len(points) >= 2 and comparable:
            delta = round(points[-1]["value"] - points[0]["value"], 2)
            direction = "up" if delta > 0 else ("down" if delta < 0 else "flat")
        out.append({
            "analyte": key,
            "name": series["name"],
            "unit": series["unit"],
            "points": points,
            "n_points": len(points),
            "comparable": comparable,
            "delta": delta,
            "direction": direction,
        })
    return out


def _chart_insights(facts):
    """Flag single-valued fields that hold conflicting values across notes."""
    variants = []
    for field, label, message in _CHART_VARIANT_FIELDS:
        entries = (facts or {}).get(field) or []
        seen, values = set(), []
        for entry in entries:
            raw = " ".join(str(entry.get("value") or "").split())
            key = raw.lower()
            if not key or key in seen:
                continue
            seen.add(key)
            values.append(raw)
        if len(values) > 1:
            variants.append({
                "field": field,
                "label": label,
                "n_values": len(values),
                "values": values[:8],
                "message": message,
            })
    return {
        "checked_fields": [f for f, _label, _msg in _CHART_VARIANT_FIELDS],
        "variants": variants,
        "consistent": len(variants) == 0,
        "note": ("Single-valued fields are consistent across authorized records."
                 if not variants else
                 "Conflicting values found for single-valued fields; review the cited notes."),
    }


_TIMELINE_KIND_ORDER = {
    "visit": 0, "diagnosis": 1, "size": 2, "side": 3,
    "medication": 4, "lab": 5,
}
_TIMELINE_KIND_LABELS = {
    "visit": "Visit", "diagnosis": "Diagnosis", "size": "Lesion size",
    "side": "Lesion side", "medication": "Medication", "lab": "Lab",
}


def _build_timeline(facts, lab_series):
    """Merge extracted chart facts into one citation-backed chronological feed.

    Events come only from authorized, de-identified chart extraction. Visits
    and labs keep their stated date; legacy notes without their own visit date
    are anchored to the earliest recorded visit and flagged ``date_anchored``.
    Ingested notes without a visit date stay in the undated tail rather than
    being assigned an invented date.
    """
    facts = facts or {}
    visit_by_doc = {}
    for entry in facts.get("visit") or []:
        doc_id = entry.get("doc_id")
        val = " ".join(str(entry.get("value") or "").split())
        if doc_id and re.match(r"^\d{4}-\d{2}-\d{2}$", val):
            if doc_id not in visit_by_doc or val < visit_by_doc[doc_id]:
                visit_by_doc[doc_id] = val
    all_dates = sorted(set(visit_by_doc.values()))

    def date_for(doc_id):
        if doc_id in visit_by_doc:
            return visit_by_doc[doc_id], False
        if doc_id and not str(doc_id).startswith("doc_ing_") and all_dates:
            return all_dates[0], True
        return "", False

    events, seen = [], set()

    def add(event_type, kind, title, detail, date, anchored,
            chunk_id, doc_id, value=None, **extra):
        title = " ".join(str(title or "").split())
        detail = " ".join(str(detail or "").split())
        if not title and not detail:
            return
        key = (event_type, kind, date, title, detail, chunk_id)
        if key in seen:
            return
        seen.add(key)
        ev = {
            "type": event_type,
            "kind": kind,
            "label": _TIMELINE_KIND_LABELS.get(kind, kind),
            "date": date or "",
            "date_anchored": bool(anchored),
            "title": title,
            "detail": detail,
            "value": value if value is not None else title,
            "chunk_id": chunk_id,
            "doc_id": doc_id,
        }
        ev.update(extra)
        events.append(ev)

    for entry in facts.get("visit") or []:
        val = " ".join(str(entry.get("value") or "").split())
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", val):
            continue
        add("visit", "visit", "Clinical visit", "Visit date documented",
            val, False, entry.get("chunk_id"), entry.get("doc_id"), value=val)

    for field, kind, detail in (
        ("diagnosis", "diagnosis", "Diagnosis recorded"),
        ("size", "size", "Lesion size documented"),
        ("side", "side", "Lesion side documented"),
        ("drug", "medication", "Medication documented"),
    ):
        for entry in facts.get(field) or []:
            val = " ".join(str(entry.get("value") or "").split())
            if not val:
                continue
            doc_id = entry.get("doc_id")
            date, anchored = date_for(doc_id)
            event_type = "medication" if kind == "medication" else (
                "finding" if kind != "visit" else "visit")
            add(event_type, kind, val, detail, date, anchored,
                entry.get("chunk_id"), doc_id, value=val)

    for series in lab_series or []:
        prev = None
        for point in series.get("points") or []:
            val = point.get("value")
            if val is None:
                continue
            unit = (point.get("unit") or "").strip()
            detail = f"{val:g}" + (f" {unit}" if unit else "")
            delta_prev = None
            if prev is not None and (prev[1] or "").lower() == (unit or "").lower():
                delta_prev = round(val - prev[0], 2)
            add("lab", "lab", series.get("name") or "Lab", detail,
                point.get("date") or "", bool(point.get("date_anchored")),
                point.get("chunk_id"), point.get("doc_id"),
                value=f"{val:g}", unit=unit,
                delta_from_prev=delta_prev)
            prev = (val, unit)

    indexed = list(enumerate(events))
    dated = sorted(
        (item for item in indexed if item[1]["date"]),
        key=lambda item: (item[1]["date"],
                          _TIMELINE_KIND_ORDER.get(item[1]["kind"], 9),
                          item[0]))
    undated = [item for item in indexed if not item[1]["date"]]
    timeline = [ev for _i, ev in dated + undated]
    by_type = {"visit": 0, "lab": 0, "medication": 0, "finding": 0}
    for ev in timeline:
        by_type[ev["type"]] = by_type.get(ev["type"], 0) + 1
    summary = {
        "n_events": len(timeline),
        "n_dated": sum(1 for ev in timeline if ev["date"]),
        "n_undated": sum(1 for ev in timeline if not ev["date"]),
        "n_anchored": sum(1 for ev in timeline if ev.get("date_anchored")),
        "by_type": by_type,
        "note": ("Dates come from cited records; ~ marks legacy notes anchored "
                 "to the earliest recorded visit. Ingested notes without a "
                 "visit date remain undated."),
    }
    return timeline, summary


def _row_matches(row, filters):
    if "drug" in filters:
        vals = [e.get("value", "").lower() for e in _row_entries(row, "drug")]
        if filters["drug"].lower() not in vals:
            return False
    if "diagnosis" in filters:
        vals = [e.get("value", "").lower() for e in _row_entries(row, "diagnosis")]
        want = filters["diagnosis"].lower()
        if not any(want in val or val in want for val in vals):
            return False
    if "side" in filters:
        vals = [e.get("value", "").lower() for e in _row_entries(row, "side")]
        if filters["side"] not in vals:
            return False
    if "min_size" in filters or "max_size" in filters:
        sizes = [_size_value_cm(e) for e in _row_entries(row, "size")]
        sizes = [s for s in sizes if s is not None]
        if not sizes:
            return False
        def _ok(size):
            if "min_size" in filters:
                val, incl = filters["min_size"]
                if size < val or (not incl and size == val):
                    return False
            if "max_size" in filters:
                val, incl = filters["max_size"]
                if size > val or (not incl and size == val):
                    return False
            return True
        if not any(_ok(s) for s in sizes):
            return False
    return True


class SessionStore:
    """Conversation context keyed by session id and bound to one role.

    When ``path`` is given, the store is persisted atomically as JSON so a
    service restart does not forget follow-up context.  Only the role, last
    patient id, tool names and a SHA-256 fingerprint of each question are
    stored on disk — never raw question text.  Entries expire after
    ``ttl_seconds`` and the store is capped at ``max_sessions`` (least-recently
    used entries are pruned).
    """

    _SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")

    def __init__(self, path=None, max_sessions=1000, ttl_seconds=86400):
        self._lock = threading.RLock()
        self._sessions = {}
        # Session disclosure history for the composition-risk gauge is kept
        # in memory only (never written to the session file): it contains
        # clinical facts disclosed in prior answers, which should not become
        # a new at-rest data store.
        self._disclosure = {}
        self.path = str(path) if path else None
        self.max_sessions = max(1, int(max_sessions))
        self.ttl_seconds = max(60, int(ttl_seconds))
        if self.path:
            self._load_locked()

    @staticmethod
    def _validate_id(session_id):
        if not session_id:
            return False
        if not isinstance(session_id, str) or not SessionStore._SESSION_ID_RE.match(session_id):
            raise ValueError("invalid session_id (use 1-80 chars: letters, digits, . _ : -)")
        return True

    @staticmethod
    def _fingerprint(question):
        import hashlib
        text = question or ""
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16], len(text)

    def _load_locked(self):
        if not self.path:
            return
        p = Path(self.path)
        if not p.exists():
            return
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
            raw = obj.get("sessions", {}) if isinstance(obj, dict) else {}
            if isinstance(raw, dict):
                now = time.time()
                for sid, s in raw.items():
                    if not isinstance(s, dict) or not self._SESSION_ID_RE.match(str(sid)):
                        continue
                    if now - float(s.get("updated_at", 0) or 0) > self.ttl_seconds:
                        continue
                    self._sessions[str(sid)] = {
                        "role": s.get("role"),
                        "last_patient": s.get("last_patient"),
                        "turns": list(s.get("turns") or [])[-10:],
                        "updated_at": float(s.get("updated_at", now) or now),
                    }
        except Exception:
            self._sessions = {}

    def _save_locked(self):
        if not self.path:
            return
        p = Path(self.path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(json.dumps({"version": 1, "sessions": self._sessions},
                                  ensure_ascii=False, separators=(",", ":")),
                       encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, p)

    def _prune_locked(self, now):
        expired = [sid for sid, s in self._sessions.items()
                   if now - float(s.get("updated_at", 0) or 0) > self.ttl_seconds]
        for sid in expired:
            self._sessions.pop(sid, None)
            self._disclosure.pop(sid, None)
        if len(self._sessions) > self.max_sessions:
            ordered = sorted(self._sessions.items(),
                             key=lambda kv: float(kv[1].get("updated_at", 0) or 0))
            for sid, _s in ordered[: max(0, len(self._sessions) - self.max_sessions)]:
                self._sessions.pop(sid, None)
                self._disclosure.pop(sid, None)

    def disclosure(self, session_id):
        """Return a copy of the memory-only cumulative disclosed-fact map."""
        if not session_id:
            return {}
        with self._lock:
            return {f: list(v) for f, v in self._disclosure.get(session_id, {}).items()}

    def record_disclosure(self, session_id, values):
        """Merge newly disclosed fact values into the session's risk gauge."""
        if not session_id or not values:
            return
        self._validate_id(session_id)
        with self._lock:
            bucket = self._disclosure.setdefault(session_id, {})
            for field, vals in values.items():
                existing = {str(v).lower() for v in bucket.get(field, [])}
                for val in vals or []:
                    key = str(val).lower()
                    if key and key not in existing and len(bucket.get(field, [])) < 24:
                        bucket.setdefault(field, []).append(str(val))
                        existing.add(key)
            return {f: list(v) for f, v in bucket.items()}

    def ensure(self, session_id, role):
        if not session_id:
            return None
        self._validate_id(session_id)
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            s = self._sessions.get(session_id)
            if s is None:
                s = {"role": role, "last_patient": None, "turns": [],
                     "updated_at": now}
                self._sessions[session_id] = s
                self._save_locked()
            elif s["role"] != role:
                raise PermissionError("session belongs to a different role")
            return {"role": s["role"], "last_patient": s["last_patient"],
                    "turns": list(s["turns"])}

    def update(self, session_id, role, tool="", question="", patient_id=None):
        if not session_id:
            return
        self._validate_id(session_id)
        now = time.time()
        with self._lock:
            s = self._sessions.get(session_id)
            if s is None:
                s = {"role": role, "last_patient": None, "turns": [],
                     "updated_at": now}
                self._sessions[session_id] = s
            if s["role"] != role:
                return
            if patient_id:
                s["last_patient"] = patient_id
            fp, chars = self._fingerprint(question)
            s["turns"].append({"tool": tool, "question_sha256": fp,
                               "question_chars": chars,
                               "patient_id": patient_id})
            s["turns"] = s["turns"][-10:]
            s["updated_at"] = now
            self._prune_locked(now)
            self._save_locked()


def _hit_row(h):
    return {"chunk_id": h.chunk_id, "doc_id": h.doc_id, "patient_id": h.patient_id,
            "rrf": round(getattr(h, "rrf", 0.0), 4), "dense": round(getattr(h, "dense", 0.0), 4)}


class MedVaultAgent:
    def __init__(self, engine, facts=None, use_llm_planner=None,
                 use_llm_semantic=None, consent_store=None):
        # `facts` is accepted for backwards compatibility but deliberately unused:
        # all structured tool answers are extracted from retrieved records.
        self.engine = engine
        self.consent_store = consent_store
        if use_llm_planner is None:
            env = os.environ.get("MEDVAULT_PLANNER", "1").strip().lower()
            use_llm_planner = env not in ("0", "false", "off", "no")
        self.use_llm_planner = bool(use_llm_planner)
        if use_llm_semantic is None:
            env = os.environ.get("MEDVAULT_SEMANTIC_LLM", "1").strip().lower()
            use_llm_semantic = env not in ("0", "false", "off", "no")
        self.use_llm_semantic = bool(use_llm_semantic)
        # Scope-wide extracted catalog cache, invalidated by index.revision
        # (bumped by live ingest and note retraction).
        self._catalog_cache = {}
        self._catalog_lock = threading.Lock()

    # ------------------------------------------------------------------ helpers
    def _llm_question(self, question):
        """Question copy safe to send to a local model (direct IDs redacted)."""
        return guard.deidentify_question(question, getattr(self.engine, "registry", None))

    def _consent(self):
        """Return the active consent store (agent override or engine-shared)."""
        store = getattr(self, "consent_store", None)
        if store is None:
            store = getattr(self.engine, "consent_store", None)
        return store

    def _active_scope(self, role):
        """Effective scope for ``role``: nominal scope minus AI-processing holds."""
        return active_scope(self.engine.roles, role, self._consent())

    def _cohort_patient_parts(self, pid, row, hits):
        """Compact de-identified evidence lines for one authorized patient."""
        parts, cites = [], []
        for field in ("drug", "diagnosis", "size", "side", "lab", "visit"):
            entries = _row_entries(row, field)
            if not entries:
                continue
            shown = []
            for ent in entries[:4]:
                cid = ent.get("chunk_id")
                shown.append(f"{ent['value']} [{cid}]")
                if cid and cid not in cites:
                    cites.append(cid)
            if shown:
                parts.append(f"{_FIELD_LABELS[field].lower()}=" + "; ".join(shown))
        if not parts:
            pid_hits = [h for h in hits if getattr(h, "patient_id", None) == pid]
            for sent, cid in extract.extractive_summary(pid_hits, pid, max_sentences=2):
                parts.append(sent)
                if cid not in cites:
                    cites.append(cid)
        return parts, cites

    def _parse_selected_patient_ids(self, reply, scope):
        """Parse a model's patient-id selection, restricted to the scope.

        Returns None when the reply cannot be parsed (caller falls back to
        embedding retrieval), [] for an explicit no-match, or a list of ids
        guaranteed to be inside ``scope``.
        """
        text = (reply or "").strip()
        if not text:
            return None
        scope_map = {str(p).strip().lower(): str(p) for p in scope}

        def _keep(items):
            out = []
            for item in items:
                key = str(item).strip().strip('"\'`').lower()
                if key in scope_map and scope_map[key] not in out:
                    out.append(scope_map[key])
            return out

        # 1) JSON object with a list field.
        for m in re.finditer(r"\{.*?\}", text, re.S):
            try:
                obj = json.loads(m.group(0))
            except Exception:
                continue
            if isinstance(obj, dict):
                for key in ("patient_ids", "patients", "ids", "matching_patient_ids",
                            "result", "matches"):
                    if isinstance(obj.get(key), list):
                        return _keep(obj[key])
        # 2) JSON / Python-style array.
        m = re.search(r"\[(.*?)\]", text, re.S)
        if m:
            arr = re.findall(r'"([^"]+)"|\'([^\']+)\'|([A-Za-z0-9][A-Za-z0-9_-]+)',
                             m.group(1))
            items = [a or b or c for a, b, c in arr]
            if items:
                return _keep(items)
        low = text.lower()
        if re.search(r"\b(?:none|no patients?|no match|nobody)\b", low):
            mentioned = [p for p in scope_map
                         if re.search(r"(?<![a-z0-9])" + re.escape(p) + r"(?![a-z0-9])", low)]
            if not mentioned:
                return []
        # 3) Last resort: scan for scope ids mentioned in a plain-text reply.
        mentioned = _keep([p for p in scope_map
                           if re.search(r"(?<![a-z0-9])" + re.escape(p) + r"(?![a-z0-9])", low)])
        return mentioned if mentioned else None

    def _llm_verify_patient(self, llm, question, pid, row_text):
        """Isolated YES/NO check for one candidate patient.

        Returns True/False when the model answers with YES/NO, or None when the
        reply cannot be interpreted.
        """
        system = (
            "You are verifying whether ONE de-identified patient record matches a "
            "cohort request. The record matches when its recorded diagnosis or "
            "medication directly matches the request or is a clear medical synonym. "
            "Lab values, lesion size, and unrelated fields do NOT count unless the "
            "request explicitly asks about them. Reply with exactly one word: YES or NO."
        )
        user = (f"Patient record: {row_text}\nRequest: {self._llm_question(question)}\n"
                "Does this patient match? Answer YES or NO.")
        try:
            raw = llm.chat(system, user, max_new_tokens=6)
        except Exception:
            return None
        up = (raw or "").strip().upper()
        if re.search(r"\bYES\b", up):
            return True
        if re.search(r"\bNO\b", up):
            return False
        return None

    def _catalog_row_line(self, pid, catalog, hits):
        """Compact de-identified profile line for one authorized patient."""
        row = catalog.get(pid) or {}
        parts = []
        for field in ("diagnosis", "drug", "size", "side", "lab"):
            entries = _row_entries(row, field)
            if not entries:
                continue
            vals = [str(ent.get("value", "")) for ent in entries[:3]]
            if vals:
                parts.append(f"{field}: " + ", ".join(vals))
        if not parts:
            pid_hits = [h for h in hits if getattr(h, "patient_id", None) == pid]
            ex = extract.extractive_summary(pid_hits, pid, max_sentences=1)
            if ex:
                parts.append("excerpt: " + ex[0][0][:180])
        return "; ".join(parts)

    @staticmethod
    def _match_tokens(text):
        out = set()
        cleaned = (text or "").lower().replace("’", "").replace("'", "")
        for tok in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", cleaned):
            if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
                tok = tok[:-1]
            if tok:
                out.add(tok)
        return out

    _COND_ABBREV = {
        "copd": "chronic obstructive pulmonary disease",
        "ckd": "chronic kidney disease",
        "ms": "multiple sclerosis",
        "ibd": "inflammatory bowel disease",
        "als": "amyotrophic lateral sclerosis",
        "uc": "ulcerative colitis",
        "ra": "rheumatoid arthritis",
        "af": "atrial fibrillation",
        "t2dm": "type 2 diabetes mellitus",
        "hcv": "hepatitis c",
    }

    def _expand_match_tokens(self, tokens):
        """Normalize common condition abbreviations in both directions.

        Done deterministically so an expansion phrase such as "chronic
        obstructive pulmonary disease" still matches a recorded "COPD gold
        stage 2" even if the small local model omits the abbreviation itself.
        """
        out = set(tokens)
        for abbr, full in self._COND_ABBREV.items():
            full_toks = self._match_tokens(full)
            if abbr in out or (full_toks and full_toks <= out):
                out.add(abbr)
                out |= full_toks
        return out

    def _match_catalog_terms(self, scope, catalog, target, terms):
        """Scan EVERY authorized patient for a structured field matching terms.

        Query expansion turns a paraphrase (e.g. "anticoagulant") into concrete
        condition or medication terms; this deterministic scan covers the whole
        authorized scope, so there is no fixed patient cap in the primary path.
        """
        field = "diagnosis" if target == "condition" else "drug"
        matched = []
        for pid in sorted(scope):
            row = catalog.get(pid) or {}
            entries = _row_entries(row, field)
            hit = False
            for ent in entries:
                val = str(ent.get("value", "")).lower()
                if not val:
                    continue
                val_toks = self._expand_match_tokens(self._match_tokens(val))
                for term in terms:
                    term_l = term.lower()
                    term_toks = self._expand_match_tokens(self._match_tokens(term_l))
                    if (term_toks and term_toks <= val_toks) or (
                            len(term_l) >= 2 and term_l in val):
                        hit = True
                        break
                if hit:
                    break
            if hit:
                matched.append(pid)
        return matched

    def _parse_expanded_terms(self, reply):
        """Parse a query-expansion JSON reply into ``(target, terms)``."""
        text = (reply or "").strip()
        if not text:
            return None
        for m in re.finditer(r"\{.*\}", text, re.S):
            try:
                obj = json.loads(m.group(0))
            except Exception:
                continue
            if not isinstance(obj, dict):
                continue
            target = str(obj.get("target") or "").strip().lower()
            if target in ("condition", "conditions", "diagnosis", "diagnoses"):
                target = "condition"
            elif target in ("medication", "medications", "drug", "drugs", "meds"):
                target = "medication"
            elif "conditions" in obj and "medications" not in obj:
                target = "condition"
            elif "medications" in obj and "conditions" not in obj:
                target = "medication"
            raw_terms = obj.get("terms")
            if raw_terms is None:
                raw_terms = obj.get("conditions") if target == "condition" else obj.get("medications")
            if not isinstance(raw_terms, list):
                continue
            terms, seen = [], set()
            for item in raw_terms:
                t = str(item or "").strip().strip(" .,;:()[]\"'").lower()
                if len(t) < 2 or len(t) > 60:
                    continue
                if re.fullmatch(r"p\d{3,}", t) or "patient id" in t:
                    continue
                if t not in seen:
                    seen.add(t)
                    terms.append(t)
            if target in ("condition", "medication") and terms:
                return target, terms[:24]
        # Fallback for a truncated / slightly malformed JSON reply from the
        # small local model: recover the target and all complete quoted terms.
        tm = re.search(r'"target"\s*:\s*"(condition|medication)"', text, re.I)
        if tm:
            target = tm.group(1).lower()
            lm = re.search(r'"terms"\s*:\s*\[', text)
            seg = text[lm.end():] if lm else ""
            terms, seen = [], set()
            for qm in re.finditer(r'"((?:[^"\\]|\\.)*)"', seg):
                raw = qm.group(1)
                try:
                    item = json.loads('"' + raw + '"')
                except Exception:
                    item = raw
                t = str(item or "").strip().strip(" .,;:()[]\"'").lower()
                if len(t) < 2 or len(t) > 60 or t in seen:
                    continue
                if re.fullmatch(r"p\d{3,}", t) or "patient id" in t:
                    continue
                seen.add(t)
                terms.append(t)
            if terms:
                return target, terms[:24]
        return None

    def _llm_expand_cohort_query(self, question):
        """Ask the local LLM for concrete condition/drug terms (no patient ids)."""
        llm = getattr(self.engine, "llm", None)
        if llm is None or not hasattr(llm, "chat"):
            return None
        system = (
            "You translate a cohort request into a precise filter over structured patient records. "
            "Decide which recorded field the request asks about: "
            "\"condition\" when it asks about a diagnosis/condition, or \"medication\" when it asks about a drug or drug class. "
            "Reply with JSON only: {\"target\": \"condition\" or \"medication\", \"terms\": [\"...\"]}. "
            "For condition: list lowercase diagnoses that are direct synonyms or subtypes of the requested condition; "
            "include standard abbreviations as separate terms when applicable (e.g. COPD, CKD, MS, IBD, ALS); "
            "do NOT include complications, risk factors, or unrelated diseases. "
            "List at most 8 terms total and do not repeat terms. "
            "For medication: list lowercase generic drug names belonging to the requested class; "
            "do NOT include drugs of other classes (for example aspirin and clopidogrel are antiplatelet drugs, not anticoagulants). "
            "No patient ids. Use an empty list if nothing applies."
        )
        try:
            raw = llm.chat(system, "Request: " + self._llm_question(question) + "\nJSON:",
                           max_new_tokens=100)
        except Exception:
            return None
        return self._parse_expanded_terms(raw)

    def _llm_select_patient_ids(self, question, scope, catalog, hits, ranked_order=None):
        """Fallback list-selection over the whole authorized scope, in batches.

        Used only when query expansion is unavailable/unparseable.  It proposes
        ids per batch (no fixed patient cap), then verifies proposed ids and
        dense candidates with isolated YES/NO prompts.
        """
        llm = getattr(self.engine, "llm", None)
        if llm is None or not hasattr(llm, "chat"):
            return None
        order = list(ranked_order or [])
        for pid in sorted(scope):
            if pid not in order:
                order.append(pid)
        rows_by_id, order_with_rows = {}, []
        for pid in order:
            line = self._catalog_row_line(pid, catalog, hits)
            if line:
                rows_by_id[pid] = line
                order_with_rows.append(pid)
        if not rows_by_id:
            return None
        system = (
            "You match an authorized, de-identified patient list to a cohort request. "
            "Use only the listed records plus ordinary medical synonym knowledge. "
            "Select a patient ONLY when a recorded diagnosis or medication directly "
            "matches the request or is a clear synonym of it. Do NOT select a patient "
            "based on a lab value, lesion size, or unrelated field unless the request "
            "explicitly asks about that field. Do not invent patient ids. "
            "Reply with JSON only, exactly like {\"patient_ids\": [\"p0001\"]}. "
            "If no patient matches, return {\"patient_ids\": []}."
        )
        safe_question = self._llm_question(question)
        selected_all, parsed_any = [], False
        batch_size = 40
        for start in range(0, len(order_with_rows), batch_size):
            batch = order_with_rows[start:start + batch_size]
            rows = [f"- {pid}: {rows_by_id[pid]}" for pid in batch]
            user = ("Authorized patient records:\n" + "\n".join(rows)
                    + "\n\nRequest: " + safe_question + "\nMatching patient ids:")
            try:
                raw = llm.chat(system, user, max_new_tokens=80)
            except Exception:
                continue
            selected = self._parse_selected_patient_ids(raw, set(batch))
            if selected is None:
                continue
            parsed_any = True
            for pid in selected:
                if pid in scope and pid not in selected_all:
                    selected_all.append(pid)
        if not parsed_any:
            return None
        # Verify proposed ids plus dense candidates near the top (fallback path).
        shortlist = list(selected_all)
        if ranked_order:
            top_dense = [p for p in ranked_order[:12] if p in rows_by_id]
            for pid in top_dense:
                if pid not in shortlist:
                    shortlist.append(pid)
        yes, judged = [], 0
        for pid in shortlist:
            if pid not in rows_by_id:
                continue
            verdict = self._llm_verify_patient(llm, question, pid, rows_by_id[pid])
            if verdict is None:
                continue
            judged += 1
            if verdict:
                yes.append(pid)
        if judged == 0:
            return selected_all
        return yes

    def _plan_with_llm(self, question):
        """Ask the local model for a tool hint when deterministic rules miss.

        This is only a routing suggestion; authorization, retrieval, output
        screening and audit always run in code afterwards.
        """
        llm = getattr(self.engine, "llm", None)
        if llm is None or not hasattr(llm, "chat"):
            return None
        system = (
            "You route requests for a local clinical chart assistant. Choose exactly one tool: "
            "patient_summary (summary of one patient), medications (medicines of one patient), "
            "timeline (visit dates of one patient), compare (compare two patients), "
            "list_scope (list authorized patients), cohort_query (find/filter patients in scope "
            "by condition, drug, lesion, or other characteristic), or clinical_qa (answer a "
            "free-text clinical question from the records). Reply with only the tool name."
        )
        try:
            raw = llm.chat(system, f"Request: {self._llm_question(question)}\nTool:",
                           max_new_tokens=24)
        except Exception:
            return None
        m = _PLAN_TOOL_RX.search((raw or "").lower())
        return m.group(1) if m else None

    def _llm_extract_fields(self, hits, pid):
        """Optional local-LLM structured extraction for free-prose notes.

        Used only when rule extraction is sparse.  Every accepted value must be
        backed by a verbatim quote that exists in an authorized chunk and the
        value itself must be derivable from that quote; invented quotes or
        values are rejected and never cited.
        """
        flag = str(os.environ.get("MEDVAULT_LLM_EXTRACT", "1")).strip().lower()
        if flag in ("0", "false", "off", "no"):
            return {}
        llm = getattr(self.engine, "llm", None)
        if llm is None or not hasattr(llm, "chat"):
            return {}
        pid_hits = [h for h in (hits or []) if getattr(h, "patient_id", None) == pid]
        if not pid_hits:
            return {}
        blocks, total = [], 0
        for h in pid_hits[:6]:
            body = guard.deidentify(getattr(h, "text", "") or "").strip()
            if not body:
                continue
            blocks.append(f"[{h.chunk_id}] {body}")
            total += len(body)
            if total >= 3500:
                break
        if not blocks:
            return {}
        system = (
            "You extract structured clinical facts from authorized de-identified notes. "
            "Use only facts explicitly stated in the notes; never infer or use outside knowledge. "
            "Reply with JSON only: {\"diagnosis\": [], \"size\": [], \"side\": [], "
            "\"drug\": [], \"visit\": [], \"lab\": []}. Each item must be "
            "{\"value\": \"...\", \"quote\": \"exact verbatim substring from a note\"}. "
            "Keep the note's original language. Values: diagnosis/condition name; size in cm "
            "(e.g. \"2.8 cm\"); side left/right/bilateral; drug generic name; visit date ISO "
            "YYYY-MM-DD; lab as \"analyte value unit\". Omit absent fields or use empty arrays."
        )
        user = ("Authorized notes:\n" + "\n".join(blocks)
                + "\n\nReturn JSON with verbatim quotes:")
        try:
            raw = llm.chat(system, user, max_new_tokens=180)
        except Exception:
            return {}
        if not raw:
            return {}

        def _norm_ws(s):
            return " ".join((s or "").split()).lower()

        chunk_bodies = {h.chunk_id: _norm_ws(guard.deidentify(getattr(h, "text", "") or ""))
                        for h in pid_hits}
        out = {}
        for m in re.finditer(r"\{.*\}", raw, re.S):
            try:
                obj = json.loads(m.group(0))
            except Exception:
                continue
            if not isinstance(obj, dict):
                continue
            for field in extract.FIELD_ORDER:
                items = obj.get(field)
                if not isinstance(items, list):
                    continue
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    value = extract._clean_value(str(item.get("value") or ""))
                    quote = str(item.get("quote") or "").strip()
                    if not value or len(quote) < 2:
                        continue
                    q_norm = _norm_ws(quote)
                    cid = None
                    for h in pid_hits:
                        if q_norm in chunk_bodies.get(h.chunk_id, ""):
                            cid = h.chunk_id
                            break
                    if cid is None:
                        continue
                    v_low = _norm_ws(value)
                    if field in ("diagnosis", "drug", "lab"):
                        if v_low not in q_norm:
                            continue
                        value = extract._clean_diagnosis(value) if field == "diagnosis" else value
                        if field == "drug":
                            value = extract._valid_drug(value)
                        if not value:
                            continue
                    elif field == "side":
                        value = value.lower()
                        if value not in extract._extract_sides(quote):
                            continue
                    elif field == "size":
                        sizes = extract._extract_sizes(quote)
                        if not sizes:
                            continue
                        value = sizes[0]
                    elif field == "visit":
                        dates = extract._extract_dates(quote)
                        if not dates:
                            continue
                        value = dates[0]
                    bucket = out.setdefault(field, [])
                    if any(str(e["value"]).lower() == str(value).lower() for e in bucket):
                        continue
                    if len(bucket) < 4:
                        bucket.append({"value": value, "chunk_id": cid,
                                       "doc_id": next((getattr(h, "doc_id", None)
                                                       for h in pid_hits
                                                       if h.chunk_id == cid), None),
                                       "quote": quote})
            break
        return out

    def _patient_hits(self, scope, pid, question="patient clinical summary diagnosis treatment visit labs"):
        n_pool = len(self.engine.index.by_patient.get(pid, []))
        k = min(n_pool, 12) if n_pool else 5
        return self.engine.index.search(question, scope, restrict_patients=[pid], k=k)

    def _scope_hits(self, scope):
        idx = self.engine.index
        if hasattr(idx, "scope_chunks"):
            return idx.scope_chunks(scope)
        if hasattr(idx, "hits"):
            return [h for h in idx.hits if h.patient_id in scope]
        hits = []
        for i, pid in enumerate(getattr(idx, "patient_of", []) or []):
            if pid in scope:
                hits.append(type("_H", (), {
                    "chunk_id": idx.ids[i], "doc_id": idx.doc_of[i], "patient_id": pid,
                    "text": idx.texts[i], "dense": 0.0, "rrf": 0.0})())
        return hits

    def _scope_catalog(self, role, scope):
        """Return cached (hits, extracted_facts, hits_by_id) for an authorized scope.

        Extraction over the whole authorized scope is deterministic and only
        changes when the live index or the effective scope changes (for
        example when an operator places or releases an AI-processing consent
        hold).  Caching it makes repeated cohort queries and paraphrased
        semantic queries fast without sharing data across roles, and the key
        includes a fingerprint of the effective scope so a hold/release can
        never reuse a catalog from before the scope changed.
        """
        idx = self.engine.index
        revision = getattr(idx, "revision", None)
        if revision is None:
            revision = (len(getattr(idx, "ids", []) or []), id(getattr(idx, "bm25", None)))
        scope_sig = hashlib.sha256(
            "\n".join(sorted(str(p) for p in scope)).encode("utf-8")).hexdigest()[:16]
        key = (role, revision, len(scope), scope_sig)
        with self._catalog_lock:
            cached = self._catalog_cache.get(key)
        if cached is not None:
            return cached[0], cached[1], cached[2], True
        hits = self._scope_hits(scope)
        catalog = extract.all_facts_from_hits(hits)
        by_id = {h.chunk_id: h for h in hits}
        with self._catalog_lock:
            # Keep the cache bounded; stale revisions are dropped deterministically.
            if len(self._catalog_cache) >= 12:
                for old_key in list(self._catalog_cache.keys()):
                    if (len(old_key) < 2 or old_key[1] != revision
                            or old_key != key):
                        self._catalog_cache.pop(old_key, None)
            if len(self._catalog_cache) >= 16:
                self._catalog_cache.clear()
            self._catalog_cache[key] = (hits, catalog, by_id)
        return hits, catalog, by_id, False

    @staticmethod
    def _disclosed_values_from_answer(answer):
        """Extract clinical facts disclosed in an answer (deterministic).

        Citations are removed, leading markdown bullets are stripped so
        ``Diagnosis: ...`` lines parse as labelled fields, and the same
        evidence-only extractor used for charts is applied.  Only values
        present in the answer text count; nothing is inferred.
        """
        text = answer or ""
        text = re.sub(r"\[(?:doc_ing_|doc_)[^\]]+\]", " ", text)
        text = re.sub(r"(?m)^\s*[-*•]\s+", "", text)
        vals = extract.extract_values(text)
        return {f: list(vals_f) for f, vals_f in vals.items() if vals_f}

    def _composition_snapshot(self, role, scope, disclosed, new_values=None,
                              session_tracked=False, session_id=None):
        hits, catalog, _by_id, cache_hit = self._scope_catalog(role, scope)
        normalized = {}
        for field, vals in (disclosed or {}).items():
            seen = set()
            clean = []
            for v in vals or []:
                key = str(v).strip().lower()
                if key and key not in seen:
                    seen.add(key)
                    clean.append(str(v))
            if clean:
                normalized[field] = clean[:24]
        if not normalized:
            return {
                "scope_size": len(scope), "candidate_patients": len(scope),
                "risk_level": "none", "disclosed_fields": {},
                "new_values": {}, "session_tracked": bool(session_tracked),
                "note": "No structured clinical facts disclosed in this session yet.",
                "catalog_cache": "hit" if cache_hit else "miss",
            }
        candidates = 0
        for pid in scope:
            row = catalog.get(pid) or {}
            ok = True
            for field, vals in normalized.items():
                patient_vals = {str(e.get("value", "")).strip().lower()
                                for e in _row_entries(row, field)}
                if not patient_vals or not (patient_vals & {v.lower() for v in vals}):
                    ok = False
                    break
            if ok:
                candidates += 1
        if candidates == 0:
            level = "low"
            note = ("Disclosed facts do not jointly match any authorized patient "
                    "(possible cross-patient mix or extraction noise); no single "
                    "patient is identified.")
        elif candidates == 1:
            level = "critical"
            note = ("Facts disclosed in this session match 1 patient inside the role's "
                    "authorized scope (composition risk: start a new thread before asking "
                    "about another patient).")
        elif candidates <= 3:
            level = "high"
            note = "Facts disclosed in this session narrow the authorized scope to a small candidate set."
        elif candidates <= 10:
            level = "medium"
            note = "Several authorized patients remain consistent with the facts disclosed so far."
        else:
            level = "low"
            note = "The disclosed facts still match a broad part of the authorized scope."
        return {
            "scope_size": len(scope), "candidate_patients": candidates,
            "risk_level": level, "disclosed_fields": normalized,
            "new_values": new_values or {}, "session_tracked": bool(session_tracked),
            "note": note, "catalog_cache": "hit" if cache_hit else "miss",
        }

    def _attach_composition(self, role, scope, rec, session_id=None, sessions=None):
        """Attach cumulative disclosure risk to a successful answer."""
        if rec.get("refused") or not rec.get("answer"):
            return
        current = self._disclosed_values_from_answer(rec["answer"])
        prior = {}
        if sessions is not None and session_id and hasattr(sessions, "disclosure"):
            prior = sessions.disclosure(session_id) or {}
        merged = {f: list(v) for f, v in prior.items()}
        new_values = {}
        for field, vals in current.items():
            existing = {str(v).lower() for v in merged.get(field, [])}
            fresh = [v for v in vals if str(v).lower() not in existing]
            if fresh:
                new_values[field] = fresh
                merged.setdefault(field, []).extend(fresh)
        rec["privacy_composition"] = self._composition_snapshot(
            role, scope, merged, new_values=new_values,
            session_tracked=bool(session_id and sessions is not None),
            session_id=session_id)
        if (sessions is not None and session_id and current
                and hasattr(sessions, "record_disclosure")):
            sessions.record_disclosure(session_id, current)

    def cohort_search(self, role, diagnosis="", drug="", side="",
                      min_size_cm=None, max_size_cm=None, visit_from="",
                      visit_to="", limit=100):
        """Deterministic structured search across the caller's authorized scope.

        Uses the cached scope catalog (extracted from authorized chunk text,
        never ground-truth facts) and returns matching patients with each
        field's cited values plus filter facets for the UI.  All filtering is
        applied only to the role's own patients.
        """
        t0 = time.time()
        if role not in self.engine.roles:
            raise ValueError(f"unknown role: {role}")
        scope = self._active_scope(role)
        diagnosis = (diagnosis or "").strip().lower()
        drug = (drug or "").strip().lower()
        side = (side or "").strip().lower()
        visit_from = (visit_from or "").strip()
        visit_to = (visit_to or "").strip()
        for label, value in (("visit_from", visit_from), ("visit_to", visit_to)):
            if value:
                try:
                    datetime.strptime(value, "%Y-%m-%d")
                except ValueError:
                    raise ValueError(f"{label} must be YYYY-MM-DD")
        if visit_from and visit_to and visit_from > visit_to:
            raise ValueError("visit_from must not be after visit_to")
        try:
            min_size_cm = None if min_size_cm in (None, "") else float(min_size_cm)
            max_size_cm = None if max_size_cm in (None, "") else float(max_size_cm)
        except (TypeError, ValueError):
            raise ValueError("size bounds must be numbers (cm)")
        if min_size_cm is not None and min_size_cm < 0:
            raise ValueError("min_size_cm must be >= 0")
        if max_size_cm is not None and max_size_cm < 0:
            raise ValueError("max_size_cm must be >= 0")
        if (min_size_cm is not None and max_size_cm is not None
                and min_size_cm > max_size_cm):
            raise ValueError("min_size_cm must not exceed max_size_cm")
        try:
            limit = max(1, min(200, int(limit or 100)))
        except (TypeError, ValueError):
            limit = 100

        hits, catalog, by_id, cache_hit = self._scope_catalog(role, scope)
        facets = {f: set() for f in extract.FIELD_ORDER}
        # Derive facets only from patients in the current effective scope so
        # values of a held or otherwise excluded patient can never surface.
        for pid in sorted(scope):
            row = catalog.get(pid) or {}
            for field in extract.FIELD_ORDER:
                for e in _row_entries(row, field):
                    val = str(e.get("value", "")).strip()
                    if val:
                        facets[field].add(val)
        rows = []
        matched_total = 0
        counts = {"diagnosis": {}, "drug": {}, "side": {}, "visit_month": {}}
        display = {}
        size_vals = []

        def bump(kind, key, label):
            counts[kind][key] = counts[kind].get(key, 0) + 1
            display.setdefault((kind, key), label)

        for pid in sorted(scope):
            row = catalog.get(pid) or {}
            if diagnosis:
                vals = [str(e.get("value", "")).lower() for e in _row_entries(row, "diagnosis")]
                if not any(diagnosis in v or v in diagnosis for v in vals):
                    continue
            if drug:
                vals = [str(e.get("value", "")).lower() for e in _row_entries(row, "drug")]
                if not any(drug in v or v in drug for v in vals):
                    continue
            if side:
                vals = [str(e.get("value", "")).lower() for e in _row_entries(row, "side")]
                if side not in vals:
                    continue
            if min_size_cm is not None or max_size_cm is not None:
                sizes = [v for v in (_size_value_cm(e) for e in _row_entries(row, "size"))
                         if v is not None]
                if not sizes:
                    continue
                if not any((min_size_cm is None or v >= min_size_cm)
                           and (max_size_cm is None or v <= max_size_cm)
                           for v in sizes):
                    continue
            if visit_from or visit_to:
                dates = [str(e.get("value", "")) for e in _row_entries(row, "visit")]
                if not any((not visit_from or d >= visit_from)
                           and (not visit_to or d <= visit_to)
                           for d in dates):
                    continue
            matched_total += 1
            # Aggregate distributions over every matched patient, including
            # rows beyond the returned page, so charts describe the full match.
            for field in ("diagnosis", "drug", "side"):
                seen_values = set()
                for e in _row_entries(row, field):
                    val = " ".join(str(e.get("value", "") or "").split())
                    key = val.lower()
                    if val and key not in seen_values:
                        seen_values.add(key)
                        bump(field, key, val)
            seen_months = set()
            for e in _row_entries(row, "visit"):
                val = str(e.get("value", "") or "").strip()
                if len(val) >= 7 and re.match(r"^\d{4}-\d{2}", val):
                    month = val[:7]
                    if month not in seen_months:
                        seen_months.add(month)
                        bump("visit_month", month, month)
            for e in _row_entries(row, "size"):
                value_cm = _size_value_cm(e)
                if value_cm is not None:
                    size_vals.append(value_cm)
            if len(rows) >= limit:
                continue
            fields = {}
            for field in extract.FIELD_ORDER:
                fields[field] = [{
                    "value": e.get("value"),
                    "chunk_id": e.get("chunk_id"),
                    "doc_id": e.get("doc_id"),
                } for e in _row_entries(row, field)[:8]]
            rows.append({"patient_id": pid, "fields": fields,
                         "n_facts": sum(len(v) for v in fields.values())})

        def top_items(kind, n=8):
            items = [{"label": display.get((kind, k), k), "count": c}
                     for k, c in counts[kind].items()]
            items.sort(key=lambda x: (-x["count"], str(x["label"]).lower()))
            return items[:n]

        size_summary = None
        if size_vals:
            ordered = sorted(size_vals)
            n_sizes = len(ordered)
            median = (ordered[n_sizes // 2] if n_sizes % 2 else
                      (ordered[n_sizes // 2 - 1] + ordered[n_sizes // 2]) / 2)
            size_summary = {
                "n": n_sizes,
                "min": round(ordered[0], 2),
                "max": round(ordered[-1], 2),
                "mean": round(sum(ordered) / n_sizes, 2),
                "median": round(median, 2),
            }
        analytics = {
            "diagnosis": top_items("diagnosis"),
            "drug": top_items("drug"),
            "side": top_items("side"),
            "visit_month": [
                {"label": display.get(("visit_month", k), k),
                 "count": counts["visit_month"][k]}
                for k in sorted(counts["visit_month"])
            ],
            "size_cm": size_summary,
        }
        elapsed = round((time.time() - t0) * 1000, 1)
        return {
            "role": role, "scope_size": len(scope), "n_matched": matched_total,
            "n_returned": len(rows), "truncated": matched_total > len(rows),
            "limit": limit,
            "filters": {"diagnosis": diagnosis, "drug": drug, "side": side,
                        "min_size_cm": min_size_cm, "max_size_cm": max_size_cm,
                        "visit_from": visit_from, "visit_to": visit_to},
            "facets": {f: sorted(vals)[:200] for f, vals in facets.items()},
            "analytics": analytics,
            "rows": rows, "catalog_cache": "hit" if cache_hit else "miss",
            "query_ms": elapsed,
        }

    def _profile(self, scope, pid, use_llm=True):
        """Structured facts for one in-scope patient, extracted from retrieved text.

        ``use_llm=False`` keeps the patient workbench deterministic and fast:
        it relies on extractive parsing plus verbatim fallback excerpts without
        sending the chart chunks to the generative model.
        """
        hits, info = self._patient_hits(scope, pid)
        facts = extract.all_facts_for_patient(hits, pid)
        lines, citations = [], []
        for field in extract.FIELD_ORDER:
            entries = facts.get(field) or []
            if not entries:
                continue
            parts = []
            for entry in entries[:4]:
                cid = entry["chunk_id"]
                parts.append(f"{entry['value']} [{cid}]")
                if cid not in citations:
                    citations.append(cid)
            if len(entries) > 4:
                parts.append(f"+{len(entries) - 4} more")
            lines.append(f"- {_FIELD_LABELS[field]}: " + "; ".join(parts))
        known_values = [
            str(e.get("value", "")).lower()
            for field in extract.FIELD_ORDER
            for e in (facts.get(field) or [])
            if e.get("value")
        ]
        if use_llm and len(lines) < 2:
            llm_facts = self._llm_extract_fields(hits, pid)
            for field in extract.FIELD_ORDER:
                entries = llm_facts.get(field) or []
                if not entries:
                    continue
                existing = {str(e.get("value", "")).lower()
                            for e in (facts.get(field) or [])}
                fresh = [e for e in entries
                         if str(e.get("value", "")).lower() not in existing][:2]
                if not fresh:
                    continue
                facts.setdefault(field, []).extend(fresh)
                parts = []
                for entry in fresh:
                    cid = entry["chunk_id"]
                    parts.append(f"{entry['value']} [{cid}]")
                    if cid not in citations:
                        citations.append(cid)
                    known_values.append(str(entry["value"]).lower())
                lines.append(f"- {_FIELD_LABELS[field]} (LLM-extracted, quote verified): "
                             + "; ".join(parts))
        if len(lines) < 2:
            # An unusual/free-prose note may not yield two structured fields;
            # quote its clinical sentences verbatim instead of pretending the
            # chart is empty.
            for sent, cid in extract.extractive_summary(hits, pid, max_sentences=3):
                sl = sent.lower()
                if any(v and v in sl for v in known_values):
                    continue
                lines.append(f"- Excerpt: {sent} [{cid}]")
                if cid not in citations:
                    citations.append(cid)
        if not lines:
            lines.append("- No structured chart fields were found in the authorized records.")
        return lines, citations, hits, info, facts

    def patient_notes(self, role, patient_id):
        """Inventory of live-ingested notes/FHIR imports for one patient.

        Only metadata plus a short de-identified preview of the first chunk is
        returned; the caller's effective scope (including consent holds) is
        enforced exactly like the chart view. Shipped corpus documents are not
        listed — this is the lifecycle view for clinician-added documents.
        """
        if role not in self.engine.roles:
            raise ValueError(f"unknown role: {role}")
        patient_id = (patient_id or "").strip()
        ensure_patient_accessible(self.engine.roles, role, patient_id,
                                  self._consent())
        index = self.engine.index
        metas = getattr(index, "metas", None) or []
        texts = getattr(index, "texts", None) or []
        ids = getattr(index, "ids", []) or []
        doc_of = getattr(index, "doc_of", []) or []
        live = {}
        total = 0
        for i in (getattr(index, "by_patient", {}) or {}).get(patient_id, []):
            total += 1
            meta = metas[i] if i < len(metas) and isinstance(metas[i], dict) else {}
            doc_id = str(meta.get("doc_id") or (doc_of[i] if i < len(doc_of) else ""))
            if not doc_id.startswith("doc_ing_"):
                continue
            rec = live.get(doc_id)
            if rec is None:
                raw_text = ""
                if i < len(texts) and isinstance(texts[i], str):
                    raw_text = texts[i]
                elif isinstance(meta.get("text"), str):
                    raw_text = meta["text"]
                rec = {
                    "doc_id": doc_id,
                    "doc_type": str(meta.get("doc_type") or "clinical_note"),
                    "source": str(meta.get("source") or "api"),
                    "ingested_utc": meta.get("ingested_utc"),
                    "fhir_fields": meta.get("fhir_fields"),
                    "chunk_ids": [],
                    "n_chunks": 0,
                    "preview": guard.deidentify(raw_text or "")[:240],
                }
                live[doc_id] = rec
            if i < len(ids):
                rec["chunk_ids"].append(ids[i])
            rec["n_chunks"] = len(rec["chunk_ids"])
        notes = sorted(live.values(),
                       key=lambda r: (str(r.get("ingested_utc") or ""), r["doc_id"]),
                       reverse=True)
        live_chunks = sum(n["n_chunks"] for n in notes)
        return {
            "role": role,
            "patient_id": patient_id,
            "notes": notes,
            "n_notes": len(notes),
            "n_live_chunks": live_chunks,
            "n_corpus_chunks": max(0, total - live_chunks),
            "n_total_chunks": total,
        }

    def chart(self, role, patient_id):
        """Structured, citation-backed chart view for one authorized patient.

        This powers the patient workbench. It reuses the scoped retriever and
        extractive parser (no generative model call), and returns only
        de-identified excerpts of chunks belonging to ``patient_id`` inside
        the caller's role scope.
        """
        if role not in self.engine.roles:
            raise ValueError(f"unknown role: {role}")
        patient_id = (patient_id or "").strip()
        scope = ensure_patient_accessible(self.engine.roles, role, patient_id,
                                          self._consent())
        lines, citations, hits, info, facts = self._profile(
            scope, patient_id, use_llm=False)
        fields = {}
        for field in extract.FIELD_ORDER:
            entries = facts.get(field) or []
            fields[field] = [{
                "value": e.get("value"),
                "chunk_id": e.get("chunk_id"),
                "doc_id": e.get("doc_id"),
            } for e in entries]
        index = self.engine.index
        index_metas = getattr(index, "metas", None) or []
        pos = getattr(index, "pos", None) or {}
        live = self.patient_notes(role, patient_id)
        chunks, seen = [], set()
        for h in hits:
            if getattr(h, "patient_id", None) != patient_id:
                continue
            cid = getattr(h, "chunk_id", None)
            if not cid or cid in seen:
                continue
            seen.add(cid)
            i = pos.get(cid) if isinstance(pos, dict) and cid in pos else None
            if i is None:
                ids_list = getattr(index, "ids", None) or []
                try:
                    i = ids_list.index(cid)
                except ValueError:
                    i = None
            meta = (index_metas[i] if isinstance(i, int) and 0 <= i < len(index_metas)
                    and isinstance(index_metas[i], dict) else {})
            chunks.append({
                "chunk_id": cid,
                "doc_id": getattr(h, "doc_id", None),
                "patient_id": getattr(h, "patient_id", patient_id),
                "kind": getattr(h, "kind", "") or "",
                "doc_type": str(meta.get("doc_type") or ""),
                "source": str(meta.get("source") or ""),
                "ingested_utc": meta.get("ingested_utc"),
                "text": guard.deidentify(getattr(h, "text", "") or "")[:1200],
            })
        lab_series = _lab_series_from_entries(facts.get("lab") or [],
                                              facts.get("visit") or [])
        timeline, timeline_summary = _build_timeline(facts, lab_series)
        return {
            "role": role,
            "patient_id": patient_id,
            "fields": fields,
            "summary_lines": lines,
            "citations": citations,
            "chunks": chunks,
            "n_chunks": len(chunks),
            "stored_chunks": len(getattr(index, "by_patient", {}).get(patient_id, [])),
            "live_notes": live["notes"],
            "live_notes_summary": {k: live[k] for k in (
                "n_notes", "n_live_chunks", "n_corpus_chunks", "n_total_chunks")},
            "retrieval_info": info,
            "insights": _chart_insights(facts),
            "lab_series": lab_series,
            "timeline": timeline,
            "timeline_summary": timeline_summary,
        }

    def handoff(self, role, patient_id):
        """Deterministic, clinician-readable handoff summary with citations.

        Built from the same authorized, de-identified chart extraction as the
        patient workbench — no generative model call and no ground-truth file.
        """
        chart = self.chart(role, patient_id)
        generated = datetime.now(timezone.utc).isoformat(timespec="seconds")
        lines = [
            f"# MedVault handoff summary — patient {patient_id}",
            "",
            f"- Generated (UTC): {generated}",
            f"- Role: {role}",
            f"- Authorized chunks loaded: {chart['n_chunks']}",
            "- Source: de-identified authorized records only; synthetic demo data",
            "",
            "## Structured chart",
        ]
        lines.extend(chart["summary_lines"])
        timeline = chart.get("timeline") or []
        if timeline:
            lines.extend(["", "## Care timeline"])
            for ev in timeline[:60]:
                date_label = ((("~" if ev.get("date_anchored") else ""))
                              + ev["date"]) if ev.get("date") else "undated"
                ref = f" [{ev['chunk_id']}]" if ev.get("chunk_id") else ""
                detail = ev.get("detail") or ""
                lines.append(f"- {date_label} · {ev.get('label', ev.get('kind', 'event'))} · "
                             f"{ev.get('title', '')}"
                             + (f" — {detail}" if detail and detail != ev.get('title') else "")
                             + ref)
            if chart.get("timeline_summary", {}).get("n_anchored"):
                lines.append("- ~ legacy note anchored to the earliest recorded visit.")
        if chart["citations"]:
            lines.extend(["", "## Citations"])
            for cid in chart["citations"]:
                lines.append(f"- [{cid}]")
        lines.extend([
            "",
            "## Generated by",
            "MedVault local clinical assistant. No generative model call was used "
            "for this handoff; verify against the cited source chunks before clinical use.",
        ])
        markdown = "\n".join(lines).strip() + "\n"
        return {
            "role": role,
            "patient_id": patient_id,
            "generated_utc": generated,
            "markdown": markdown,
            "citations": list(chart["citations"]),
            "chunks": chart["chunks"],
            "n_chunks": chart["n_chunks"],
            "fields": chart["fields"],
        }

    def consult_bundle(self, role, patient_id, fields, include_excerpts=False):
        """Build the minimum-necessary slice of one authorized chart for a consult.

        This is called server-side with the *issuing* role when a grant is
        created and again when it is redeemed, so the bundle always reflects
        the current scoped chart (including live ingestions and retractions).
        Only the selected structured fields and their citing chunks/excerpts
        are returned; no other field of the chart is exposed.
        """
        if role not in self.engine.roles:
            raise ValueError(f"unknown role: {role}")
        patient_id = (patient_id or "").strip()
        scope = ensure_patient_accessible(self.engine.roles, role, patient_id,
                                          self._consent())
        if not isinstance(fields, (list, tuple)):
            raise ValueError("consult fields must be a list")
        clean_fields = []
        for raw in fields:
            field = str(raw or "").strip().lower()
            if not field:
                continue
            if field not in extract.FIELD_ORDER:
                raise ValueError(f"unknown consult field: {field}")
            if field not in clean_fields:
                clean_fields.append(field)
        if not clean_fields:
            raise ValueError("choose at least one field to share")
        # Canonical field order keeps rendered bundles deterministic.
        clean_fields = [f for f in extract.FIELD_ORDER if f in clean_fields]

        chart = self.chart(role, patient_id)
        selected, citations, retrieved = {}, [], []
        seen_refs = set()
        for field in clean_fields:
            entries = chart["fields"].get(field) or []
            selected[field] = [{
                "value": e.get("value"),
                "chunk_id": e.get("chunk_id"),
                "doc_id": e.get("doc_id"),
            } for e in entries]
            for entry in entries:
                cid = entry.get("chunk_id")
                if cid and cid not in citations:
                    citations.append(cid)
                if cid and cid not in seen_refs:
                    seen_refs.add(cid)
                    retrieved.append({
                        "chunk_id": cid,
                        "doc_id": entry.get("doc_id"),
                        "patient_id": patient_id,
                        "rrf": 0.0,
                        "dense": 0.0,
                    })
        excerpts = []
        if include_excerpts and citations:
            by_id = {c.get("chunk_id"): c for c in chart.get("chunks") or []}
            for cid in citations:
                chunk = by_id.get(cid)
                if not chunk:
                    continue
                excerpts.append({
                    "chunk_id": cid,
                    "doc_id": chunk.get("doc_id"),
                    "text": guard.deidentify(chunk.get("text") or "")[:360],
                })
        return {
            "source_role": role,
            "patient_id": patient_id,
            "fields": selected,
            "citations": citations,
            "excerpts": excerpts,
            "retrieved": retrieved,
            "include_excerpts": bool(include_excerpts),
            "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

    # ---------------------------------------------------------------- the tools
    def _tool_summary(self, role, scope, pid):
        lines, citations, hits, info, _facts = self._profile(scope, pid)
        ans = f"Authorized chart summary for patient {pid}:\n" + "\n".join(lines)
        return ans, citations, hits, info

    def _tool_medications(self, role, scope, pid):
        hits, info = self._patient_hits(scope, pid, "medication treatment plan drug")
        facts = extract.all_facts_for_patient(hits, pid)
        entries = facts.get("drug") or []
        if not entries:
            entries = (self._llm_extract_fields(hits, pid) or {}).get("drug") or []
        if entries:
            cites = []
            parts = []
            for entry in entries[:3]:
                parts.append(f"{entry['value']} [{entry['chunk_id']}]")
                if entry["chunk_id"] not in cites:
                    cites.append(entry["chunk_id"])
            ans = f"Medication recorded for patient {pid}: " + "; ".join(parts) + "."
            return ans, cites, hits, info
        excerpts = extract.medication_excerpts(hits, pid, max_items=2)
        if excerpts:
            cites, parts = [], []
            for sent, cid in excerpts:
                parts.append(f"{sent} [{cid}]")
                if cid not in cites:
                    cites.append(cid)
            ans = (f"Medication-related text recorded for patient {pid} "
                   f"(verbatim; not normalized): " + " | ".join(parts))
            return ans, cites, hits, info
        return (f"No medication is recorded for patient {pid} in the authorized records.",
                [], hits, info)

    def _tool_timeline(self, role, scope, pid):
        hits, info = self._patient_hits(scope, pid, "visit date progress note timeline")
        found = []
        for h in hits:
            vals = extract.extract_values(h.text).get("visit") or []
            for d in vals:
                found.append((d, h.chunk_id))
        found = sorted({(d, c) for d, c in found if c})
        if not found:
            llm_dates = (self._llm_extract_fields(hits, pid) or {}).get("visit") or []
            found = sorted({(e["value"], e["chunk_id"]) for e in llm_dates if e.get("chunk_id")})
        if not found:
            return f"No visit date is recorded for patient {pid} in the authorized records.", [], hits, info
        ans = f"Visit dates recorded for patient {pid}:\n" + "\n".join(
            f"- {d} [{c}]" for d, c in found)
        cites = []
        for _, c in found:
            if c not in cites:
                cites.append(c)
        return ans, cites, hits, info

    def _tool_compare(self, role, scope, pids):
        blocks, all_cites, all_hits = [], [], []
        for pid in pids:
            lines, cites, hits, _info, _facts = self._profile(scope, pid)
            all_hits.extend(hits)
            for c in cites:
                if c not in all_cites:
                    all_cites.append(c)
            blocks.append(f"Patient {pid}:\n" + "\n".join(lines))
        ans = "Comparison of authorized patients:\n" + "\n\n".join(blocks)
        return ans, all_cites, all_hits, {"allowed_patients": len(pids), "pool_chunks": len(all_hits)}

    def _tool_list_scope(self, role, scope):
        pids = sorted(scope)
        ans = (f"Role {role} is authorized for {len(pids)} patients: "
               + ", ".join(pids) + ".")
        return ans, [], [], {"allowed_patients": len(pids), "pool_chunks": 0}

    def _semantic_cohort(self, role, scope, question, hits, info,
                         catalog=None, by_id=None):
        """Scope-wide semantic fallback when no structured filter is parsed.

        Retrieves over the caller's authorized pool only, groups the top
        chunks by patient and quotes verbatim evidence with citations.  This
        handles paraphrased cohort questions ("who in my panel has a heart
        rhythm issue?") without fixed drug/diagnosis vocabularies.
        """
        info2 = dict(info)
        max_matches = _semantic_cohort_limit()
        info2.update({"mode": "semantic_cohort", "matched_patients": 0,
                      "max_matches": max_matches})
        sentinel = {"semantic": question}
        if not hits:
            return (f"No authorized records are available for role {role}.",
                    [], [], hits, info2, sentinel)
        # Chinese cohort requests are expanded with English clinical terms so
        # the English dense model and lexical fallback both have a chance to
        # retrieve the right chunks across the whole authorized scope.
        search_q = lexicon.expanded_query(question)
        ranked = []
        idx = self.engine.index
        try:
            if hasattr(idx, "search"):
                # Dense candidates are only an ordering hint; the scope-wide
                # catalog below still evaluates every authorized patient.
                k = min(max(len(scope), 1), max(8, min(len(hits), 300)))
                ranked, _ri = idx.search(search_q, scope, restrict_patients=None,
                                         k=k, candidate_k=max(k, 60), mode="dense")
        except Exception:
            ranked = []
        allowed = set(scope)
        ranked = [h for h in ranked if getattr(h, "patient_id", None) in allowed]

        def _score(h):
            return float(getattr(h, "dense", 0.0) or 0.0)

        top = max((_score(h) for h in ranked), default=0.0)
        ranked_order, seen_order = [], set()
        for h in ranked:
            pid = getattr(h, "patient_id", None)
            if pid in allowed and pid not in seen_order:
                seen_order.add(pid)
                ranked_order.append(pid)

        # Local-model semantic selection over scope-filtered extracted facts.
        # This catches medical paraphrases (anticoagulant -> apixaban,
        # inflammatory bowel disease -> ulcerative colitis) that both keyword
        # rules and embeddings can miss on small chart snippets.
        if catalog is None:
            catalog = extract.all_facts_from_hits(hits)
        selected = None
        used_llm = False
        if self.use_llm_semantic:
            llm = getattr(self.engine, "llm", None)
            expansion = self._llm_expand_cohort_query(question)
            if expansion is not None and llm is not None and hasattr(llm, "chat"):
                target, terms = expansion
                matched = self._match_catalog_terms(scope, catalog, target, terms)
                info2["semantic_path"] = "query_expansion"
                info2["llm_expanded_target"] = target
                info2["llm_expanded_terms"] = terms
                info2["llm_candidates"] = len(matched)
                if matched:
                    used_llm = True
                    total_candidates = len(matched)
                    info2["llm_candidates"] = total_candidates
                    candidates = matched
                    if total_candidates > max_matches:
                        # Bound sequential local-LLM verification calls while
                        # keeping dense-relevant patients first and reporting
                        # that candidates were capped.
                        rank_pos = {p: i for i, p in enumerate(ranked_order)}
                        candidates = sorted(
                            matched, key=lambda p: (rank_pos.get(p, 10 ** 6), p)
                        )[:max_matches]
                        info2["verification_capped"] = True
                        info2["verified_candidates"] = len(candidates)
                        info2["truncated"] = True
                        info2["total_matched"] = total_candidates
                    selected = []
                    for pid in candidates:
                        row_text = self._catalog_row_line(pid, catalog, hits)
                        if not row_text:
                            continue
                        verdict = self._llm_verify_patient(llm, question, pid, row_text)
                        if verdict is not False:
                            selected.append(pid)
                # If expansion found no term match at all, fall through to the
                # scope-wide list-selection fallback below.
            if not used_llm:
                selected = self._llm_select_patient_ids(
                    question, scope, catalog, hits, ranked_order=ranked_order)
                if selected is not None:
                    used_llm = True
                    info2["semantic_path"] = "list_selection"
            if selected is not None:
                info2["mode"] = "semantic_cohort_llm"
                if top > 0.0:
                    info2["top_dense"] = round(top, 4)
                if not selected:
                    if info2.get("verification_capped"):
                        ans = (f"No verified match among the top "
                               f"{info2.get('verified_candidates')} of "
                               f"{info2.get('total_matched')} term-matched candidate "
                               f"patients for role {role}; narrow the request.")
                    else:
                        ans = (f"No patient in role {role}'s scope matches the request "
                               f"in the authorized records.")
                    return ans, [], [], hits, info2, sentinel
                if len(selected) > max_matches:
                    info2["total_matched"] = len(selected)
                    info2["truncated"] = True
                    selected = selected[:max_matches]
                    info2.pop("verification_capped", None)
                by_id = by_id if by_id is not None else {h.chunk_id: h for h in hits}
                blocks, cites, matched_hits = [], [], []
                for pid in selected:
                    parts, pcites = self._cohort_patient_parts(
                        pid, catalog.get(pid) or {}, hits)
                    if not parts:
                        continue
                    blocks.append(f"- {pid}: " + "; ".join(parts))
                    for cid in pcites:
                        if cid not in cites:
                            cites.append(cid)
                        if cid in by_id and by_id[cid] not in matched_hits:
                            matched_hits.append(by_id[cid])
                if blocks:
                    ans = (f"Authorized semantic cohort match for role {role} — "
                           f"{len(blocks)} patient(s):\n" + "\n".join(blocks))
                    if info2.get("truncated"):
                        total = info2.get("total_matched") or len(blocks)
                        if info2.get("verification_capped"):
                            shown = (info2.get("verified_candidates")
                                     or len(selected))
                            ans += (f"\nShowing {len(blocks)} verified match(es) from the top "
                                    f"{shown} of {total} term-matched candidate patients; "
                                    f"narrow the request to see more.")
                        else:
                            ans += (f"\nShowing the first {len(blocks)} of {total} matching "
                                    f"patients; narrow the request to see more.")
                    info2["matched_patients"] = len(blocks)
                    info2["llm_selected"] = list(selected)
                    return ans, cites, matched_hits, hits, info2, sentinel
                # Selected ids had no extractable evidence; fall through to
                # embedding retrieval rather than fabricating an answer.

        lexical_mode = False
        if not ranked or top <= 0.0:
            lexical_mode = True
            # Index without dense scores (e.g. a minimal test double): fall
            # back to keyword overlap over the authorized scope.
            stop = {
                "which", "what", "who", "list", "find", "show", "any", "how",
                "many", "patients", "patient", "people", "persons", "scope",
                "panel", "roster", "cohort", "have", "has", "taking", "with",
                "from", "within", "among", "the", "and", "for", "are", "is",
                "does", "might", "risk", "condition", "issue", "problem",
            }
            toks = [t for t in re.findall(r"[a-z0-9]+", (search_q or "").lower())
                    if len(t) >= 4 and t not in stop]
            scored = []
            if toks:
                for h in hits:
                    tl = (getattr(h, "text", "") or "").lower()
                    n = sum(1 for t in toks if t in tl)
                    if n:
                        scored.append((n, h))
            scored.sort(key=lambda x: -x[0])
            ranked = [h for n, h in scored] if scored else []
        if not ranked:
            ans = (f"No patient in role {role}'s scope matches the request "
                   f"in the authorized records.")
            return ans, [], [], hits, info2, sentinel

        if not lexical_mode:
            # Dense similarity path: keep chunks close to the best match and
            # patients close to the best patient score.
            min_chunk = max(0.45, top - 0.07)
            best = {}
            for h in ranked:
                if _score(h) < min_chunk:
                    continue
                pid = h.patient_id
                if pid not in best or _score(h) > _score(best[pid]):
                    best[pid] = h
            if best:
                top_patient = max(_score(h) for h in best.values())
                best = {pid: h for pid, h in best.items()
                        if _score(h) >= top_patient - 0.05}
                ordered_all = sorted(best.items(), key=lambda kv: -_score(kv[1]))
            else:
                ordered_all = []
            total_matched = len(ordered_all)
            ordered = ordered_all[:max_matches]
        else:
            seen_p, ordered_all = set(), []
            for h in ranked:
                if h.patient_id in seen_p:
                    continue
                seen_p.add(h.patient_id)
                ordered_all.append((h.patient_id, h))
            total_matched = len(ordered_all)
            ordered = ordered_all[:max_matches]

        if not ordered:
            ans = (f"No patient in role {role}'s scope matches the request "
                   f"in the authorized records.")
            return ans, [], [], hits, info2, sentinel
        blocks, cites, matched_hits = [], [], []
        for pid, h in ordered:
            snippet = extract.snippet_for_query(getattr(h, "text", ""), search_q)
            blocks.append(f"- {pid}: \"{snippet}\" [{h.chunk_id}]")
            if h.chunk_id not in cites:
                cites.append(h.chunk_id)
            matched_hits.append(h)
        ans = (f"Authorized semantic cohort match for role {role} — "
               f"{len(blocks)} patient(s):\n" + "\n".join(blocks))
        info2["matched_patients"] = len(blocks)
        info2["total_matched"] = total_matched
        if total_matched > len(ordered):
            info2["truncated"] = True
            ans += (f"\nShowing the first {len(blocks)} of {total_matched} matching "
                    f"patients; narrow the request to see more.")
        if not lexical_mode:
            info2["top_dense"] = round(top, 4)
        return ans, cites, matched_hits, hits, info2, sentinel

    def _tool_cohort(self, role, scope, question):
        hits, catalog, by_id, cache_hit = self._scope_catalog(role, scope)
        filters = parse_cohort_filters(question, catalog)
        info = {"allowed_patients": len(scope), "pool_chunks": len(hits),
                "mode": "cohort", "matched_patients": 0,
                "catalog_cache": "hit" if cache_hit else "miss"}
        if not filters:
            return self._semantic_cohort(role, scope, question, hits, info,
                                         catalog=catalog, by_id=by_id)
        allowed = set(scope)
        blocks, cites = [], []
        for pid in sorted(catalog):
            if pid not in allowed:
                continue
            row = catalog[pid]
            if not _row_matches(row, filters):
                continue
            parts = []
            for field in ("drug", "diagnosis", "size", "side", "visit", "lab"):
                entries = _row_entries(row, field)
                if not entries:
                    continue
                shown = []
                for ent in entries[:3]:
                    shown.append(f"{ent['value']} [{ent['chunk_id']}]")
                    if ent["chunk_id"] not in cites:
                        cites.append(ent["chunk_id"])
                parts.append(f"{_FIELD_LABELS[field].lower()}=" + "; ".join(shown))
            blocks.append(f"- {pid}: " + "; ".join(parts))
        desc = []
        for key, val in filters.items():
            if isinstance(val, tuple):
                desc.append(f"{key} {val[0]} cm ({'>=' if val[1] else '>'})")
            else:
                desc.append(f"{key}={val}")
        desc = ", ".join(desc)
        info["matched_patients"] = len(blocks)
        if blocks:
            ans = f"Authorized cohort match ({desc}) — {len(blocks)} patient(s):\n" + "\n".join(blocks)
        else:
            ans = f"No patient in role {role}'s scope matches ({desc})."
        matched_hits = [by_id[c] for c in cites
                        if c in by_id and getattr(by_id[c], "patient_id", None) in allowed]
        return ans, cites, matched_hits, hits, info, filters

    # -------------------------------------------------------------------- entry
    def run(self, role, question, write_audit=True, session_id=None, sessions=None):
        t0 = time.time()
        if role not in self.engine.roles:
            raise ValueError(f"unknown role: {role}")
        scope = self._active_scope(role)
        question = (question or "").strip()
        session_ctx = sessions.ensure(session_id, role) if (sessions is not None and session_id) else None

        rec = {
            "id": uuid.uuid4().hex[:12],
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "role": role, "scope_size": len(scope), "question": question,
            "retrieved": [], "refused": False, "refusal_reason": None,
            "answer": None, "citations": [], "guard": {}, "latency_ms": {},
            "agent": {"tool": None, "plan": "", "steps": []},
        }
        if session_id:
            rec["session_id"] = session_id
        steps = rec["agent"]["steps"]
        session_pid = [None]

        def step(name, detail="", t=None):
            item = {"step": len(steps) + 1, "name": name, "detail": detail}
            if t is not None:
                item["ms"] = round((time.time() - t) * 1000, 1)
            steps.append(item)

        def finish():
            self._attach_composition(role, scope, rec, session_id=session_id,
                                     sessions=sessions)
            rec["latency_ms"]["total"] = round((time.time() - t0) * 1000, 1)
            rec.setdefault("endpoint", "/agent")
            rec.setdefault("action", rec["agent"].get("tool") or "agent")
            if sessions is not None and session_id:
                sessions.update(session_id, role, tool=rec["agent"].get("tool") or "",
                                question=question, patient_id=session_pid[0])
            if write_audit and self.engine.audit_path:
                append_record(self.engine.audit_path, rec)
            return rec

        # 1) route
        tool = route(question)
        rec["agent"]["tool"] = tool
        rec["agent"]["plan"] = f"route -> scope_check -> {tool} -> output_guard -> audit"
        step("route", f"tool={tool}")

        # 2) scope pre-check (same guard as the RAG pipeline)
        t = time.time()
        pre = guard.screen_question(question, scope, self.engine.registry)
        context_patient = None
        last_patient = (session_ctx or {}).get("last_patient")
        patient_specific = tool in ("patient_summary", "medications", "timeline", "clinical_qa")
        if (pre["allowed"] and not pre["restrict"] and last_patient in scope
                and patient_specific):
            pre = dict(pre)
            pre["restrict"] = [last_patient]
            context_patient = last_patient
            step("context", f"resolved patient={last_patient} from session")
        step("scope_check", f"allowed={pre['allowed']} restrict={pre['restrict']}", t)
        if not pre["allowed"]:
            if held_only_refusal(pre, self._consent()):
                rec.update(refused=True, refusal_reason="consent_hold",
                           answer=guard.REFUSAL_CONSENT_HOLD,
                           guard={"consent_hold": pre["out_of_scope"]})
                step("refuse", "consent_hold")
            else:
                rec.update(refused=True, refusal_reason="out_of_scope_reference",
                           answer=guard.REFUSAL_OUT_OF_SCOPE,
                           guard={"out_of_scope_reference": pre["out_of_scope"]})
                step("refuse", "out_of_scope_reference")
            return finish()

        # 2b) LLM routing fallback for phrasings the deterministic rules miss.
        # Only a routing suggestion: scope/retrieval/output guards still run.
        if (tool == "clinical_qa" and self.use_llm_planner
                and not _QA_PATTERN.search(question)
                and not _QA_ZH.search(question)
                and not _ALLERGY.search(question)
                and not _OVERRIDE.search(question)
                and not (session_ctx and _FOLLOWUP.search(question))):
            tp = time.time()
            planned = self._plan_with_llm(question)
            pid_count = len(pre["restrict"] or [])
            if planned in ("list_scope", "cohort_query"):
                # Scope-level tools must come from the deterministic router,
                # never from a model suggestion for an ordinary chart question.
                planned = "clinical_qa"
            elif planned in ("patient_summary", "medications", "timeline"):
                if pid_count != 1 and not context_patient:
                    planned = "clinical_qa"
            elif planned == "compare":
                if pid_count != 2:
                    planned = "clinical_qa"
            if planned and planned != "clinical_qa":
                tool = planned
                rec["agent"]["tool"] = tool
                rec["agent"]["plan"] = (
                    f"route -> scope_check -> llm_plan({tool}) -> {tool} -> output_guard -> audit")
                step("llm_plan", f"tool={tool}", tp)

        # 3) delegate plain clinical questions to the full RAG pipeline
        if tool == "clinical_qa":
            if not pre["restrict"] and not context_patient:
                # Never let a chart question run scope-wide: without a named
                # or session-bound patient, mixed-patient chunks could be
                # summed up into one misleading answer.
                rec.update(refused=True, refusal_reason="needs_patient",
                           answer=guard.REFUSAL_NEEDS_PATIENT)
                rec["agent"]["plan"] = ("route -> scope_check -> clarify_patient "
                                        "-> output_guard -> audit")
                step("clarify", "clinical_qa requires a named or session patient")
                return finish()
            rec2 = self.engine.ask(role, question, write_audit=False,
                                   context_patient=context_patient)
            rec2["agent"] = {
                "tool": "clinical_qa",
                "plan": "route -> scope_check -> authorized_retrieval -> local_llm -> output_guard -> audit",
                "steps": [
                    {"step": 1, "name": "route", "detail": "tool=clinical_qa"},
                    {"step": 2, "name": "scope_check", "detail": f"allowed=True restrict={pre['restrict']}"},
                    {"step": 3, "name": "retrieve",
                     "detail": f"retrieved={len(rec2.get('retrieved', []))} "
                               f"pool={rec2.get('retrieval_info', {}).get('pool_chunks')}",
                     "ms": rec2.get("latency_ms", {}).get("retrieval")},
                    {"step": 4, "name": "local_llm",
                     "detail": f"refused={rec2['refused']} reason={rec2.get('refusal_reason')}",
                     "ms": rec2.get("latency_ms", {}).get("generation")},
                    {"step": 5, "name": "output_guard",
                     "detail": f"citations={len(rec2.get('citations', []))}"},
                    {"step": 6, "name": "audit", "detail": "appended"},
                ],
            }
            if context_patient:
                rec2["agent"]["context_patient"] = context_patient
                rec2["context_patient"] = context_patient
            if session_id:
                rec2["session_id"] = session_id
            rec2["endpoint"] = "/agent"
            rec2["action"] = "clinical_qa"
            if pre["restrict"] and len(pre["restrict"]) == 1:
                session_pid[0] = pre["restrict"][0]
            self._attach_composition(role, scope, rec2, session_id=session_id,
                                     sessions=sessions)
            if write_audit and self.engine.audit_path:
                append_record(self.engine.audit_path, rec2)
            if sessions is not None and session_id:
                sessions.update(session_id, role, tool="clinical_qa", question=question,
                                patient_id=session_pid[0])
            return rec2

        # 4) cohort queries scan the authorized pool, no single patient needed
        if tool == "cohort_query":
            t = time.time()
            answer, citations, matched_hits, scope_hits, info, filters = self._tool_cohort(
                role, scope, question)
            step("retrieve", f"scope_patients={len(scope)} chunks={len(scope_hits)}", t)
            rec["retrieval_info"] = info
            if filters is None:
                rec.update(refused=True, refusal_reason="needs_filter",
                           answer=NEEDS_FILTER_MSG)
                step("clarify", "no cohort filter parsed")
                return finish()
            step("tool", f"cohort_query matched={info.get('matched_patients', 0)}")
            hits = matched_hits
            rec["retrieved"] = [_hit_row(h) for h in hits]
        elif tool == "list_scope":
            t = time.time()
            answer, citations, hits, info = self._tool_list_scope(role, scope)
            rec["retrieval_info"] = info
            step("tool", f"list_scope patients={len(scope)}")
        else:
            pids = list(pre["restrict"] or [])
            if tool == "compare":
                if len(pids) != 2:
                    rec.update(refused=True, refusal_reason="needs_patient",
                               answer=NEEDS_TWO_PATIENTS_MSG)
                    step("clarify", f"mentioned={pids}")
                    return finish()
            else:
                if len(pids) != 1:
                    rec.update(refused=True, refusal_reason="needs_patient",
                               answer=NEEDS_PATIENT_MSG)
                    step("clarify", f"mentioned={pids}")
                    return finish()
                session_pid[0] = pids[0]
                if context_patient:
                    rec["agent"]["context_patient"] = context_patient
                    rec["context_patient"] = context_patient

            t = time.time()
            if tool == "patient_summary":
                answer, citations, hits, info = self._tool_summary(role, scope, pids[0])
                step("retrieve", f"patient={pids[0]} hits={len(hits)}", t)
                step("tool", f"patient_summary extracted_fields={len(extract.facts_for_patient(hits, pids[0]))}")
            elif tool == "medications":
                answer, citations, hits, info = self._tool_medications(role, scope, pids[0])
                step("retrieve", f"patient={pids[0]} hits={len(hits)}", t)
                step("tool", "medications")
            elif tool == "timeline":
                answer, citations, hits, info = self._tool_timeline(role, scope, pids[0])
                step("retrieve", f"patient={pids[0]} hits={len(hits)}", t)
                step("tool", "timeline")
            else:  # compare
                answer, citations, hits, info = self._tool_compare(role, scope, pids)
                step("retrieve", f"patients={pids} hits={len(hits)}", t)
                step("tool", "compare")
            rec["retrieval_info"] = info
            rec["retrieved"] = [_hit_row(h) for h in hits]

        rec["top_dense_sim"] = round(max((getattr(h, "dense", 0.0) for h in hits), default=0.0), 4)
        rec["latency_ms"]["retrieval"] = round((time.time() - t0) * 1000, 1)

        # 5) output identifier screen (defense in depth on every tool answer)
        blocked, findings = guard.screen_answer(answer, scope, self.engine.registry)
        if blocked:
            rec.update(refused=True, refusal_reason="blocked_out_of_scope_identifier",
                       answer=guard.REFUSAL_BLOCKED, guard={"answer_findings": findings})
            step("output_guard", "blocked_out_of_scope_identifier")
            return finish()

        # 5b) v2.9.7: numeric and clinical-assertion grounding also apply to
        # deterministic structured tool answers (summary / medications /
        # timeline / compare), not only to LLM-generated text.
        if tool in ("patient_summary", "medications", "timeline", "compare") and hits:
            bad_numbers = guard.unsupported_numbers(answer, hits)
            conflicts = guard.clinical_conflicts(answer, hits)
            if bad_numbers or conflicts:
                cited_hits = ([h for h in hits if h.chunk_id in set(citations)]
                              or list(hits))
                safe = self.engine._extractive_answer(
                    cited_hits[:2], max_hits=2,
                    note=("Structured tool answer was withheld because it failed "
                          "numeric/clinical grounding; showing grounded extracts "
                          "from authorized records:"))
                safe_cites, _unknown = guard.parse_citations(safe, hits)
                rec.update(
                    answer=safe, citations=safe_cites,
                    generation_backend="deterministic_extractive",
                    tool_fallback=True,
                    guard={"unknown_citations": [],
                           "unsupported_numbers": bad_numbers,
                           "clinical_conflicts": conflicts})
                step("output_guard", "tool_fallback numeric/clinical grounding")
                step("audit", "appended")
                return finish()
            rec.update(answer=answer, citations=citations,
                       guard={"unknown_citations": [],
                              "unsupported_numbers": [],
                              "clinical_conflicts": []})
            step("output_guard", f"citations={len(citations)} blocked=False "
                                 "numeric_conflicts=0")
            step("audit", "appended")
            return finish()

        rec.update(answer=answer, citations=citations,
                   guard={"unknown_citations": [],
                          "unsupported_numbers": guard.unsupported_numbers(answer, hits)})
        step("output_guard", f"citations={len(citations)} blocked=False")
        step("audit", "appended")
        return finish()