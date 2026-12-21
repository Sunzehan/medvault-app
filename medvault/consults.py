"""Time-limited, minimum-necessary consult grants between care teams.

MedVault's primary isolation boundary is the care-team role: every query is
filtered to the caller's authorized patient scope.  Real clinical work also
needs a narrow bridge across that boundary (for example, a specialist review
of one patient).  A consult grant is deliberately *not* a role or scope
change:

* the issuing role selects one in-scope patient and a subset of structured
  fields (plus optional short de-identified excerpts);
* the grant is addressed to one target role and expires after a bounded TTL;
* only a SHA-256 digest of the redeemable code is stored on disk, so reading
  the store does not reveal usable codes;
* no copy of the chart is stored in the grant -- the bundle is rebuilt from
  the issuing role's scoped chart when the target redeems it, so retractions
  and live edits are reflected immediately;
* the issuer can revoke the grant at any time, and create/redeem/revoke all
  produce hash-chained audit records.

This module contains only the grant store; chart filtering and API/audit
wiring live in ``agent.py`` and ``server.py``.
"""
import hashlib
import json
import os
import secrets
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

MAX_GRANTS = 500
DEFAULT_TTL_MINUTES = 30
MIN_TTL_MINUTES = 1
MAX_TTL_MINUTES = 1440
MIN_PURPOSE_CHARS = 3
MAX_PURPOSE_CHARS = 240
CODE_BYTES = 24


class ConsultError(Exception):
    """Business error with an HTTP status code for the API layer."""

    def __init__(self, code, status_code, detail):
        super().__init__(detail)
        self.code = code
        self.status_code = status_code
        self.detail = detail


def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _parse_iso(value):
    text = str(value or "").strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return datetime.fromisoformat(text)


def hash_code(code):
    """Only this digest is persisted; the plaintext code is shown once."""
    return hashlib.sha256((code or "").strip().encode("utf-8")).hexdigest()


def _norm_fields(fields, allowed):
    if isinstance(fields, str):
        fields = [fields]
    out = []
    for raw in fields or []:
        field = str(raw or "").strip().lower()
        if not field:
            continue
        if allowed is not None and field not in allowed:
            raise ValueError(f"unknown consult field: {field}")
        if field not in out:
            out.append(field)
    if not out:
        raise ValueError("choose at least one field to share")
    return out


