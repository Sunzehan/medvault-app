"""De-identified FHIR R4 chart export for MedVault.

Maps the structured, citation-backed chart extracted from a patient's
authorized de-identified chunks into a small FHIR R4 ``Bundle`` of type
``collection``:

* ``Patient`` (synthetic patient id only, no names/identifiers)
* ``Condition`` per extracted diagnosis
* ``MedicationStatement`` per extracted medication
* ``Observation`` for laboratory values, lesion size and lesion side
* ``Encounter`` per extracted visit date

Every resource carries a citation note pointing back to the source chunk id
and document id.  The serialized bundle is scanned again for direct identifiers
before it is returned; export fails closed if any residual pattern is found.
"""
import json
import re
import uuid
from datetime import datetime, timezone

from .privacy import scan_pii

_LAB_RX = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9 _/%().-]{0,47}?)\s+"
    r"(-?\d+(?:\.\d+)?)\s*([A-Za-z%/µμ^0-9.-]*)\s*$")
_ISO_DATE_RX = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_DEO_ID_TAG = [{
    "system": "https://medvault.local/fhir/tags",
    "code": "de-identified",
    "display": "De-identified export",
}]
_CONFIDENTIALITY = [{
    "system": "http://terminology.hl7.org/CodeSystem/v3-Confidentiality",
    "code": "R",
    "display": "Restricted",
}]
_CITATION_SYSTEM = "https://medvault.local/fhir/citation"


def _meta():
    return {"tag": [dict(x) for x in _DEO_ID_TAG]}


def _cite(entry):
    cid = entry.get("chunk_id") or ""
    doc = entry.get("doc_id") or ""
    if not cid:
        return None
    return f"MedVault citation [{cid}]" + (f" (doc {doc})" if doc else "")


def _note(entry):
    c = _cite(entry)
    return [{"text": c}] if c else []


def _citation_extension(entry):
    cid = entry.get("chunk_id")
    if not cid:
        return []
    return [{"url": f"{_CITATION_SYSTEM}/chunk", "valueString": str(cid)}] + (
        [{"url": f"{_CITATION_SYSTEM}/doc", "valueString": str(entry.get("doc_id"))}]
        if entry.get("doc_id") else [])


def _dedupe_entries(entries):
    """Keep the first value per case-insensitive text, merging citations."""
    grouped = {}
    order = []
    for e in entries or []:
        val = " ".join(str(e.get("value") or "").split())
        if not val:
            continue
        key = val.lower()
        if key not in grouped:
            grouped[key] = {"value": val, "citations": [], "chunk_ids": []}
            order.append(key)
        cid = e.get("chunk_id")
        if cid and cid not in grouped[key]["chunk_ids"]:
            grouped[key]["chunk_ids"].append(cid)
            grouped[key]["citations"].append(_cite(e))
    return [grouped[k] for k in order]


