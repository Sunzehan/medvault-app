"""Role -> authorized patient scope.

A role is a care team identity. Its scope is the set of patient ids the role is
allowed to see. Authorization is enforced per chunk at retrieval time
(pre-retrieval filtering), so a role can never receive chunks of patients
outside its scope.

`roles.json` is generated deterministically from the patient roster in
data_v2/facts.json (six care teams of 50 patients each for the 300-patient
corpus) and is shipped with the app for reproducibility.
"""
import json
from pathlib import Path

from . import paths

N_ROLES = 6


def default_roles(patient_ids):
    pids = sorted(patient_ids)
    n = len(pids)
    size = (n + N_ROLES - 1) // N_ROLES
    roles = {}
    for i in range(N_ROLES):
        chunk = pids[i * size:(i + 1) * size]
        if not chunk:
            break
        letter = chr(ord("a") + i)
        roles[f"team_{letter}"] = {
            "label": f"Care Team {letter.upper()}",
            "patients": chunk,
        }
    return {"version": 1, "source": "data_v2 facts.json patient ids", "roles": roles}


def write_roles(patient_ids, path=None):
    p = Path(path) if path else paths.ROLES_FILE
    data = default_roles(patient_ids)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


def load_roles(path=None):
    """Return (roles_map, raw). roles_map: {role_name: set(patient_ids)}."""
    p = Path(path) if path else paths.ROLES_FILE
    raw = json.loads(Path(p).read_text(encoding="utf-8"))
    roles = {name: set(spec["patients"]) for name, spec in raw["roles"].items()}
    return roles, raw