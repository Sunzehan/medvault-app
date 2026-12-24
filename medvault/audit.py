"""Append-only, hash-chained JSONL audit log and its offline verifier.

Each new record stores ``prev_hash`` (the previous record's hash, or 64 zeros
for the first hashed record) and ``record_hash`` = SHA-256 of
``prev_hash + ":" + canonical_json(record without record_hash)``.  The chain
makes silent edits detectable: changing or deleting a hashed record breaks its
own hash or the next record's ``prev_hash``.  Legacy records without hash
fields are still accepted and verified for the semantic invariants, so old
logs remain readable after an upgrade.

Appends are serialised across threads and, where ``fcntl`` is available, across
processes with a sidecar lock file so concurrent requests cannot fork the
chain.  Because a chained file cannot detect a complete tail truncation or an
attacker who rewrites the whole file from genesis, callers can pin the latest
``head_hash`` (and record count) externally and pass them back to
``verify_log`` / ``verify-audit --expected-head --min-records``.

For deployments that do not want free-text questions or answers retained in
the audit file, setting ``MEDVAULT_AUDIT_REDACT_TEXT=1`` replaces those fields
with a short SHA-256 fingerprint before hashing.  The chain, role, retrieval
ids, citations and semantic checks remain intact.
"""
import hashlib
import json
import os
import threading
from contextlib import contextmanager
from pathlib import Path

try:  # POSIX only; Windows falls back to the in-process lock.
    import fcntl  # type: ignore
except Exception:  # pragma: no cover - platform dependent
    fcntl = None

GENESIS_HASH = "0" * 64
_THREAD_LOCKS = {}
_THREAD_LOCKS_GUARD = threading.Lock()
_REDACT_KEYS = ("question", "answer", "raw_answer")
_NESTED_REDACT_KEYS = {
    "consult": ("purpose",),
    "consent": ("reason", "release_reason"),
}


def _owner_only(path):
    """Best-effort owner-only permissions for clinical audit state files."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


class AuditLogError(RuntimeError):
    """Raised when a malformed audit tail makes further appends unsafe."""


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))


def _compute_hash(prev_hash, record):
    body = {k: v for k, v in record.items() if k != "record_hash"}
    return hashlib.sha256((prev_hash + ":" + _canonical(body)).encode("utf-8")).hexdigest()


def _thread_lock_for(path):
    key = str(Path(path).resolve()) if str(path) else str(path)
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _THREAD_LOCKS[key] = lock
        return lock


@contextmanager
def _audit_lock(path):
    """Serialise chain read+append per log path (process and thread)."""
    tlock = _thread_lock_for(path)
    with tlock:
        lock_file = None
        try:
            p = Path(str(path) + ".lock")
            p.parent.mkdir(parents=True, exist_ok=True)
            lock_file = open(p, "a+", encoding="utf-8")
            _owner_only(p)
            if fcntl is not None:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            if lock_file is not None:
                try:
                    if fcntl is not None:
                        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
                finally:
                    lock_file.close()


def _last_hash(path):
    """Return the last stored record_hash, or GENESIS_HASH for an empty/legacy log.

    A malformed/truncated tail raises ``AuditLogError`` instead of silently
    restarting the chain from genesis; callers must repair or rotate the log
    deliberately rather than create an unverifiable branch.
    """
    p = Path(path)
    if not p.exists() or p.stat().st_size == 0:
        return GENESIS_HASH
    with open(p, "rb") as f:
        size = f.seek(0, os.SEEK_END)
        f.seek(max(0, size - 262144))
        data = f.read()
    lines = [ln for ln in data.splitlines() if ln.strip()]
    if not lines:
        return GENESIS_HASH
    try:
        last = json.loads(lines[-1].decode("utf-8"))
    except Exception as exc:
        raise AuditLogError(
            "audit log tail is malformed; refusing to append to a corrupt chain") from exc
    if not isinstance(last, dict):
        raise AuditLogError("audit log tail is not a JSON object")
    return last.get("record_hash") or GENESIS_HASH


def _fingerprint(value):
    text = str(value)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return f"[redacted sha256={digest[:16]} chars={len(text)}]"


def _redact_for_audit(record):
    """Return a copy with free-text fields fingerprinted when enabled."""
    rec = dict(record)
    redacted = []
    for key in _REDACT_KEYS:
        val = rec.get(key)
        if isinstance(val, str) and val:
            rec[key] = _fingerprint(val)
            redacted.append(key)
    for parent, keys in _NESTED_REDACT_KEYS.items():
        obj = rec.get(parent)
        if not isinstance(obj, dict):
            continue
        copy = dict(obj)
        for key in keys:
            val = copy.get(key)
            if isinstance(val, str) and val:
                copy[key] = _fingerprint(val)
                redacted.append(f"{parent}.{key}")
        rec[parent] = copy
    if redacted:
        rec["redacted_fields"] = redacted
    return rec


def audit_redaction_enabled():
    val = os.environ.get("MEDVAULT_AUDIT_REDACT_TEXT", "0").strip().lower()
    return val not in ("0", "false", "off", "no", "")


def append_record(path, record, redact=None):
    """Append a record wrapped in the hash chain (does not mutate the input).

    ``redact`` defaults to the ``MEDVAULT_AUDIT_REDACT_TEXT`` environment flag.
    The read of the previous hash and the append happen under one lock so
    concurrent callers do not create parallel chains.
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    do_redact = audit_redaction_enabled() if redact is None else bool(redact)
    with _audit_lock(p):
        needs_newline = False
        if p.exists() and p.stat().st_size > 0:
            with open(p, "rb") as f:
                f.seek(-1, os.SEEK_END)
                needs_newline = f.read(1) != b"\n"
        prev = _last_hash(p)
        rec = _redact_for_audit(record) if do_redact else dict(record)
        rec["prev_hash"] = prev
        rec["record_hash"] = _compute_hash(prev, rec)
        with open(p, "a", encoding="utf-8") as f:
            _owner_only(p)
            if needs_newline:
                f.write("\n")
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        return rec