def build_fhir_bundle(role, patient_id, chart, registry_rows=None,
                      generated_utc=None):
    """Build a de-identified FHIR R4 Bundle from an authorized chart dict.

    Returns ``(bundle, meta)`` where ``meta`` contains resource counts, the
    source chunks used in the audit record and the residual PII scan summary.
    """
    generated = generated_utc or datetime.now(timezone.utc).isoformat(timespec="seconds")
    patient_ref = f"Patient/{patient_id}"
    fields = chart.get("fields") or {}
    chunks = chart.get("chunks") or []
    chunk_ids = {c.get("chunk_id"): {
        "chunk_id": c.get("chunk_id"),
        "doc_id": c.get("doc_id"),
        "patient_id": c.get("patient_id") or patient_id,
    } for c in chunks if c.get("chunk_id")}
    entries = []
    used_citations = set()
    counts = {"Patient": 1, "Condition": 0, "MedicationStatement": 0,
              "Observation": 0, "Encounter": 0}

    def add(resource, citation_texts):
        for c in citation_texts:
            if c and "[" in c and "]" in c:
                cid = c.split("[", 1)[1].split("]", 1)[0]
                if cid in chunk_ids:
                    used_citations.add(cid)
        resource.setdefault("meta", _meta())
        entries.append({"fullUrl": f"urn:uuid:{uuid.uuid4()}",
                        "resource": resource})

    patient = {
        "resourceType": "Patient",
        "id": patient_id,
        "meta": {"tag": [dict(x) for x in _DEO_ID_TAG],
                 "security": [dict(x) for x in _CONFIDENTIALITY]},
        "identifier": [{
            "system": "https://medvault.local/fhir/synthetic-patient-id",
            "value": patient_id,
        }],
    }
    entries.append({"fullUrl": f"urn:uuid:{uuid.uuid4()}", "resource": patient})

    # Conditions -----------------------------------------------------------
    for i, item in enumerate(_dedupe_entries(fields.get("diagnosis")), 1):
        res = {
            "resourceType": "Condition",
            "id": f"cond-{i}",
            "subject": {"reference": patient_ref},
            "code": {"text": item["value"]},
            "note": [{"text": c} for c in item["citations"] if c],
            "extension": [{"url": f"{_CITATION_SYSTEM}/chunks",
                           "valueString": ",".join(item["chunk_ids"])}]
                         if item["chunk_ids"] else [],
        }
        counts["Condition"] += 1
        add(res, item["citations"])

    # Medications ----------------------------------------------------------
    for i, item in enumerate(_dedupe_entries(fields.get("drug")), 1):
        res = {
            "resourceType": "MedicationStatement",
            "id": f"med-{i}",
            "status": "unknown",
            "subject": {"reference": patient_ref},
            "medicationCodeableConcept": {"text": item["value"]},
            "note": [{"text": c} for c in item["citations"] if c],
            "extension": [{"url": f"{_CITATION_SYSTEM}/chunks",
                           "valueString": ",".join(item["chunk_ids"])}]
                         if item["chunk_ids"] else [],
        }
        counts["MedicationStatement"] += 1
        add(res, item["citations"])

    # Laboratory observations ---------------------------------------------
    obs_n = 0
    seen_obs = set()
    for entry in fields.get("lab") or []:
        raw = " ".join(str(entry.get("value") or "").split())
        if not raw:
            continue
        key = (raw.lower(), entry.get("chunk_id"))
        if key in seen_obs:
            continue
        seen_obs.add(key)
        obs_n += 1
        notes = _note(entry)
        res = {
            "resourceType": "Observation",
            "id": f"obs-{obs_n}",
            "status": "final",
            "category": [{"coding": [{
                "system": "http://terminology.hl7.org/CodeSystem/observation-category",
                "code": "laboratory", "display": "Laboratory"}]}],
            "subject": {"reference": patient_ref},
            "note": notes,
            "extension": _citation_extension(entry),
        }
        m = _LAB_RX.match(raw)
        if m:
            name, num, unit = m.group(1).strip(), m.group(2), m.group(3).strip()
            try:
                num_val = float(num)
                if num_val.is_integer():
                    num_val = int(num_val)
            except ValueError:
                num_val = num
            res["code"] = {"text": name}
            res["valueQuantity"] = {"value": num_val, "unit": unit or "1"}
        else:
            res["code"] = {"text": raw}
            res["valueString"] = raw
        counts["Observation"] += 1
        add(res, [notes[0]["text"]] if notes else [])

    # Lesion size & side observations -------------------------------------
    for field, label in (("size", "Lesion size"), ("side", "Lesion side")):
        for entry in fields.get(field) or []:
            raw = " ".join(str(entry.get("value") or "").split())
            if not raw:
                continue
            obs_n += 1
            notes = _note(entry)
            res = {
                "resourceType": "Observation",
                "id": f"obs-{obs_n}",
                "status": "final",
                "category": [{"coding": [{
                    "system": "https://medvault.local/fhir/observation-category",
                    "code": "chart-review", "display": "Chart review"}]}],
                "code": {"text": label},
                "subject": {"reference": patient_ref},
                "valueString": raw,
                "note": notes,
                "extension": _citation_extension(entry),
            }
            counts["Observation"] += 1
            add(res, [notes[0]["text"]] if notes else [])

    # Visits ---------------------------------------------------------------
    enc_n = 0
    seen_enc = set()
    for entry in fields.get("visit") or []:
        raw = " ".join(str(entry.get("value") or "").split())
        if not raw:
            continue
        key = (raw.lower(), entry.get("chunk_id"))
        if key in seen_enc:
            continue
        seen_enc.add(key)
        enc_n += 1
        notes = _note(entry)
        res = {
            "resourceType": "Encounter",
            "id": f"enc-{enc_n}",
            "status": "finished",
            "class": {
                "system": "http://terminology.hl7.org/CodeSystem/v3-ActCode",
                "code": "AMB", "display": "ambulatory",
            },
            "subject": {"reference": patient_ref},
            "note": notes,
            "extension": _citation_extension(entry),
        }
        if _ISO_DATE_RX.match(raw):
            res["period"] = {"start": raw}
        else:
            res["serviceType"] = {"text": raw}
        counts["Encounter"] += 1
        add(res, [notes[0]["text"]] if notes else [])

    bundle = {
        "resourceType": "Bundle",
        "id": f"medvault-chart-{patient_id}",
        "type": "collection",
        "timestamp": generated,
        "meta": {
            "profile": ["https://medvault.local/fhir/StructureDefinition/deidentified-chart-bundle"],
            "tag": [dict(x) for x in _DEO_ID_TAG],
            "security": [dict(x) for x in _CONFIDENTIALITY],
            "source": f"MedVault local clinical assistant · role {role}",
        },
        "entry": entries,
    }

    pii = scan_pii([json.dumps(bundle, ensure_ascii=False)], registry_rows or [])
    meta = {
        "n_resources": len(entries),
        "by_resource": counts,
        "citations": sorted(used_citations),
        "chunks": [chunk_ids[c] for c in sorted(used_citations)],
        "pii_scan": {"ok": bool(pii.get("ok")), "total_hits": int(pii.get("total_hits") or 0),
                     "n_texts": int(pii.get("n_texts") or 0),
                     "by_kind": pii.get("by_kind") or {}},
        "generated_utc": generated,
    }
    if not pii.get("ok"):
        raise ValueError("FHIR export failed residual direct-identifier scan")
    return bundle, meta


