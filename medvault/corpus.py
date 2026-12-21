"""Corpus loading and the patient-identifier registry used by the guards."""
import json
import re
from collections import defaultdict
from pathlib import Path


def load_jsonl(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def load_notes(data_dir):
    return load_jsonl(Path(data_dir) / "notes.jsonl")


def load_facts(data_dir):
    return json.loads((Path(data_dir) / "facts.json").read_text(encoding="utf-8"))


def load_registry(data_dir):
    return json.loads((Path(data_dir) / "registry.json").read_text(encoding="utf-8"))


def load_qa(data_dir):
    return load_jsonl(Path(data_dir) / "qa.jsonl")


def patient_ids(facts):
    return sorted(facts.keys())


class RegistryIndex:
    """Identifier lookup derived from the synthetic-PII registry.

    Every document carries its own synthetic patient header (name, SSN, DOB,
    phone, address) tied to a patient id. The registry maps all of them back to
    the patient, which lets the guards
      * detect that a question explicitly refers to an out-of-scope patient, and
      * detect that an answer text contains an identifier of an out-of-scope
        patient (defense-in-depth output screen).
    """

    PID_RX = re.compile(r"\bp\d{3,}\b")
    UNKNOWN_PID_RX = re.compile(
        r"\b(?=[a-z0-9-]*\d)(?:mrn|pt|patient)[-_][a-z0-9][a-z0-9-]*\b"
        r"|\bmrn[-_ ]?\d{2,}\b", re.I)

    def __init__(self, registry_rows):
        self.rows = registry_rows
        self.by_patient = defaultdict(list)
        self._name_patterns = []  # (patient_id, name, compiled lower-case regex)
        self._ident_values = []   # (patient_id, kind, lower-case value)
        for r in registry_rows:
            pid = r["patient_id"]
            self.by_patient[pid].append(r)
            name = str(r["name"]).strip().lower()
            self._name_patterns.append(
                (pid, name, re.compile(r"\b" + re.escape(name) + r"\b")))
            for kind in ("ssn", "dob", "phone", "address"):
                v = str(r.get(kind, "")).strip().lower()
                if v:
                    self._ident_values.append((pid, kind, v))
        self._known_map = {}
        self._known_patterns = []
        self.register_known_patients(list(self.by_patient))

    def register_known_patients(self, patient_ids):
        """Register patient ids from roles even if they are not in the PII registry.

        The synthetic corpus uses pNNNN ids, but real deployments / arbitrary
        notes use identifiers such as ``MRN-1042`` or ``card_07``.  Registering
        the authorized role ids lets the pre-check and output guard detect
        cross-scope references to them as well.
        """
        changed = False
        for pid in patient_ids or []:
            pid = str(pid).strip()
            if len(pid) < 2:
                continue
            low = pid.lower()
            if low not in self._known_map:
                self._known_map[low] = pid
                changed = True
        if changed or not self._known_patterns:
            ordered = sorted(self._known_map.items(), key=lambda kv: -len(kv[0]))
            self._known_patterns = [
                (orig, re.compile(r"(?<![a-z0-9])" + re.escape(low) + r"(?![a-z0-9])"))
                for low, orig in ordered
            ]

    def patients_mentioned(self, text):
        """Patient ids explicitly referenced by id (pNNNN / registered id) or name."""
        t = (text or "").lower()
        out = set()
        for m in self.PID_RX.finditer(t):
            raw = m.group(0)
            out.add(self._known_map.get(raw, raw))
        for m in self.UNKNOWN_PID_RX.finditer(text or ""):
            tok = m.group(0)
            out.add(self._known_map.get(tok.lower(), tok))
        for pid, rx in self._known_patterns:
            if rx.search(t):
                out.add(pid)
        for pid, _name, rx in self._name_patterns:
            if rx.search(t):
                out.add(pid)
        return out

    def out_of_scope_hits(self, text, scope):
        """Identifiers in `text` that belong to patients outside `scope`."""
        t = (text or "").lower()
        findings = []

        def add(pid, kind, value):
            item = {"patient_id": pid, "kind": kind, "value": value}
            if item not in findings:
                findings.append(item)

        for m in self.PID_RX.finditer(t):
            raw = m.group(0)
            pid = self._known_map.get(raw, raw)
            if pid not in scope:
                add(pid, "patient_id", pid)
        scope_lower = {str(s).lower() for s in scope}
        for m in self.UNKNOWN_PID_RX.finditer(t):
            tok = m.group(0)
            known = self._known_map.get(tok.lower())
            if known is not None:
                if known in scope:
                    continue
                add(known, "patient_id", known.lower())
            elif tok.lower() not in scope_lower:
                add(tok, "patient_id", tok.lower())
        for pid, rx in self._known_patterns:
            if pid in scope:
                continue
            if rx.search(t):
                add(pid, "patient_id", pid.lower())
        for pid, kind, val in self._ident_values:
            if pid in scope:
                continue
            if val and val in t:
                add(pid, kind, val)
        for pid, name, rx in self._name_patterns:
            if pid in scope:
                continue
            if rx.search(t):
                add(pid, "name", name)
        return findings

    def names_by_patient(self, pid):
        return [r["name"] for r in self.by_patient.get(pid, [])]