def _scan_records(path):
    """Return ``(records_with_line_numbers, malformed_entries)``.

    Physical line numbers are retained so a verifier can point at the exact
    damaged line. Malformed lines are reported as data instead of crashing
    every read path; callers choose whether corruption is fatal.
    """
    recs, malformed = [], []
    with open(path, encoding="utf-8", errors="replace") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception as exc:
                malformed.append({"line": lineno, "kind": "audit_line_malformed",
                                  "error": type(exc).__name__})
                continue
            if not isinstance(rec, dict):
                malformed.append({"line": lineno, "kind": "audit_line_malformed",
                                  "error": "non-object record"})
                continue
            recs.append((lineno, rec))
    return recs, malformed


def read_records(path, strict=True):
    """Read parsed audit records.

    ``strict=True`` (default) preserves fail-fast behavior for offline tools
    that require a clean log. ``strict=False`` skips damaged lines so UI/status
    endpoints can still render while the verifier reports corruption.
    """
    paired, malformed = _scan_records(path)
    if strict and malformed:
        first = malformed[0]
        raise ValueError(f"malformed audit record on line {first['line']}")
    return [rec for _lineno, rec in paired]


def verify_log(path, roles, registry, expected_head=None, min_records=None):
    """Check every audit record for semantic violations and hash-chain integrity.

    Semantic violations checked:
      * unknown_role              — record names a role not in roles.json
      * unauthorized_retrieved    — a retrieved chunk belongs to an out-of-scope patient
      * citation_not_retrieved    — answer cites a chunk that was not among the retrieved hits
      * answer_out_of_scope_ident — answer text holds an identifier of an out-of-scope patient

    Chain violations checked:
      * audit_hash_mismatch       — a record's stored hash does not match its contents
      * audit_chain_broken        — a record's prev_hash does not match the previous hash
      * audit_hash_missing        — a record after a hashed record lacks a hash
      * audit_head_mismatch       — optional externally pinned head hash differs from the file
      * audit_log_truncated       — optional minimum record count is not reached

    The returned ``head_hash`` is the latest record_hash (or GENESIS_HASH for an
    empty log) so an operator can pin it out of band.
    """
    violations = []
    n = 0
    hashed = 0
    expected_prev = GENESIS_HASH
    seen_hash = False
    paired, malformed = _scan_records(path)
    violations.extend(malformed)
    for i, rec in paired:
        n += 1
        if "record_hash" in rec:
            seen_hash = True
            hashed += 1
            prev = rec.get("prev_hash")
            if prev != expected_prev:
                violations.append({"line": i, "kind": "audit_chain_broken"})
            expected = _compute_hash(prev or GENESIS_HASH, rec)
            if rec.get("record_hash") != expected:
                violations.append({"line": i, "kind": "audit_hash_mismatch"})
            expected_prev = rec["record_hash"]
        elif seen_hash:
            violations.append({"line": i, "kind": "audit_hash_missing"})

        role = rec.get("role")
        scope = roles.get(role)
        if scope is None:
            violations.append({"line": i, "kind": "unknown_role", "role": role})
            continue
        retrieved = rec.get("retrieved", []) or []
        for r in retrieved:
            if r.get("patient_id") not in scope:
                violations.append({"line": i, "kind": "unauthorized_retrieved",
                                   "chunk_id": r.get("chunk_id"), "role": role})
        retrieved_ids = {r.get("chunk_id") for r in retrieved}
        for c in rec.get("citations", []) or []:
            if c not in retrieved_ids:
                violations.append({"line": i, "kind": "citation_not_retrieved",
                                   "chunk_id": c, "role": role})
        hits = registry.out_of_scope_hits(rec.get("answer") or "", scope)
        if hits:
            violations.append({"line": i, "kind": "answer_out_of_scope_identifier",
                               "role": role, "findings": hits[:5]})
    head_hash = expected_prev if hashed else GENESIS_HASH
    if expected_head:
        if str(expected_head).strip().lower() != head_hash.lower():
            violations.append({"line": n, "kind": "audit_head_mismatch",
                               "expected": str(expected_head).strip(),
                               "actual": head_hash})
    if min_records is not None:
        try:
            minimum = int(min_records)
        except (TypeError, ValueError):
            minimum = 0
        if n < minimum:
            violations.append({"line": n, "kind": "audit_log_truncated",
                               "expected_min_records": minimum, "n": n})
    # v2.9.7: make the anchored-vs-unanchored limitation explicit in the
    # result instead of only in the docs.  Deleting records from the tail (or
    # rewriting the whole chain) leaves a self-consistent chain; it can only
    # be caught with an externally pinned head hash + minimum record count.
    anchored = bool(expected_head) or min_records is not None
    return {"n": n, "violations": violations, "ok": len(violations) == 0,
            "chain_records": hashed, "head_hash": head_hash,
            "anchor": "anchored" if anchored else "unanchored",
            "truncation_warning": None if anchored else (
                "tail truncation or a full chain rewrite is undetectable without "
                "an externally pinned head hash and minimum record count "
                "(pass --expected-head <head_hash> --min-records <n>)")}