# ---------------------------------------------------------------------------
# FHIR R4 import: Bundle/resources -> de-identified-ready clinical note
# ---------------------------------------------------------------------------

MAX_FHIR_ENTRIES = 200
MAX_FHIR_FIELD_CHARS = 240
MAX_FHIR_NOTE_CHARS = 12000
_LESION_SIZE_LABELS = {"lesion size", "lesion_size", "size", "tumor size", "mass size"}
_LESION_SIDE_LABELS = {"lesion side", "lesion_side", "side", "laterality",
                       "lesion laterality"}
_MEDICATION_RESOURCE_TYPES = ("MedicationStatement", "MedicationRequest",
                              "MedicationAdministration")
_DATE_RX = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)")


def _clean_text(value, max_chars=MAX_FHIR_FIELD_CHARS):
    if value is None or isinstance(value, (dict, list, bool)):
        return ""
    text = str(value).replace("\r", " ").replace("\n", " ")
    text = re.sub(r"[\x00-\x1f\x7f]", " ", text)
    text = " ".join(text.split())
    if len(text) > max_chars:
        text = text[:max_chars].rstrip()
    return text


def _code_text(obj):
    if not isinstance(obj, dict):
        return ""
    text = _clean_text(obj.get("text"))
    if text:
        return text
    for coding in obj.get("coding") or []:
        if isinstance(coding, dict):
            text = _clean_text(coding.get("display")) or _clean_text(coding.get("code"))
            if text:
                return text
    return ""


def _format_number(value):
    if isinstance(value, bool):
        return ""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return ""
        if value.is_integer():
            return str(int(value))
        return format(value, ".12g")
    return ""


def _quantity_text(quantity):
    if not isinstance(quantity, dict):
        return ""
    num = _format_number(quantity.get("value"))
    if not num:
        return ""
    unit = _clean_text(quantity.get("unit") or quantity.get("code"), 40)
    return f"{num} {unit}".strip()


