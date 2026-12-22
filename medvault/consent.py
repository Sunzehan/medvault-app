"""Patient-level AI-processing holds (consent restrictions).

A hold is an operator-controlled, persistent restriction that excludes one
patient from every AI/RAG path in MedVault: chat/agent, cohort search, chart,
handoff, FHIR export, consult creation/redemption, retrieval lab, live
ingestion/preview and the Knowledge Library ``/search`` adapter.  The nominal
role scope stays intact (so historical audit records still verify), while the
effective scope is computed as ``nominal_scope - held_patients``.

Holds may be indefinite (default) or carry a bounded ``ttl_minutes`` window.
When a timed hold expires it is automatically retired into the hold history
(``event="expire"``), the patient returns to the effective scope, and the
transition is visible through ``summary``/``expired`` plus the audit log.

Holds are managed only through operator-authenticated API endpoints and every
hold/release/expiry event is visible in the hash-chained audit surface.
"""
import json
import os
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

_PATIENT_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
MIN_TTL_MINUTES = 1
MAX_TTL_MINUTES = 10080  # 7 days


def _now_utc():
    return datetime.now(timezone.utc)


def _iso(dt):
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _now_iso(dt=None):
    return _iso(dt or _now_utc())


def _parse_iso(value):
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _validate_patient_id(patient_id):
    pid = str(patient_id or "").strip()
    if not pid or not _PATIENT_ID_RE.match(pid):
        raise ValueError("invalid patient_id (use 1-80 chars: letters, digits, . _ : -)")
    return pid


def _clean_reason(reason):
    text = " ".join(str(reason or "").split())
    if len(text) < 3:
        raise ValueError("reason is required (at least 3 characters)")
    if len(text) > 240:
        raise ValueError("reason is too long (maximum 240 characters)")
    return text


def _clean_ttl(ttl_minutes):
    """Return a validated whole-minute TTL or ``None`` (indefinite hold)."""
    if ttl_minutes is None:
        return None
    if isinstance(ttl_minutes, bool):
        raise ValueError("ttl_minutes must be a whole number of minutes")
    if isinstance(ttl_minutes, str):
        raw = ttl_minutes.strip()
        if not re.fullmatch(r"[0-9]+", raw):
            raise ValueError("ttl_minutes must be a whole number of minutes")
        ttl = int(raw)
    elif isinstance(ttl_minutes, float):
        if not ttl_minutes.is_integer():
            raise ValueError("ttl_minutes must be a whole number of minutes")
        ttl = int(ttl_minutes)
    elif isinstance(ttl_minutes, int):
        ttl = ttl_minutes
    else:
        raise ValueError("ttl_minutes must be a whole number of minutes")
    if ttl < MIN_TTL_MINUTES or ttl > MAX_TTL_MINUTES:
        raise ValueError(
            f"ttl_minutes must be between {MIN_TTL_MINUTES} and {MAX_TTL_MINUTES}")
    return ttl


def _copy_entry(entry):
    out = dict(entry)
    return out