class ConsultStore:
    """Thread-safe, optionally file-persisted store of consult grants."""

    def __init__(self, path=None, max_grants=MAX_GRANTS):
        self.path = str(path) if path else ""
        self.max_grants = max(1, int(max_grants or MAX_GRANTS))
        self._lock = threading.RLock()
        self._grants = {}
        self._load()

    # ------------------------------------------------------------ persistence
    def _load(self):
        if not self.path or not Path(self.path).exists():
            return
        try:
            obj = json.loads(Path(self.path).read_text(encoding="utf-8"))
        except Exception:
            return
        rows = obj.get("grants", []) if isinstance(obj, dict) else []
        for row in rows:
            if isinstance(row, dict) and row.get("id"):
                self._grants[row["id"]] = row

    def _save_locked(self):
        if not self.path:
            return
        path = Path(self.path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        payload = {"version": 1, "grants": list(self._grants.values())}
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(path)

    # ----------------------------------------------------------------- status
    @staticmethod
    def status(grant, now=None):
        now = now or _now()
        if grant.get("revoked_utc"):
            return "revoked"
        try:
            expires = _parse_iso(grant.get("expires_utc"))
        except Exception:
            return "expired"
        if now >= expires:
            return "expired"
        return "active"

    def _public(self, grant, now=None):
        now = now or _now()
        return {
            "consult_id": grant.get("id"),
            "created_utc": grant.get("created_utc"),
            "expires_utc": grant.get("expires_utc"),
            "from_role": grant.get("from_role"),
            "to_role": grant.get("to_role"),
            "patient_id": grant.get("patient_id"),
            "fields": list(grant.get("fields") or []),
            "purpose": grant.get("purpose") or "",
            "include_excerpts": bool(grant.get("include_excerpts")),
            "ttl_minutes": grant.get("ttl_minutes"),
            "revoked_utc": grant.get("revoked_utc"),
            "redeem_count": int(grant.get("redeem_count") or 0),
            "first_redeemed_utc": grant.get("first_redeemed_utc"),
            "last_redeemed_utc": grant.get("last_redeemed_utc"),
            "status": self.status(grant, now),
        }

    def _prune_locked(self, now):
        cutoff = now - timedelta(days=7)
        for gid, grant in list(self._grants.items()):
            if self.status(grant, now) in ("expired", "revoked"):
                try:
                    expires = _parse_iso(grant.get("expires_utc"))
                except Exception:
                    expires = now - timedelta(days=8)
                if expires < cutoff:
                    self._grants.pop(gid, None)
        if len(self._grants) > self.max_grants:
            ordered = sorted(self._grants.values(),
                             key=lambda g: str(g.get("created_utc") or ""))
            for grant in ordered[:len(self._grants) - self.max_grants]:
                self._grants.pop(grant.get("id"), None)

    # --------------------------------------------------------------- mutations
    def create(self, *, from_role, to_role, patient_id, fields, purpose,
               ttl_minutes=DEFAULT_TTL_MINUTES, include_excerpts=False,
               allowed_fields=None):
        from_role = str(from_role or "").strip()
        to_role = str(to_role or "").strip()
        patient_id = str(patient_id or "").strip()
        purpose = " ".join(str(purpose or "").split())
        if not from_role or not to_role:
            raise ValueError("both source and target roles are required")
        if from_role == to_role:
            raise ValueError("choose a different target role for the consult")
        if not patient_id:
            raise ValueError("patient_id is required")
        if len(purpose) < MIN_PURPOSE_CHARS:
            raise ValueError("purpose must be at least 3 characters")
        if len(purpose) > MAX_PURPOSE_CHARS:
            raise ValueError(f"purpose is too long (maximum {MAX_PURPOSE_CHARS} characters)")
        try:
            ttl = int(ttl_minutes)
        except (TypeError, ValueError):
            raise ValueError("ttl_minutes must be an integer")
        if ttl < MIN_TTL_MINUTES or ttl > MAX_TTL_MINUTES:
            raise ValueError(
                f"ttl_minutes must be between {MIN_TTL_MINUTES} and {MAX_TTL_MINUTES}")
        fields = _norm_fields(fields, allowed_fields)

        token = secrets.token_urlsafe(CODE_BYTES)
        now = _now()
        expires = now + timedelta(minutes=ttl)
        grant = {
            "id": "cns_" + secrets.token_hex(5),
            "created_utc": _iso(now),
            "expires_utc": _iso(expires),
            "from_role": from_role,
            "to_role": to_role,
            "patient_id": patient_id,
            "fields": fields,
            "purpose": purpose,
            "include_excerpts": bool(include_excerpts),
            "ttl_minutes": ttl,
            "code_sha256": hash_code(token),
            "revoked_utc": None,
            "redeem_count": 0,
            "first_redeemed_utc": None,
            "last_redeemed_utc": None,
        }
        with self._lock:
            self._prune_locked(now)
            self._grants[grant["id"]] = grant
            self._save_locked()
            public = self._public(grant, now)
        return token, public

    def _resolve_code_locked(self, code, to_role, now):
        """Validate a referral code without mutating the grant."""
        token = str(code or "").strip()
        if not token:
            raise ConsultError("invalid", 400, "consult code is required")
        if len(token) > 256:
            raise ConsultError("invalid", 400, "consult code is too long")
        digest = hash_code(token)
        target = str(to_role or "").strip()
        grant = None
        for candidate in self._grants.values():
            stored = str(candidate.get("code_sha256") or "")
            if stored and secrets.compare_digest(stored, digest):
                grant = candidate
                break
        if grant is None:
            raise ConsultError("not_found", 404,
                               "consult code was not found")
        if target != grant.get("to_role"):
            raise ConsultError(
                "role_mismatch", 403,
                "this consult grant is addressed to a different role")
        state = self.status(grant, now)
        if state == "revoked":
            raise ConsultError("revoked", 410,
                               "this consult grant was revoked by the issuer")
        if state == "expired":
            raise ConsultError("expired", 410,
                               "this consult grant has expired")
        return grant

    def inspect(self, code, to_role):
        """Return a public snapshot of a redeemable grant without side effects.

        Used before rebuilding the consult bundle so a failed rebuild does not
        increment ``redeem_count`` or mark the grant as opened.
        """
        with self._lock:
            now = _now()
            grant = self._resolve_code_locked(code, to_role, now)
            return self._public(grant, now)

    def redeem(self, code, to_role):
        with self._lock:
            now = _now()
            grant = self._resolve_code_locked(code, to_role, now)
            grant["redeem_count"] = int(grant.get("redeem_count") or 0) + 1
            if not grant.get("first_redeemed_utc"):
                grant["first_redeemed_utc"] = _iso(now)
            grant["last_redeemed_utc"] = _iso(now)
            self._save_locked()
            return self._public(grant, now)

    def revoke(self, consult_id, from_role):
        cid = str(consult_id or "").strip()
        issuer = str(from_role or "").strip()
        with self._lock:
            grant = self._grants.get(cid)
            if grant is None:
                # Look up by public id too, keeping the API surface forgiving.
                for candidate in self._grants.values():
                    if candidate.get("id") == cid:
                        grant = candidate
                        break
            if grant is None:
                raise ConsultError("not_found", 404,
                                   "consult grant was not found")
            if issuer != grant.get("from_role"):
                raise ConsultError(
                    "role_mismatch", 403,
                    "only the issuing role can revoke this consult grant")
            now = _now()
            if not grant.get("revoked_utc"):
                grant["revoked_utc"] = _iso(now)
                self._save_locked()
            return self._public(grant, now)

    # ---------------------------------------------------------------- queries
    def issued_by(self, role):
        role = str(role or "").strip()
        with self._lock:
            now = _now()
            rows = [self._public(g, now) for g in self._grants.values()
                    if g.get("from_role") == role]
        rows.sort(key=lambda r: r.get("created_utc") or "", reverse=True)
        return rows

    def received_by(self, role):
        """Only grants the target role has actually opened are listed."""
        role = str(role or "").strip()
        with self._lock:
            now = _now()
            rows = [self._public(g, now) for g in self._grants.values()
                    if g.get("to_role") == role
                    and int(g.get("redeem_count") or 0) > 0]
        rows.sort(key=lambda r: r.get("last_redeemed_utc") or "", reverse=True)
        return rows

    def summary(self):
        with self._lock:
            now = _now()
            rows = [self._public(g, now) for g in self._grants.values()]
        counts = {"active": 0, "revoked": 0, "expired": 0}
        for row in rows:
            counts[row["status"]] = counts.get(row["status"], 0) + 1
        return {
            "total": len(rows),
            "active": counts.get("active", 0),
            "revoked": counts.get("revoked", 0),
            "expired": counts.get("expired", 0),
            "opened": sum(1 for r in rows if r.get("redeem_count", 0) > 0),
            "persistent": bool(self.path),
        }