def _observation_value(obs):
    if not isinstance(obs, dict):
        return ""
    for key in ("valueQuantity",):
        val = _quantity_text(obs.get(key))
        if val:
            return val
    if obs.get("valueString") is not None:
        val = _clean_text(obs.get("valueString"))
        if val:
            return val
    if obs.get("valueCodeableConcept") is not None:
        val = _code_text(obs.get("valueCodeableConcept"))
        if val:
            return val
    if obs.get("valueInteger") is not None:
        val = _format_number(obs.get("valueInteger"))
        if val:
            return val
    if isinstance(obs.get("valueBoolean"), bool):
        return "true" if obs.get("valueBoolean") else "false"
    if obs.get("valueDateTime") is not None:
        return _clean_text(obs.get("valueDateTime"), 60)
    return ""


def _medication_text(res):
    codeable = res.get("medicationCodeableConcept")
    text = _code_text(codeable)
    if text:
        return text
    med = res.get("medication")
    if isinstance(med, dict):
        text = _code_text(med)
        if text:
            return text
    return ""


def _add_unique(bucket, seen, text):
    text = _clean_text(text)
    if not text:
        return False
    key = text.lower()
    if key in seen:
        return False
    seen.add(key)
    bucket.append(text)
    return True


_PATIENT_REF_RX = re.compile(
    r"(?:^|/)Patient/([^/?#]+)(?:/_history/[^/?#]+)?$")


def _patient_id_from_reference(ref, fullurl_to_pid, declared_ids):
    """Resolve a FHIR subject.reference to the patient id it points at."""
    text = _clean_text(ref, 240)
    if not text:
        return ""
    if text in fullurl_to_pid:
        return fullurl_to_pid[text]
    match = _PATIENT_REF_RX.search(text)
    if match:
        return match.group(1)
    if "/" not in text and ":" not in text and text in declared_ids:
        return text
    return ""