class ConsentStore:
    """Persistent patient-level AI-processing hold registry.

    File format (optional path)::

        {"version": 1, "holds": {patient_id: {...}}, "history": [{...}]}

    Only metadata is stored: patient id, reason, actor label and timestamps.
    No note text or clinical values are copied into the hold registry.
    """

    def __init__(self, path=None, max_history=200, clock=None):
        self._lock = threading.RLock()
        self._holds = {}
        self._history = []
        self.path = str(path) if path else None
        self.max_history = max(10, int(max_history))
        self._clock = clock
        self._expire_hook = None
        if self.path:
            self._load_locked()

    def set_expire_hook(self, hook):
        """Register a best-effort callback invoked with newly expired holds."""
        with self._lock:
            self._expire_hook = hook if callable(hook) else None

    def _now(self):
        if self._clock is not None:
            dt = self._clock()
        else:
            dt = _now_utc()
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    def _load_locked(self):
        if not self.path:
            return
        p = Path(self.path)
        if not p.exists():
            return
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
            holds = obj.get("holds", {}) if isinstance(obj, dict) else {}
            if isinstance(holds, dict):
                for pid, entry in holds.items():
                    if isinstance(entry, dict) and _PATIENT_ID_RE.match(str(pid)):
                        self._holds[str(pid)] = dict(entry)
            hist = obj.get("history", []) if isinstance(obj, dict) else []
            if isinstance(hist, list):
                self._history = [dict(x) for x in hist if isinstance(x, dict)][-self.max_history:]
        except Exception:
            self._holds = {}
            self._history = []

    def _save_locked(self):
        if not self.path:
            return
        p = Path(self.path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        payload = {
            "version": 1,
            "holds": self._holds,
            "history": self._history[-self.max_history:],
        }
        tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                       encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, p)

    @staticmethod
    def _entry_live(entry, now):
        expires = _parse_iso((entry or {}).get("expires_utc"))
        if expires is None:
            return True
        return now < expires

    def _expire_locked(self, now):
        """Retire all timed holds whose expiry instant has passed."""
        retired = []
        for pid in sorted(list(self._holds)):
            entry = self._holds.get(pid)
            if not entry or self._entry_live(entry, now):
                continue
            self._holds.pop(pid, None)
            expired = dict(entry)
            expired.update({
                "status": "expired",
                "expired_utc": entry.get("expires_utc") or _iso(now),
            })
            self._history.append({"event": "expire", **expired})
            retired.append(expired)
        if retired:
            self._history = self._history[-self.max_history:]
            self._save_locked()
            hook = self._expire_hook
            if hook is not None:
                try:
                    hook([_copy_entry(e) for e in retired])
                except Exception:
                    # Audit export must never break the read path that noticed
                    # the expiry; the persisted hold history remains canonical.
                    pass
        return retired

    def is_held(self, patient_id):
        pid = str(patient_id or "").strip()
        if not pid:
            return False
        with self._lock:
            self._expire_locked(self._now())
            return pid in self._holds

    def held_patients(self):
        with self._lock:
            self._expire_locked(self._now())
            return set(self._holds.keys())

    def get(self, patient_id):
        pid = str(patient_id or "").strip()
        with self._lock:
            self._expire_locked(self._now())
            entry = self._holds.get(pid)
            return _copy_entry(entry) if entry else None

    def active(self):
        with self._lock:
            self._expire_locked(self._now())
            return [_copy_entry(self._holds[k]) for k in sorted(self._holds)]

    def expired(self, limit=20):
        """Recent automatically expired holds (most recent last)."""
        with self._lock:
            self._expire_locked(self._now())
            try:
                limit = max(1, min(self.max_history, int(limit)))
            except (TypeError, ValueError):
                limit = 20
            rows = [h for h in self._history if h.get("event") == "expire"]
            return [_copy_entry(x) for x in rows[-limit:]]

    def history(self, limit=20):
        with self._lock:
            self._expire_locked(self._now())
            try:
                limit = max(1, min(self.max_history, int(limit)))
            except (TypeError, ValueError):
                limit = 20
            return [_copy_entry(x) for x in self._history[-limit:]]

    def hold(self, patient_id, reason, actor="operator", ttl_minutes=None):
        pid = _validate_patient_id(patient_id)
        why = _clean_reason(reason)
        who = str(actor or "operator").strip()[:80] or "operator"
        ttl = _clean_ttl(ttl_minutes)
        with self._lock:
            now = self._now()
            self._expire_locked(now)
            if pid in self._holds:
                raise ValueError("patient is already on an AI-processing hold")
            entry = {
                "patient_id": pid,
                "reason": why,
                "placed_by": who,
                "placed_utc": _iso(now),
                "status": "active",
            }
            if ttl is not None:
                entry["ttl_minutes"] = ttl
                entry["expires_utc"] = _iso(now + timedelta(minutes=ttl))
            self._holds[pid] = dict(entry)
            self._history.append({"event": "hold", **entry})
            self._history = self._history[-self.max_history:]
            self._save_locked()
            return _copy_entry(entry)

    def release(self, patient_id, reason, actor="operator"):
        pid = _validate_patient_id(patient_id)
        why = _clean_reason(reason)
        who = str(actor or "operator").strip()[:80] or "operator"
        with self._lock:
            now = self._now()
            self._expire_locked(now)
            entry = self._holds.get(pid)
            if not entry:
                raise KeyError(pid)
            result = dict(entry)
            result.update({
                "status": "released",
                "released_by": who,
                "release_reason": why,
                "released_utc": _iso(now),
            })
            self._holds.pop(pid, None)
            self._history.append({"event": "release", **result})
            self._history = self._history[-self.max_history:]
            self._save_locked()
            return _copy_entry(result)

    def summary(self):
        with self._lock:
            self._expire_locked(self._now())
            return {"n_active": len(self._holds),
                    "n_scheduled": sum(1 for e in self._holds.values()
                                       if e.get("expires_utc")),
                    "n_expired": sum(1 for h in self._history
                                     if h.get("event") == "expire"),
                    "n_history": len(self._history),
                    "persistent": bool(self.path)}


def active_scope(roles, role, consent_store):
    """Return the effective patient scope for ``role`` minus active holds."""
    scope = roles[role]
    if consent_store is None:
        return scope
    held = consent_store.held_patients()
    if not held:
        return scope
    return {p for p in scope if p not in held}


def held_only_refusal(pre, consent_store):
    """True when every out-of-scope mention in ``pre`` is an active hold."""
    out = (pre or {}).get("out_of_scope") or []
    if not out or consent_store is None:
        return False
    held = consent_store.held_patients()
    return all(p in held for p in out)


def ensure_patient_accessible(roles, role, patient_id, consent_store):
    """Verify one patient is in the nominal role scope and not on hold.

    Raises ``PermissionError`` with a distinct message for out-of-scope vs
    consent-held patients; returns the effective scope set.
    """
    nominal = roles.get(role)
    if nominal is None:
        raise ValueError(f"unknown role: {role}")
    pid = str(patient_id or "").strip()
    if pid not in nominal:
        raise PermissionError("patient is outside this role's scope")
    if consent_store is not None and consent_store.is_held(pid):
        raise PermissionError("patient is under an AI-processing consent hold")
    held = consent_store.held_patients() if consent_store is not None else set()
    if not held:
        return nominal
    return {p for p in nominal if p not in held}