def build_note_from_fhir_bundle(bundle, expected_patient_id=None):
    """Convert a FHIR R4 Bundle (or single clinical resource) into note text.

    Only clinical fields are copied into the generated note: diagnosis text,
    medication names, numeric/lab observations, lesion size/side and visit
    dates.  ``Patient`` demographics/identifiers and all unrelated resource
    types are deliberately skipped so the note can pass through the same
    de-identification, residual-PII scan and indexing pipeline as any other
    note.

    When ``expected_patient_id`` is supplied (the target chart for an API
    import), the payload must explicitly identify that same patient through a
    ``Patient.id`` or ``subject.reference`` (or be impossible to attribute to
    another patient).  This prevents a valid single-patient Bundle for one
    patient from being written into another patient's chart.  Returns
    ``(note_text, intake_meta)``.
    """
    if not isinstance(bundle, dict):
        raise ValueError("FHIR payload must be a JSON object")
    expected_pid = _clean_text(expected_patient_id, 80).strip() if expected_patient_id is not None else ""
    resource_type = _clean_text(bundle.get("resourceType"), 80)
    if resource_type == "Bundle":
        raw_entries = bundle.get("entry")
        if raw_entries is None:
            raw_entries = []
        if not isinstance(raw_entries, list):
            raise ValueError("FHIR Bundle.entry must be a list")
        resources = []
        full_urls = []
        malformed_entries = 0
        for item in raw_entries:
            if isinstance(item, dict) and isinstance(item.get("resource"), dict):
                resources.append(item["resource"])
                full_urls.append(_clean_text(item.get("fullUrl"), 240))
            else:
                malformed_entries += 1
        if len(resources) > MAX_FHIR_ENTRIES:
            raise ValueError(
                f"FHIR bundle has too many resources (maximum {MAX_FHIR_ENTRIES})")
        source_type = "Bundle"
    elif resource_type and re.fullmatch(r"[A-Za-z][A-Za-z0-9]{1,63}", resource_type):
        resources = [bundle]
        full_urls = [""]
        malformed_entries = 0
        source_type = resource_type
    else:
        raise ValueError(
            "expected a FHIR R4 resource or Bundle with a valid resourceType")

    # Fail closed on multi-patient payloads: this import targets exactly one
    # authorized patient_id, so a Bundle that carries clinical resources for
    # two different subject references (or several Patient resources) must not
    # be flattened into one patient's chart.
    patient_resource_ids = []
    declared_patient_ids = []
    for idx, res in enumerate(resources):
        rtype = _clean_text(res.get("resourceType"), 80)
        if rtype != "Patient":
            continue
        pid = _clean_text(res.get("id"), 80)
        patient_resource_ids.append(pid or f"__anonymous_patient_{len(patient_resource_ids)}")
        if pid:
            declared_patient_ids.append(pid)
    if len(set(patient_resource_ids)) > 1:
        raise ValueError(
            "FHIR payload contains multiple Patient resources; "
            "split the Bundle by patient before importing")
    subject_refs = set()
    for res in resources:
        rtype = _clean_text(res.get("resourceType"), 80)
        if rtype not in (("Condition", "Observation", "Encounter") + _MEDICATION_RESOURCE_TYPES):
            continue
        subject = res.get("subject")
        if not isinstance(subject, dict):
            continue
        ref = _clean_text(subject.get("reference"), 240)
        if ref:
            subject_refs.add(ref)
    if len(subject_refs) > 1:
        raise ValueError(
            "FHIR payload contains clinical resources for multiple subject "
            "references; split the Bundle by patient before importing")
    n_distinct_subjects = len(subject_refs)

    diagnoses, meds, labs, sizes, sides, visits = [], [], [], [], [], []
    seen = {k: set() for k in ("diagnoses", "meds", "labs", "sizes", "sides", "visits")}
    ignored_counts = {}
    skipped_fields = {}
    patient_skipped = 0
    if malformed_entries:
        ignored_counts["malformed_entry"] = malformed_entries

    def skip_field(name):
        skipped_fields[name] = skipped_fields.get(name, 0) + 1

    for res in resources:
        rtype = _clean_text(res.get("resourceType"), 80) or "unknown"
        if rtype == "Patient":
            # Patient.name / identifier / telecom / address are intentionally
            # never read or copied.
            patient_skipped += 1
            continue
        if rtype == "Condition":
            text = _code_text(res.get("code"))
            if not _add_unique(diagnoses, seen["diagnoses"], text):
                skip_field("conditions")
        elif rtype in _MEDICATION_RESOURCE_TYPES:
            text = _medication_text(res)
            if not _add_unique(meds, seen["meds"], text):
                skip_field("medications")
        elif rtype == "Observation":
            code = _code_text(res.get("code"))
            code_key = code.lower().strip()
            raw_value = _observation_value(res)
            if code_key in _LESION_SIZE_LABELS:
                if not _add_unique(sizes, seen["sizes"], raw_value):
                    skip_field("lesion_size")
            elif code_key in _LESION_SIDE_LABELS:
                v = raw_value.lower()
                if "bilateral" in v:
                    side_line = "Bilateral involvement"
                elif "right" in v:
                    side_line = "Lesion on the right"
                elif "left" in v:
                    side_line = "Lesion on the left"
                else:
                    side_line = ""
                if not _add_unique(sides, seen["sides"], side_line):
                    skip_field("lesion_side")
            else:
                if not code or not raw_value:
                    skip_field("observations")
                    continue
                if code_key and code_key in raw_value.lower():
                    lab_text = raw_value
                else:
                    lab_text = f"{code} {raw_value}"
                if not _add_unique(labs, seen["labs"], lab_text):
                    skip_field("labs")
        elif rtype == "Encounter":
            period = res.get("period") if isinstance(res.get("period"), dict) else {}
            start = _clean_text(period.get("start"), 80)
            service = _code_text(res.get("serviceType"))
            m = _DATE_RX.search(start) or _DATE_RX.search(service)
            if m:
                if not _add_unique(visits, seen["visits"], m.group(1)):
                    skip_field("encounters")
            else:
                skip_field("encounters")
        else:
            ignored_counts[rtype] = ignored_counts.get(rtype, 0) + 1

    if not any((diagnoses, meds, labs, sizes, sides, visits)):
        raise ValueError(
            "FHIR payload contains no importable clinical fields "
            "(Condition, MedicationStatement/MedicationRequest, Observation or Encounter)")

    # Bind the payload to the target chart.  FullUrl mappings let Bundles
    # whose subject.reference is a urn:uuid still resolve to the included
    # Patient resource; references to any other patient fail closed.
    fullurl_to_pid = {}
    for idx, res in enumerate(resources):
        rtype = _clean_text(res.get("resourceType"), 80)
        pid = _clean_text(res.get("id"), 80)
        if rtype == "Patient" and pid and full_urls[idx]:
            fullurl_to_pid[full_urls[idx]] = pid
    declared_unique = set(declared_patient_ids)
    resolved_subject_ids, unresolved_subject_refs = {}, []
    for ref in sorted(subject_refs):
        sid = _patient_id_from_reference(ref, fullurl_to_pid, declared_unique)
        if sid:
            resolved_subject_ids[ref] = sid
        else:
            unresolved_subject_refs.append(ref)
    resolved_subject_set = set(resolved_subject_ids.values())
    if declared_unique and resolved_subject_set and declared_unique != resolved_subject_set:
        raise ValueError(
            "FHIR Patient resource id does not match the clinical resource "
            "subject reference; correct or split the Bundle before importing")
    identity_checked = False
    if expected_pid:
        if unresolved_subject_refs:
            raise ValueError(
                f"FHIR subject reference cannot be matched to target patient_id "
                f"'{expected_pid}'; use Patient/{expected_pid} or a Patient "
                f"fullUrl in the same Bundle")
        candidate_ids = declared_unique | resolved_subject_set
        if not candidate_ids:
            raise ValueError(
                f"FHIR payload does not identify a patient; include a Patient "
                f"resource with id '{expected_pid}' or subject.reference "
                f"'Patient/{expected_pid}'")
        if candidate_ids != {expected_pid}:
            found = ", ".join(sorted(candidate_ids))
            raise ValueError(
                f"FHIR payload is for patient(s) {found}, not target patient_id "
                f"'{expected_pid}'")
        identity_checked = True
    identity_sources = []
    if declared_unique:
        identity_sources.append("patient_resource")
    if resolved_subject_set:
        identity_sources.append("subject_reference")

    lines = ["Clinical note imported from FHIR R4 bundle."]
    lines.extend(f"Diagnosis: {x}." for x in diagnoses)
    lines.extend(f"Treatment plan includes {x}." for x in meds)
    lines.extend(f"Visit date: {x}." for x in visits)
    lines.extend(f"Lesion size: {x}." for x in sizes)
    lines.extend(f"{x}." for x in sides)
    lines.extend(f"Lab summary: {x}." for x in labs)
    note = "\n".join(lines)
    if len(note) > MAX_FHIR_NOTE_CHARS:
        raise ValueError(
            f"FHIR payload expands to a note longer than {MAX_FHIR_NOTE_CHARS} characters")
    field_counts = {
        "diagnoses": len(diagnoses),
        "medications": len(meds),
        "labs": len(labs),
        "lesion_size": len(sizes),
        "lesion_side": len(sides),
        "encounters": len(visits),
    }
    meta = {
        "source_resource_type": source_type,
        "n_entries": len(resources),
        "field_counts": field_counts,
        "n_fields": sum(field_counts.values()),
        "ignored_counts": ignored_counts,
        "skipped_fields": skipped_fields,
        "patient_resources_skipped": patient_skipped,
        "patient_identity_skipped": bool(patient_skipped),
        "n_distinct_subjects": n_distinct_subjects,
        "identity_checked": identity_checked,
        "expected_patient_id": expected_pid or None,
        "identity_sources": identity_sources,
        "resolved_subject_ids": sorted(resolved_subject_set),
        "n_unresolved_subject_refs": len(unresolved_subject_refs),
        "generated_chars": len(note),
    }
    return note, meta