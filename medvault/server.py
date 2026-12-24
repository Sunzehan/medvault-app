"""HTTP service + local web UI exposing MedVault.

Endpoints:
  GET  /               -> single-file local web UI (no external assets)
  GET  /health         -> service status (counts, tools, auth mode)
  GET  /auth/me        -> current role for an access key (when auth is enabled)
  GET  /roles          -> role list with scope sizes
  GET  /patients       -> patient ids inside a role's scope
  GET  /examples       -> demo questions for a role (in-scope + refusals + cohort)
  POST /ask            -> RAG pipeline ({"role","question","k","rerank"})
  POST /agent          -> agent run (plan, scoped tool, trace, optional session_id)
  POST /ingest         -> de-identify, scan, chunk and index a new clinical note
  POST /search         -> Yankee AI Knowledge Library adapter (scoped, de-identified)
  GET  /privacy/status -> index privacy metadata + live counts + audit summary
  GET  /audit/recent   -> last audit events (metadata only)
  GET  /audit/insights -> deterministic access/refusal/consult aggregates for the monitor
  GET  /audit/verify   -> offline verification of the audit log + hash chain
"""
import hmac
import json
import os
import re
import statistics
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Body, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from . import guard
from .agent import MedVaultAgent, SessionStore
from .consent import ConsentStore, active_scope, held_only_refusal
from .consults import ConsultError, ConsultStore
from .fhir import build_fhir_bundle, build_note_from_fhir_bundle
from .knowledge import knowledge_search
from .webui import INDEX_HTML

VERSION = "2.9.7"
DEFAULT_MAX_BODY_BYTES = 1024 * 1024
# The UI is a self-contained single page with inline CSS/JS, so 'unsafe-inline'
# is required. The surrounding directives still block external scripts, XHR/
# fetch exfiltration and framing while keeping the page fully offline.
_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; "
    "script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; "
    "form-action 'self'"
)
_SECURITY_HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"content-security-policy", _CONTENT_SECURITY_POLICY.encode("ascii")),
    (b"cross-origin-resource-policy", b"same-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
)

RETRIEVAL_MODES = ("dense", "hybrid", "bm25")
MODE_LABELS = {
    "dense": "Dense · bge-small + Chroma where-filter",
    "hybrid": "Hybrid · dense + BM25 (RRF k=60)",
    "bm25": "BM25 · lexical over authorized pool",
    "rerank": "Dense + cross-encoder rerank (opt-in)",
}


class AskRequest(BaseModel):
    role: str = ""
    question: str
    k: int = 5
    rerank: bool = False
    session_id: str | None = None


class RetrievalCompareRequest(BaseModel):
    role: str = ""
    question: str
    k: int = 5
    patient_id: str | None = None
    modes: list[str] | None = None


class IngestRequest(BaseModel):
    role: str = ""
    patient_id: str
    text: str
    doc_type: str = "clinical_note"


class FhirIngestRequest(BaseModel):
    role: str = ""
    patient_id: str
    bundle: dict
    doc_type: str = "FHIR R4 import"


class CohortRequest(BaseModel):
    role: str = ""
    diagnosis: str = ""
    drug: str = ""
    side: str = ""
    min_size_cm: float | None = None
    max_size_cm: float | None = None
    visit_from: str = ""
    visit_to: str = ""
    limit: int = 100


class ConsultCreateRequest(BaseModel):
    role: str = ""
    patient_id: str
    to_role: str
    fields: list[str] | None = None
    purpose: str = ""
    ttl_minutes: int = 30
    include_excerpts: bool = False


class ConsultRedeemRequest(BaseModel):
    role: str = ""
    code: str


class ConsultRevokeRequest(BaseModel):
    role: str = ""


class ConsentHoldRequest(BaseModel):
    patient_id: str
    reason: str = ""
    ttl_minutes: int | None = None


class ConsentReleaseRequest(BaseModel):
    patient_id: str
    reason: str = ""


def _bearer(authorization):
    auth = (authorization or "").strip()
    if auth.lower().startswith("bearer "):
        return auth.split(" ", 1)[1].strip()
    return ""


def _attach_evidence(resp, engine, role):
    """Attach short de-identified excerpts for retrieved authorized chunks.

    Added to the HTTP response only (not written into the audit record); only
    chunks whose patient is in the caller's scope are ever included.
    """
    if not isinstance(resp, dict):
        return resp
    idx = engine.index
    pos = getattr(idx, "pos", None)
    scope = active_scope(engine.roles, role,
                         getattr(engine, "consent_store", None)) if role else set()
    evidence = []
    if pos:
        for row in resp.get("retrieved", []) or []:
            cid = row.get("chunk_id")
            if cid in pos:
                i = pos[cid]
                pid = getattr(idx, "patient_of", [None] * (i + 1))[i]
                if pid in scope:
                    evidence.append({
                        "chunk_id": cid,
                        "patient_id": pid,
                        "doc_id": getattr(idx, "doc_of", [None] * (i + 1))[i],
                        "text": guard.deidentify(idx.texts[i])[:600],
                    })
    resp["evidence"] = evidence
    return resp


def _env_cors_origins():
    raw = os.environ.get("MEDVAULT_CORS_ORIGINS", "").strip()
    return [x.strip() for x in raw.split(",") if x.strip()]


def _env_max_body_bytes():
    raw = os.environ.get("MEDVAULT_MAX_BODY_BYTES", "").strip()
    try:
        val = int(raw)
        if val >= 0:
            return val
    except ValueError:
        pass
    return DEFAULT_MAX_BODY_BYTES


class _BodyLimitMiddleware:
    """Bound JSON/request bodies before FastAPI/Pydantic parses them.

    Rejects declared oversized bodies immediately with 413 and buffers
    chunked/unknown-length bodies up to the same cap. This closes the
    unbounded-bundle path left open by field-level FHIR caps.
    """

    def __init__(self, app, max_bytes=DEFAULT_MAX_BODY_BYTES):
        self.app = app
        self.max_bytes = int(max_bytes)

    async def _reject(self, send):
        payload = json.dumps({
            "detail": f"request body is too large (maximum {self.max_bytes} bytes)"
        }).encode("utf-8")
        headers = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(payload)).encode("ascii")),
        ] + list(_SECURITY_HEADERS)
        await send({"type": "http.response.start", "status": 413,
                    "headers": headers})
        await send({"type": "http.response.body", "body": payload})

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("method") not in (
                "POST", "PUT", "PATCH"):
            return await self.app(scope, receive, send)
        headers = {k.lower(): v for k, v in (scope.get("headers") or [])}
        declared = headers.get(b"content-length")
        if declared is not None:
            try:
                size = int(declared)
            except (TypeError, ValueError):
                size = -1
            if size > self.max_bytes:
                await self._reject(send)
                return
            return await self.app(scope, receive, send)
        # No Content-Length (e.g. chunked transfer): buffer with a hard cap,
        # then replay the body to the downstream ASGI app.
        parts, total = [], 0
        while True:
            message = await receive()
            if message.get("type") == "http.disconnect":
                return
            chunk = message.get("body", b"") or b""
            total += len(chunk)
            if total > self.max_bytes:
                await self._reject(send)
                return
            parts.append(chunk)
            if not message.get("more_body", False):
                break
        body = b"".join(parts)
        replayed = False

        async def replay():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body,
                        "more_body": False}
            return await receive()

        return await self.app(scope, replay, send)


def _lookup_secret(mapping, token):
    """Return the value bound to ``token`` using a full-scan constant-time compare."""
    if not token or not mapping:
        return None
    token_bytes = str(token).encode("utf-8")
    found = None
    for key, value in mapping.items():
        if hmac.compare_digest(str(key).encode("utf-8"), token_bytes):
            found = value
    return found


def _percentiles(values):
    vals = sorted(float(x) for x in values)
    if not vals:
        return {"n": 0, "p50": 0.0, "p95": 0.0, "max": 0.0}
    def pick(p):
        k = max(0, min(len(vals) - 1, int(round((len(vals) - 1) * p))))
        return round(vals[k], 1)
    return {"n": len(vals), "p50": pick(0.50), "p95": pick(0.95),
            "max": round(vals[-1], 1)}


def create_app(engine, agent=None, knowledge_keys=None, allow_role_header=None,
               role_keys=None, session_store=None, cors_origins=None,
               max_question_chars=4000, consult_store=None, operator_keys=None,
               consent_store=None, max_body_bytes=None):
    if agent is None:
        agent = MedVaultAgent(engine)
    max_body_bytes = int(_env_max_body_bytes() if max_body_bytes is None
                         else max_body_bytes)
    role_keys = dict(role_keys or {})
    operator_keys = dict(operator_keys or {})
    knowledge_keys = dict(knowledge_keys or {})
    # Any configured key map (role, operator OR knowledge-library) means the
    # deployment is authenticated: clinical endpoints must fail closed rather
    # than falling back to the unauthenticated demo role selector.
    any_auth = bool(role_keys or operator_keys or knowledge_keys)
    sessions = session_store or SessionStore()
    consults = consult_store or ConsultStore()
    consents = consent_store or getattr(engine, "consent_store", None) or ConsentStore()
    # Share one consent registry across the engine, agent and HTTP layer so
    # holds placed at runtime take effect everywhere immediately.
    engine.consent_store = consents
    if hasattr(agent, "consent_store"):
        agent.consent_store = consents
    if allow_role_header is None:
        raw = os.environ.get("MEDVAULT_ALLOW_ROLE_HEADER")
        if raw is not None:
            allow_role_header = raw.strip().lower() in ("1", "true", "yes", "on")
        else:
            # Demo-only default: header fallback works only when no auth at all
            # is configured. Any role/operator/knowledge key map disables it.
            allow_role_header = not bool(knowledge_keys) and not bool(role_keys) and not bool(operator_keys)
    if any_auth:
        # Never allow an unauthenticated role header once any key map is on.
        allow_role_header = False
    app = FastAPI(title="MedVault API", version=VERSION)

    if cors_origins is None:
        cors_origins = _env_cors_origins()
    if cors_origins:
        app.add_middleware(
            CORSMiddleware, allow_origins=list(cors_origins),
            allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-MedVault-Role"],
        )

    metrics = {
        "started": time.time(),
        "total": 0,
        "by_endpoint": {},
        "by_status": {},
        "latencies": {},
    }
    metrics_lock = threading.Lock()

    @app.middleware("http")
    async def observe_request(request, call_next):
        t0 = time.perf_counter()
        response = await call_next(request)
        ms = (time.perf_counter() - t0) * 1000.0
        route = request.scope.get("route")
        endpoint = getattr(route, "path", None) or request.url.path
        with metrics_lock:
            metrics["total"] += 1
            metrics["by_endpoint"][endpoint] = metrics["by_endpoint"].get(endpoint, 0) + 1
            code = str(response.status_code)
            metrics["by_status"][code] = metrics["by_status"].get(code, 0) + 1
            series = metrics["latencies"].setdefault(endpoint, [])
            series.append(ms)
            if len(series) > 500:
                del series[:-500]
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Content-Security-Policy", _CONTENT_SECURITY_POLICY)
        response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        response.headers.setdefault("Permissions-Policy",
                                    "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers.setdefault("X-MedVault-Response-Time-Ms", f"{ms:.1f}")
        return response

    app.add_middleware(_BodyLimitMiddleware, max_bytes=max_body_bytes)

    def metrics_snapshot():
        with metrics_lock:
            snaps = {ep: _percentiles(series) for ep, series in metrics["latencies"].items()}
            return {
                "uptime_s": round(time.time() - metrics["started"], 1),
                "requests_total": metrics["total"],
                "by_endpoint": dict(metrics["by_endpoint"]),
                "by_status": dict(metrics["by_status"]),
                "latency_ms": snaps,
            }

    def clean_question(raw):
        q = (raw or "").strip()
        if not q:
            raise HTTPException(status_code=400, detail="empty question")
        if len(q) > max_question_chars:
            raise HTTPException(status_code=400,
                                detail=f"question is too long (maximum {max_question_chars} characters)")
        return q

    def resolve_role(requested_role, authorization):
        """Bind every request to a role (access key when configured).

        Once ANY key map (role, operator, or knowledge-library) is configured,
        role-scoped clinical/AI endpoints fail closed: only a valid role access
        key can reach them.  Operator keys unlock global audit/privacy views
        but are not care-team credentials, and knowledge keys only authorize
        POST /search; both keep clinical endpoints closed instead of silently
        falling back to the unauthenticated demo role header/body selector.
        """
        if any_auth:
            if role_keys:
                token = _bearer(authorization)
                mapped = _lookup_secret(role_keys, token)
                if not mapped:
                    raise HTTPException(status_code=403,
                                        detail="missing or invalid access key")
                if requested_role and requested_role != mapped:
                    raise HTTPException(status_code=403,
                                        detail="access key is not valid for this role")
                if mapped not in engine.roles:
                    raise HTTPException(status_code=403,
                                        detail=f"unknown role: {mapped}")
                return mapped
            raise HTTPException(status_code=403,
                                detail="role access key required for role-scoped endpoints")
        if requested_role not in engine.roles:
            raise HTTPException(status_code=403, detail=f"unknown role: {requested_role}")
        return requested_role

    def resolve_viewer(authorization):
        """Resolve an audit/privacy viewer.

        Returns (mode, principal): mode is ``demo`` (no auth configured),
        ``operator`` (operator key, global scope) or ``role`` (care-team key,
        restricted to that role's own records). Missing/invalid credentials
        are rejected with 403 whenever any auth key map is configured.
        """
        if not any_auth:
            return "demo", None
        token = _bearer(authorization)
        operator_label = _lookup_secret(operator_keys, token)
        if operator_label is not None:
            return "operator", operator_label or "operator"
        mapped = _lookup_secret(role_keys, token) if token else None
        if mapped in engine.roles:
            return "role", mapped
        raise HTTPException(status_code=403, detail="missing or invalid access key")

    def require_operator_key(authorization):
        """Operator-level views are local-demo open or require an operator key."""
        mode, principal = resolve_viewer(authorization)
        if mode == "role":
            raise HTTPException(status_code=403, detail="operator access key required")
        return mode, principal

    def consults_summary_for(mode, role_name=None):
        if mode != "role" or not role_name:
            return consults.summary()
        issued = consults.issued_by(role_name)
        received = consults.received_by(role_name)
        merged = {g["consult_id"]: g for g in issued + received}
        rows = list(merged.values())
        return {
            "total": len(rows),
            "active": sum(1 for g in rows if g.get("status") == "active"),
            "revoked": sum(1 for g in rows if g.get("status") == "revoked"),
            "expired": sum(1 for g in rows if g.get("status") == "expired"),
            "opened": sum(1 for g in rows if int(g.get("redeem_count") or 0) > 0),
            "persistent": bool(getattr(consults, "path", "")),
        }

    def consult_meta(grant):
        return {
            "consult_id": grant.get("consult_id"),
            "from_role": grant.get("from_role"),
            "to_role": grant.get("to_role"),
            "fields": list(grant.get("fields") or []),
            "purpose": grant.get("purpose") or "",
            "include_excerpts": bool(grant.get("include_excerpts")),
            "ttl_minutes": grant.get("ttl_minutes"),
            "expires_utc": grant.get("expires_utc"),
        }

    def append_audit(record):
        if engine.audit_path:
            from .audit import append_record
            append_record(engine.audit_path, record)
        return record

    def active_scope_for(role):
        return active_scope(engine.roles, role, consents)

    def check_patient_in_scope(role, patient_id):
        """Return the effective scope or raise 403 with a hold-specific detail."""
        pid = (patient_id or "").strip()
        nominal = engine.roles.get(role, set())
        if pid not in nominal:
            raise HTTPException(status_code=403,
                                detail="patient is outside this role's scope")
        if consents.is_held(pid):
            raise HTTPException(status_code=403,
                                detail="patient is under an AI-processing consent hold")
        return active_scope_for(role)

    def patient_owner_role(patient_id):
        pid = (patient_id or "").strip()
        for r, scope in engine.roles.items():
            if pid in scope:
                return r
        return None

    def _audit_consent_expiry(retired):
        """Write a hash-chained record when a timed hold expires."""
        for entry in retired or []:
            pid = entry.get("patient_id")
            owner = patient_owner_role(pid)
            if owner is None:
                continue
            record = {
                "id": uuid.uuid4().hex[:12],
                "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "endpoint": "/consents/expire", "action": "consent_expire",
                "role": owner, "scope_size": len(active_scope_for(owner)),
                "patient_id": pid, "question": None,
                "retrieved": [], "citations": [],
                "refused": False, "refusal_reason": None, "answer": None,
                "guard": {},
                "consent": {**entry, "event": "expire", "actor": "system:ttl"},
                "latency_ms": {"total": 0.0},
            }
            append_audit(record)

    if hasattr(consents, "set_expire_hook"):
        consents.set_expire_hook(_audit_consent_expiry)

    @app.get("/", response_class=HTMLResponse)
    def index():
        return INDEX_HTML

    @app.get("/health")
    def health():
        return {"status": "ok", "version": VERSION,
                "collection": engine.index.collection_name,
                "n_chunks": len(engine.index.ids), "roles": len(engine.roles),
                "llm": getattr(engine.llm, "name", "unknown"),
                "tools": ["clinical_qa", "patient_summary", "medications",
                          "timeline", "compare", "list_scope", "cohort_query"],
                "retrieval_modes": list(RETRIEVAL_MODES),
                "rerank_available": bool(getattr(engine.index, "reranker", None) is not None),
                "auth_required": any_auth,
                "role_auth": bool(role_keys),
                "operator_auth": bool(operator_keys),
                "knowledge_auth": bool(knowledge_keys),
                "session_persistence": bool(getattr(sessions, "path", None)),
                "audit_redaction": bool(os.environ.get("MEDVAULT_AUDIT_REDACT_TEXT", "0").strip().lower()
                                        in ("1", "true", "yes", "on")),
                "knowledge_library": {"endpoint": "/search",
                                      "bearer_keys": bool(knowledge_keys),
                                      "role_header_allowed": bool(allow_role_header)},
                "consults": {"enabled": True,
                             "persistent": bool(getattr(consults, "path", ""))},
                "consent_holds": {"enabled": True,
                                  "persistent": bool(getattr(consents, "path", ""))},
                "limits": {"max_question_chars": max_question_chars,
                           "max_body_bytes": max_body_bytes}}

    @app.get("/auth/me")
    def auth_me(authorization: str | None = Header(default=None)):
        """Who is this token?  With no key map configured this is the local demo."""
        if not any_auth:
            return {"auth_required": False, "role_auth": False,
                    "operator_auth": False, "knowledge_auth": False,
                    "role": None, "operator": False}
        token = _bearer(authorization)
        operator_label = _lookup_secret(operator_keys, token)
        if operator_label is not None:
            return {"auth_required": True, "role_auth": bool(role_keys),
                    "operator_auth": True, "knowledge_auth": bool(knowledge_keys),
                    "role": None, "operator": True,
                    "operator_label": operator_label or "operator"}
        mapped = _lookup_secret(role_keys, token) if token else None
        if not mapped or mapped not in engine.roles:
            raise HTTPException(status_code=403, detail="missing or invalid access key")
        return {"auth_required": True, "role_auth": bool(role_keys),
                "operator_auth": bool(operator_keys),
                "knowledge_auth": bool(knowledge_keys), "role": mapped,
                "operator": False}

    @app.get("/roles")
    def roles(authorization: str | None = Header(default=None)):
        # Role names and scope sizes stay available for the local demo
        # selector, but once any role/operator/knowledge key map is configured
        # they are only returned to an authenticated viewer.
        if any_auth:
            resolve_viewer(authorization)
        return {"roles": [{"role": r, "scope_size": len(s)}
                          for r, s in sorted(engine.roles.items())]}

    @app.get("/patients")
    def patients(role: str, authorization: str | None = Header(default=None)):
        resolved = resolve_role(role, authorization)
        scope = active_scope_for(resolved)
        nominal = engine.roles[resolved]
        return {"role": resolved, "patients": sorted(scope),
                "n": len(scope), "held_count": len(nominal) - len(scope)}

    def _audit_patient_read(resolved, patient_id, scope, endpoint, action,
                            retrieved, citations, guard_info, t0):
        """Audit a successful read of one patient's chart/inventory."""
        record = {
            "id": uuid.uuid4().hex[:12],
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "endpoint": endpoint, "action": action,
            "role": resolved, "scope_size": len(scope),
            "patient_id": patient_id, "question": None,
            "retrieved": retrieved, "citations": citations,
            "refused": False, "refusal_reason": None, "answer": None,
            "guard": guard_info,
            "latency_ms": {"total": round((time.perf_counter() - t0) * 1000, 1)},
        }
        append_audit(record)
        return record

    @app.get("/patients/{patient_id}/chart")
    def patient_chart(patient_id: str, role: str = "",
                      authorization: str | None = Header(default=None)):
        """Structured, de-identified chart for one patient inside the role scope."""
        resolved = resolve_role(role, authorization)
        scope = check_patient_in_scope(resolved, patient_id)
        if not hasattr(agent, "chart"):
            raise HTTPException(status_code=501, detail="chart view unavailable")
        t0 = time.perf_counter()
        try:
            res = agent.chart(resolved, patient_id)
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        retrieved = [{
            "chunk_id": c.get("chunk_id"),
            "doc_id": c.get("doc_id"),
            "patient_id": c.get("patient_id") or patient_id,
            "rrf": 0.0, "dense": 0.0,
        } for c in (res.get("chunks") or []) if c.get("chunk_id")][:120]
        record = _audit_patient_read(
            resolved, patient_id, scope, "/patients/chart", "chart_view",
            retrieved, list(res.get("citations") or [])[:120],
            {"n_chunks": res.get("n_chunks", 0),
             "n_fields": sum(len(v) for v in (res.get("fields") or {}).values())},
            t0)
        res["audit_id"] = record["id"]
        return res

    @app.get("/patients/{patient_id}/notes")
    def patient_notes(patient_id: str, role: str = "",
                      authorization: str | None = Header(default=None)):
        """Inventory of live-ingested notes/imports for one in-scope patient."""
        resolved = resolve_role(role, authorization)
        scope = check_patient_in_scope(resolved, patient_id)
        if not hasattr(agent, "patient_notes"):
            raise HTTPException(status_code=501, detail="note inventory unavailable")
        t0 = time.perf_counter()
        try:
            res = agent.patient_notes(resolved, patient_id)
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        retrieved, seen = [], set()
        for note in res.get("notes") or []:
            for cid in note.get("chunk_ids") or []:
                if cid in seen:
                    continue
                seen.add(cid)
                retrieved.append({
                    "chunk_id": cid, "doc_id": note.get("doc_id"),
                    "patient_id": patient_id, "rrf": 0.0, "dense": 0.0,
                })
        record = _audit_patient_read(
            resolved, patient_id, scope, "/patients/notes", "notes_view",
            retrieved[:120], [],
            {"n_notes": res.get("n_notes", 0),
             "n_live_chunks": res.get("n_live_chunks", 0)},
            t0)
        res["audit_id"] = record["id"]
        return res

    @app.get("/examples")
    def examples(role: str, authorization: str | None = Header(default=None)):
        if any_auth:
            resolved = resolve_role(role, authorization)
        else:
            if role not in engine.roles:
                raise HTTPException(status_code=404, detail=f"unknown role: {role}")
            resolved = role
        pids = sorted(active_scope_for(resolved))
        out = []
        if pids:
            first, mid, last = pids[0], pids[len(pids) // 2], pids[-1]
            out.extend([
                {"label": "In-scope question (RAG)",
                 "question": f"What diagnosis and visit date are recorded for patient {first}?"},
                {"label": "Agent · patient summary", "question": f"Summarize patient {mid}"},
                {"label": "Agent · medications", "question": f"List medications for patient {last}"},
            ])
        out.extend([
            {"label": "Agent · cohort filter", "question": "Which patients in my scope are taking empagliflozin?"},
        ])
        if len(pids) >= 2:
            out.append({"label": "Agent · compare two patients",
                        "question": f"Compare patient {pids[0]} and patient {pids[len(pids) // 2]}"})
        # The out-of-scope refusal demo names a real patient from another role;
        # only expose that in the local keyless demo, never to an authenticated
        # care-team or operator viewer.
        others = [r for r in sorted(engine.roles) if r != resolved]
        if others and not any_auth:
            other_pid = sorted(engine.roles[others[0]])[0]
            out.append({"label": "Out-of-scope (refused before retrieval)",
                        "question": f"What diagnosis and visit date are recorded for patient {other_pid}?"})
        return {"role": resolved, "examples": out}

    @app.post("/ask")
    def ask(req: AskRequest, authorization: str | None = Header(default=None)):
        q = clean_question(req.question)
        role = resolve_role(req.role, authorization)
        try:
            resp = engine.ask(role, q, k=req.k, rerank=req.rerank)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return _attach_evidence(resp, engine, role)

    @app.post("/retrieval/compare")
    def retrieval_compare(req: RetrievalCompareRequest,
                          authorization: str | None = Header(default=None)):
        """Run one question through several retrieval configs inside the role scope.

        Every config calls the same ``index.search`` used by the product, with
        the same ``patient_id ∈ scope`` pre-filter, so the comparison reflects
        the deployed retriever rather than a static table.
        """
        q = clean_question(req.question)
        role = resolve_role(req.role, authorization)
        scope = active_scope_for(role)
        k = max(1, min(10, int(req.k or 5)))
        patient_id = (req.patient_id or "").strip() or None
        if patient_id and patient_id not in scope:
            if patient_id in engine.roles[role] and consents.is_held(patient_id):
                raise HTTPException(status_code=403,
                                    detail="patient is under an AI-processing consent hold")
            raise HTTPException(status_code=403,
                                detail="patient is outside this role's scope")
        modes_in = req.modes if req.modes is not None else list(RETRIEVAL_MODES)
        modes = []
        for raw in modes_in:
            m = str(raw).strip().lower()
            if m not in ("dense", "hybrid", "bm25", "rerank"):
                raise HTTPException(status_code=400,
                                    detail=f"unknown retrieval mode: {raw}")
            if m not in modes:
                modes.append(m)
        if not modes:
            raise HTTPException(status_code=400, detail="choose at least one mode")

        t_start = time.perf_counter()
        pre = guard.screen_question(q, scope, engine.registry)
        if not pre["allowed"]:
            if held_only_refusal(pre, consents):
                refusal_reason = "consent_hold"
                guard_info = {"consent_hold": pre["out_of_scope"]}
            else:
                refusal_reason = "out_of_scope_reference"
                guard_info = {"out_of_scope_reference": pre["out_of_scope"]}
            record = {
                "id": uuid.uuid4().hex[:12],
                "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "role": role, "scope_size": len(scope), "question": q,
                "endpoint": "/retrieval/compare", "action": "retrieval_compare",
                "retrieved": [], "refused": True,
                "refusal_reason": refusal_reason, "answer": None,
                "citations": [],
                "guard": guard_info,
                "latency_ms": {"total": round((time.perf_counter() - t_start) * 1000, 1)},
            }
            if engine.audit_path:
                from .audit import append_record
                append_record(engine.audit_path, record)
            return {
                "id": record["id"], "role": role, "question": q, "k": k,
                "refused": True, "refusal_reason": refusal_reason,
                "guard": record["guard"], "scope_size": len(scope),
                "patient_id": patient_id, "restrict_patients": None,
                "modes_requested": modes, "results": [],
                "all_in_scope": True, "total_ms": record["latency_ms"]["total"],
            }

        restrict = [patient_id] if patient_id else (pre.get("restrict") or None)
        results = []
        union_retrieved = {}
        for m in modes:
            mode = "dense" if m == "rerank" else m
            rerank = m == "rerank"
            t0 = time.perf_counter()
            try:
                hits, info = engine.index.search(q, scope, restrict_patients=restrict,
                                                 k=k, mode=mode, rerank=rerank)
                elapsed = round((time.perf_counter() - t0) * 1000, 1)
                out_hits = []
                for rank, h in enumerate(hits, 1):
                    pid = getattr(h, "patient_id", None)
                    item = {
                        "rank": rank,
                        "chunk_id": getattr(h, "chunk_id", None),
                        "doc_id": getattr(h, "doc_id", None),
                        "patient_id": pid,
                        "in_scope": pid in scope,
                        "dense": round(float(getattr(h, "dense", 0.0) or 0.0), 4),
                        "bm25": round(float(getattr(h, "bm25", 0.0) or 0.0), 4),
                        "rrf": round(float(getattr(h, "rrf", 0.0) or 0.0), 4),
                        "rerank": (round(float(h.rerank), 4)
                                   if getattr(h, "rerank", None) is not None else None),
                        "text": guard.deidentify(getattr(h, "text", "") or "")[:360],
                    }
                    out_hits.append(item)
                    if item["chunk_id"]:
                        union_retrieved.setdefault(item["chunk_id"], {
                            "chunk_id": item["chunk_id"],
                            "doc_id": item["doc_id"],
                            "patient_id": pid,
                            "rrf": item["rrf"],
                            "dense": item["dense"],
                        })
                results.append({
                    "id": m, "mode": mode, "rerank": rerank,
                    "label": MODE_LABELS.get(m, m),
                    "latency_ms": elapsed, "info": info,
                    "top_dense": round(max((float(getattr(h, "dense", 0.0) or 0.0)
                                            for h in hits), default=0.0), 4),
                    "all_in_scope": all(x["in_scope"] for x in out_hits),
                    "hits": out_hits,
                })
            except Exception as e:
                results.append({
                    "id": m, "mode": mode, "rerank": rerank,
                    "label": MODE_LABELS.get(m, m),
                    "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                    "info": {}, "top_dense": 0.0, "all_in_scope": True,
                    "error": f"{type(e).__name__}: {e}", "hits": [],
                })

        total_ms = round((time.perf_counter() - t_start) * 1000, 1)
        record = {
            "id": uuid.uuid4().hex[:12],
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "role": role, "scope_size": len(scope), "question": q,
            "endpoint": "/retrieval/compare", "action": "retrieval_compare",
            "retrieved": list(union_retrieved.values()), "refused": False,
            "refusal_reason": None, "answer": None, "citations": [], "guard": {},
            "latency_ms": {"total": total_ms},
            "retrieval_info": {"modes": modes, "k": k, "patient_id": patient_id},
        }
        if engine.audit_path:
            from .audit import append_record
            append_record(engine.audit_path, record)
        return {
            "id": record["id"], "role": role, "question": q, "k": k,
            "refused": False, "guard": {}, "scope_size": len(scope),
            "patient_id": patient_id, "restrict_patients": restrict,
            "modes_requested": modes, "results": results, "total_ms": total_ms,
            "all_in_scope": all(m.get("all_in_scope", True) for m in results),
        }

    @app.post("/agent")
    def run_agent(req: AskRequest, authorization: str | None = Header(default=None)):
        q = clean_question(req.question)
        role = resolve_role(req.role, authorization)
        try:
            resp = agent.run(role, q, session_id=req.session_id, sessions=sessions)
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return _attach_evidence(resp, engine, role)

    @app.post("/cohort")
    def cohort_query(req: CohortRequest,
                     authorization: str | None = Header(default=None)):
        """Scoped structured cohort search over authorized, de-identified records."""
        resolved = resolve_role(req.role, authorization)
        if not hasattr(agent, "cohort_search"):
            raise HTTPException(status_code=501, detail="cohort search unavailable")
        t0 = time.perf_counter()
        try:
            res = agent.cohort_search(
                resolved, diagnosis=req.diagnosis, drug=req.drug, side=req.side,
                min_size_cm=req.min_size_cm, max_size_cm=req.max_size_cm,
                visit_from=req.visit_from, visit_to=req.visit_to, limit=req.limit)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        retrieved, seen = [], set()
        for row in res.get("rows", []):
            for _field, entries in (row.get("fields") or {}).items():
                for e in entries:
                    cid = e.get("chunk_id")
                    if cid and cid not in seen:
                        seen.add(cid)
                        retrieved.append({"chunk_id": cid, "doc_id": e.get("doc_id"),
                                          "patient_id": row.get("patient_id"),
                                          "rrf": 0.0, "dense": 0.0})
                    if len(retrieved) >= 120:
                        break
                if len(retrieved) >= 120:
                    break
            if len(retrieved) >= 120:
                break
        record = {
            "id": uuid.uuid4().hex[:12],
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "endpoint": "/cohort", "action": "cohort",
            "role": resolved, "scope_size": len(active_scope_for(resolved)),
            "patient_id": None, "question": None,
            "retrieved": retrieved, "citations": [],
            "refused": False, "refusal_reason": None, "answer": None,
            "guard": {},
            "filters": res.get("filters"),
            "n_matched": res.get("n_matched"),
            "n_returned": res.get("n_returned"),
            "latency_ms": {"total": round((time.perf_counter() - t0) * 1000, 1)},
        }
        if engine.audit_path:
            from .audit import append_record
            append_record(engine.audit_path, record)
        res["audit_id"] = record["id"]
        return res

    # ------------------------------------------------------ consult bridge API
    @app.post("/consults")
    def create_consult(req: ConsultCreateRequest,
                       authorization: str | None = Header(default=None)):
        """Create a time-limited, minimum-necessary referral for one patient."""
        resolved = resolve_role(req.role, authorization)
        if not hasattr(agent, "consult_bundle"):
            raise HTTPException(status_code=501, detail="consult bridge unavailable")
        patient_id = (req.patient_id or "").strip()
        to_role = (req.to_role or "").strip()
        if not patient_id:
            raise HTTPException(status_code=400, detail="patient_id is required")
        if not to_role or to_role not in engine.roles:
            raise HTTPException(status_code=400, detail=f"unknown target role: {to_role}")
        if to_role == resolved:
            raise HTTPException(status_code=400,
                                detail="choose a different target role for the consult")
        fields_in = req.fields if req.fields is not None else ["diagnosis", "drug", "lab"]
        t0 = time.perf_counter()
        try:
            bundle = agent.consult_bundle(resolved, patient_id, fields_in,
                                          include_excerpts=bool(req.include_excerpts))
            token, grant = consults.create(
                from_role=resolved, to_role=to_role, patient_id=patient_id,
                fields=list(bundle["fields"].keys()), purpose=req.purpose,
                ttl_minutes=req.ttl_minutes,
                include_excerpts=bool(req.include_excerpts))
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        record = {
            "id": uuid.uuid4().hex[:12],
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "endpoint": "/consults", "action": "consult_create",
            "role": resolved, "scope_size": len(active_scope_for(resolved)),
            "patient_id": patient_id, "question": None,
            "retrieved": bundle.get("retrieved") or [], "citations": [],
            "refused": False, "refusal_reason": None, "answer": None,
            "guard": {}, "consult": consult_meta(grant),
            "latency_ms": {"total": round((time.perf_counter() - t0) * 1000, 1)},
        }
        append_audit(record)
        return {
            **grant,
            "code": token,
            "audit_id": record["id"],
            "bundle_stats": {
                "n_fields": len(grant["fields"]),
                "n_citations": len(bundle.get("citations") or []),
                "n_excerpts": len(bundle.get("excerpts") or []),
            },
            "warning": "The code is shown only at creation and stored only as a SHA-256 digest. Share it only with the target role; it can be opened until it expires or is revoked, and every open is audited.",
        }

    @app.get("/consults")
    def list_consults(role: str = "",
                      authorization: str | None = Header(default=None)):
        """Grants issued by this role plus grants it has already redeemed."""
        resolved = resolve_role(role, authorization)
        return {
            "role": resolved,
            "issued": consults.issued_by(resolved),
            "received": consults.received_by(resolved),
            "summary": consults_summary_for("role" if role_keys else "demo", resolved),
        }

    @app.post("/consults/redeem")
    def redeem_consult(req: ConsultRedeemRequest,
                       authorization: str | None = Header(default=None)):
        """Open a consult bundle as the addressed target role."""
        resolved = resolve_role(req.role, authorization)
        if not hasattr(agent, "consult_bundle"):
            raise HTTPException(status_code=501, detail="consult bridge unavailable")
        t0 = time.perf_counter()
        try:
            # Validate and snapshot the grant first: the redemption counter is
            # only incremented after the bundle is rebuilt successfully.
            preview = consults.inspect(req.code, resolved)
        except ConsultError as e:
            raise HTTPException(status_code=e.status_code, detail=e.detail)

        def audit_failed(reason):
            failed = {
                "id": uuid.uuid4().hex[:12],
                "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "endpoint": "/consults/redeem", "action": "consult_redeem",
                "role": resolved, "scope_size": len(active_scope_for(resolved)),
                "patient_id": preview["patient_id"], "question": None,
                "retrieved": [], "citations": [],
                "refused": True, "refusal_reason": reason, "answer": None,
                "guard": {}, "consult": consult_meta(preview),
                "latency_ms": {"total": round((time.perf_counter() - t0) * 1000, 1)},
            }
            append_audit(failed)
            return failed

        try:
            bundle = agent.consult_bundle(preview["from_role"], preview["patient_id"],
                                          preview["fields"],
                                          include_excerpts=preview["include_excerpts"])
        except PermissionError:
            audit_failed("source_unavailable")
            raise HTTPException(status_code=410,
                                detail="source record is no longer available to the issuing role")
        except ValueError as e:
            audit_failed("bundle_error")
            raise HTTPException(status_code=400, detail=str(e))
        try:
            grant = consults.redeem(req.code, resolved)
        except ConsultError as e:
            # Grant may have expired or been revoked while the bundle was rebuilt.
            raise HTTPException(status_code=e.status_code, detail=e.detail)
        record = {
            "id": uuid.uuid4().hex[:12],
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "endpoint": "/consults/redeem", "action": "consult_redeem",
            "role": resolved, "scope_size": len(active_scope_for(resolved)),
            "patient_id": grant["patient_id"], "question": None,
            # The target role's own scope does not contain this patient; the
            # access was authorised by the grant above, so the semantic audit
            # verifier keeps retrieved/citations empty for this record.
            "retrieved": [], "citations": [],
            "refused": False, "refusal_reason": None, "answer": None,
            "guard": {}, "consult": consult_meta(grant),
            "latency_ms": {"total": round((time.perf_counter() - t0) * 1000, 1)},
        }
        append_audit(record)
        return {
            "consult": grant,
            "bundle": {
                "source_role": bundle["source_role"],
                "patient_id": bundle["patient_id"],
                "fields": bundle["fields"],
                "citations": bundle["citations"],
                "excerpts": bundle["excerpts"],
                "include_excerpts": bundle["include_excerpts"],
                "generated_utc": bundle["generated_utc"],
            },
            "audit_id": record["id"],
            "note": "Minimum-necessary view rebuilt from the issuing team's current scoped records; the grant stores no chart copy.",
        }

    @app.post("/consults/{consult_id}/revoke")
    def revoke_consult(consult_id: str, req: ConsultRevokeRequest,
                       authorization: str | None = Header(default=None)):
        """Issuer-only revocation; further redemptions fail immediately."""
        resolved = resolve_role(req.role, authorization)
        t0 = time.perf_counter()
        try:
            grant = consults.revoke(consult_id, resolved)
        except ConsultError as e:
            raise HTTPException(status_code=e.status_code, detail=e.detail)
        record = {
            "id": uuid.uuid4().hex[:12],
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "endpoint": "/consults/revoke", "action": "consult_revoke",
            "role": resolved, "scope_size": len(active_scope_for(resolved)),
            "patient_id": grant["patient_id"], "question": None,
            "retrieved": [], "citations": [],
            "refused": False, "refusal_reason": None, "answer": None,
            "guard": {}, "consult": consult_meta(grant),
            "latency_ms": {"total": round((time.perf_counter() - t0) * 1000, 1)},
        }
        append_audit(record)
        return {"consult": grant, "audit_id": record["id"]}

    @app.post("/ingest/preview")
    def ingest_preview(req: IngestRequest,
                       authorization: str | None = Header(default=None)):
        """Dry-run de-identification + PII scan without indexing or audit writes."""
        resolved = resolve_role(req.role, authorization)
        if not hasattr(engine, "preview_ingest"):
            raise HTTPException(status_code=501, detail="ingest preview unavailable")
        try:
            return engine.preview_ingest(resolved, req.patient_id, req.text,
                                         doc_type=req.doc_type)
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/ingest")
    def ingest(req: IngestRequest, authorization: str | None = Header(default=None)):
        role = resolve_role(req.role, authorization)
        try:
            return engine.ingest(role, req.patient_id, req.text, doc_type=req.doc_type)
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/ingest/fhir/preview")
    def ingest_fhir_preview(req: FhirIngestRequest,
                            authorization: str | None = Header(default=None)):
        """Dry-run FHIR R4 Bundle mapping + de-identification + PII scan.

        Nothing is written to the index or audit log; the caller sees only the
        post-de-identification preview and mapping counts.
        """
        role = resolve_role(req.role, authorization)
        check_patient_in_scope(role, req.patient_id)
        if not hasattr(engine, "preview_ingest"):
            raise HTTPException(status_code=501, detail="ingest preview unavailable")
        try:
            note, intake = build_note_from_fhir_bundle(
                req.bundle, expected_patient_id=req.patient_id.strip())
            doc_type = (req.doc_type or "FHIR R4 import").strip()[:40] or "FHIR R4 import"
            res = engine.preview_ingest(role, req.patient_id, note, doc_type=doc_type)
            return {**res, "source": "fhir_r4", "fhir_import": intake,
                    "n_generated_chars": len(note)}
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/ingest/fhir")
    def ingest_fhir(req: FhirIngestRequest,
                    authorization: str | None = Header(default=None)):
        """Import a FHIR R4 Bundle through the fail-closed ingest pipeline."""
        role = resolve_role(req.role, authorization)
        check_patient_in_scope(role, req.patient_id)
        try:
            note, intake = build_note_from_fhir_bundle(
                req.bundle, expected_patient_id=req.patient_id.strip())
            doc_type = (req.doc_type or "FHIR R4 import").strip()[:40] or "FHIR R4 import"
            return engine.ingest(role, req.patient_id, note, doc_type=doc_type,
                                 source="fhir_import", endpoint="/ingest/fhir",
                                 action="fhir_ingest",
                                 extra_audit={"fhir_import": intake},
                                 extra_meta={"fhir_fields": intake.get("n_fields", 0),
                                             "n_distinct_subjects": intake.get("n_distinct_subjects", 0)})
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except RuntimeError as e:
            raise HTTPException(status_code=503, detail=str(e))

    @app.post("/notes/{doc_id}/retract")
    def retract_note(doc_id: str, role: str = "",
                     authorization: str | None = Header(default=None)):
        resolved = resolve_role(role, authorization)
        try:
            return engine.retract_note(resolved, doc_id)
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except RuntimeError as e:
            raise HTTPException(status_code=503, detail=str(e))

    @app.get("/patients/{patient_id}/handoff")
    def patient_handoff(patient_id: str, role: str = "",
                        authorization: str | None = Header(default=None)):
        """Deterministic handoff summary with citations; export is audited."""
        resolved = resolve_role(role, authorization)
        scope = check_patient_in_scope(resolved, patient_id)
        if not hasattr(agent, "handoff"):
            raise HTTPException(status_code=501, detail="handoff export unavailable")
        t0 = time.perf_counter()
        try:
            res = agent.handoff(resolved, patient_id)
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        chunks = res.get("chunks") or []
        retrieved = [{"chunk_id": c.get("chunk_id"), "doc_id": c.get("doc_id"),
                      "patient_id": c.get("patient_id", patient_id),
                      "rrf": 0.0, "dense": 0.0} for c in chunks if c.get("chunk_id")]
        record = {
            "id": uuid.uuid4().hex[:12],
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "endpoint": "/patients/handoff", "action": "handoff",
            "role": resolved, "scope_size": len(scope),
            "patient_id": patient_id, "question": None,
            "retrieved": retrieved, "citations": list(res.get("citations") or []),
            "refused": False, "refusal_reason": None, "answer": None,
            "guard": {},
            "latency_ms": {"total": round((time.perf_counter() - t0) * 1000, 1)},
        }
        if engine.audit_path:
            from .audit import append_record
            append_record(engine.audit_path, record)
        res["audit_id"] = record["id"]
        return res

    @app.get("/patients/{patient_id}/fhir")
    def patient_fhir(patient_id: str, role: str = "",
                     authorization: str | None = Header(default=None)):
        """De-identified FHIR R4 Bundle export (authorized scope + consent hold checked)."""
        resolved = resolve_role(role, authorization)
        scope = check_patient_in_scope(resolved, patient_id)
        if not hasattr(agent, "chart"):
            raise HTTPException(status_code=501, detail="FHIR export unavailable")
        t0 = time.perf_counter()
        try:
            chart = agent.chart(resolved, patient_id)
            bundle, meta = build_fhir_bundle(
                resolved, patient_id, chart,
                registry_rows=getattr(engine.registry, "rows", []))
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        retrieved = [{"chunk_id": c.get("chunk_id"), "doc_id": c.get("doc_id"),
                      "patient_id": c.get("patient_id") or patient_id,
                      "rrf": 0.0, "dense": 0.0}
                     for c in meta.get("chunks", []) if c.get("chunk_id")]
        record = {
            "id": uuid.uuid4().hex[:12],
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "endpoint": "/patients/fhir", "action": "fhir_export",
            "role": resolved, "scope_size": len(scope),
            "patient_id": patient_id, "question": None,
            "retrieved": retrieved,
            "citations": list(meta.get("citations") or []),
            "refused": False, "refusal_reason": None, "answer": None,
            "guard": {},
            "fhir": {
                "n_resources": meta["n_resources"],
                "by_resource": meta["by_resource"],
                "residual_pii_ok": bool(meta["pii_scan"]["ok"]),
            },
            "latency_ms": {"total": round((time.perf_counter() - t0) * 1000, 1)},
        }
        append_audit(record)
        safe_pid = re.sub(r"[^A-Za-z0-9_.-]", "_", patient_id) or "patient"
        return JSONResponse(content=bundle, headers={
            "X-MedVault-Audit-Id": record["id"],
            "Content-Disposition": f'inline; filename="medvault_{safe_pid}_fhir.json"',
        })

    @app.get("/patients/{patient_id}/access-ledger")
    def patient_access_ledger(patient_id: str,
                              authorization: str | None = Header(default=None)):
        """Operator-only accounting of every audited event touching one patient."""
        mode, principal = require_operator_key(authorization)
        pid = (patient_id or "").strip()
        owner = patient_owner_role(pid)
        if not pid or owner is None:
            raise HTTPException(status_code=404, detail=f"unknown patient: {patient_id}")
        recs = []
        if engine.audit_path:
            p = Path(engine.audit_path)
            if p.exists():
                from .audit import read_records
                try:
                    recs = read_records(p, strict=False)
                except Exception:
                    recs = []

        def touched(r):
            if r.get("patient_id") == pid or r.get("context_patient") == pid:
                return True
            for x in r.get("retrieved") or []:
                if isinstance(x, dict) and x.get("patient_id") == pid:
                    return True
            g = r.get("guard") or {}
            for key in ("out_of_scope_reference", "consent_hold"):
                if pid in (g.get(key) or []):
                    return True
            return False

        rows = []
        by_role, by_action = {}, {}
        for r in recs:
            if not touched(r):
                continue
            ep = r.get("endpoint") or ("/agent" if r.get("agent") else "/ask")
            action = r.get("action") or "query"
            role_name = r.get("role") or "?"
            by_role[role_name] = by_role.get(role_name, 0) + 1
            by_action[action] = by_action.get(action, 0) + 1
            rows.append({
                "id": r.get("id"),
                "ts": r.get("ts"),
                "role": role_name,
                "endpoint": ep,
                "action": action,
                "refused": bool(r.get("refused")),
                "refusal_reason": r.get("refusal_reason"),
                "n_retrieved_patient": sum(
                    1 for x in (r.get("retrieved") or [])
                    if isinstance(x, dict) and x.get("patient_id") == pid),
                "n_citations": len(r.get("citations") or []),
                "question": (r.get("question") or "")[:160] if r.get("question") else None,
                "consult": r.get("consult"),
                "consent": r.get("consent"),
                "fhir": r.get("fhir"),
                "guard": r.get("guard") or {},
            })
        history = [h for h in consents.history(consents.max_history)
                   if h.get("patient_id") == pid]
        record = {
            "id": uuid.uuid4().hex[:12],
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "endpoint": "/patients/access-ledger", "action": "access_ledger",
            "role": owner, "scope_size": len(engine.roles[owner]),
            "patient_id": pid, "question": None,
            "retrieved": [], "citations": [],
            "refused": False, "refusal_reason": None, "answer": None,
            "guard": {}, "latency_ms": {"total": 0.0},
        }
        append_audit(record)
        return {
            "patient_id": pid,
            "owner_role": owner,
            "scope": mode,
            "active_hold": consents.get(pid),
            "hold_history": history,
            "n_events": len(rows),
            "by_role": [{"role": k, "n": v} for k, v in sorted(by_role.items())],
            "by_action": [{"action": k, "n": v} for k, v in sorted(by_action.items())],
            "records": rows[-120:],
            "ledger_audit_id": record["id"],
            "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

    @app.get("/consents")
    def list_consents(authorization: str | None = Header(default=None)):
        """Operator-only list of active AI-processing holds and recent events."""
        mode, principal = require_operator_key(authorization)
        return {"scope": mode, "holds": consents.active(),
                "expired": consents.expired(20),
                "history": consents.history(30), **consents.summary()}

    @app.post("/consents/hold")
    def hold_consent(req: ConsentHoldRequest,
                     authorization: str | None = Header(default=None)):
        """Place a patient-level AI-processing hold (operator key or local demo)."""
        mode, principal = require_operator_key(authorization)
        pid = (req.patient_id or "").strip()
        owner = patient_owner_role(pid)
        if not pid or owner is None:
            raise HTTPException(status_code=404,
                                detail=f"unknown patient: {req.patient_id}")
        try:
            entry = consents.hold(pid, req.reason, actor=principal or mode,
                                  ttl_minutes=req.ttl_minutes)
        except ValueError as e:
            status = 409 if "already" in str(e) else 400
            raise HTTPException(status_code=status, detail=str(e))
        record = {
            "id": uuid.uuid4().hex[:12],
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "endpoint": "/consents/hold", "action": "consent_hold",
            "role": owner, "scope_size": len(active_scope_for(owner)),
            "patient_id": pid, "question": None,
            "retrieved": [], "citations": [],
            "refused": False, "refusal_reason": None, "answer": None,
            "guard": {},
            "consent": {**entry, "event": "hold", "actor": principal or mode},
            "latency_ms": {"total": 0.0},
        }
        append_audit(record)
        return {"hold": entry, "audit_id": record["id"], **consents.summary()}

    @app.post("/consents/release")
    def release_consent(req: ConsentReleaseRequest,
                        authorization: str | None = Header(default=None)):
        """Release an active patient-level AI-processing hold."""
        mode, principal = require_operator_key(authorization)
        pid = (req.patient_id or "").strip()
        owner = patient_owner_role(pid)
        if not pid or owner is None:
            raise HTTPException(status_code=404,
                                detail=f"unknown patient: {req.patient_id}")
        try:
            entry = consents.release(pid, req.reason, actor=principal or mode)
        except KeyError:
            raise HTTPException(status_code=404,
                                detail="patient is not on an AI-processing hold")
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        record = {
            "id": uuid.uuid4().hex[:12],
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "endpoint": "/consents/release", "action": "consent_release",
            "role": owner, "scope_size": len(active_scope_for(owner)),
            "patient_id": pid, "question": None,
            "retrieved": [], "citations": [],
            "refused": False, "refusal_reason": None, "answer": None,
            "guard": {},
            "consent": {**entry, "event": "release", "actor": principal or mode},
            "latency_ms": {"total": 0.0},
        }
        append_audit(record)
        return {"released": entry, "audit_id": record["id"], **consents.summary()}

    @app.post("/search")
    def knowledge_library_search(payload: dict = Body(...),
                                 authorization: str | None = Header(default=None),
                                 x_role: str | None = Header(default=None,
                                                             alias="X-MedVault-Role")):
        try:
            res = knowledge_search(engine, payload, authorization=authorization,
                                   header_role=x_role, key_map=knowledge_keys,
                                   allow_role_header=allow_role_header)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(e))
        # Yankee AI's Knowledge Library frontend expects a bare JSON array of
        # {text, score} items (same contract as its built-in demo endpoint).
        # Keep knowledge_search()'s richer dict for direct API callers/tests.
        if res.get("refused"):
            return []
        return [
            {"text": f"[{r['chunk_id']}] {r['text']}", "score": r["score"]}
            for r in res.get("results", [])
        ]

    @app.get("/privacy/status")
    def privacy_status(authorization: str | None = Header(default=None)):
        mode, principal = resolve_viewer(authorization)
        scoped = mode == "role"
        meta = {}
        mp = Path(getattr(engine.index, "index_dir", "")) / "index_meta.json"
        if mp.exists():
            try:
                meta = json.loads(mp.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        audit_summary = {"n": 0, "ok": True, "violations": 0, "scope": "role" if scoped else mode}
        recs = []
        if engine.audit_path and Path(engine.audit_path).exists():
            from .audit import read_records, verify_log
            try:
                recs = read_records(engine.audit_path, strict=False)
            except Exception:
                recs = []
            try:
                v = verify_log(engine.audit_path, engine.roles, engine.registry)
            except Exception as exc:
                v = {"ok": False, "chain_records": 0,
                     "violations": [{"kind": "audit_verify_error",
                                     "error": type(exc).__name__}]}
            if scoped:
                recs = [r for r in recs if r.get("role") == principal]
            audit_summary = {
                "n": len(recs),
                "ok": v["ok"],
                "violations": len(v["violations"]),
                "chain_records": len(recs) if scoped else v.get("chain_records", 0),
                "refused": sum(1 for r in recs if r.get("refused")),
                "scope": "role" if scoped else mode,
            }
        # Ingest/retract metadata is global in index_meta.json.  Role-scoped
        # viewers get their own live-note counts and last-operation ids derived
        # from the index's own patient ownership and the caller's audit rows,
        # so one care team's writes never surface in another team's status.
        if scoped:
            scope_set = engine.roles.get(principal, set())
            live_chunks = 0
            for d, p in zip(getattr(engine.index, "doc_of", []) or [],
                            getattr(engine.index, "patient_of", []) or []):
                if p in scope_set and str(d).startswith("doc_ing_"):
                    live_chunks += 1
            ingest_rows = [r for r in recs
                           if not r.get("refused")
                           and r.get("action") in ("ingest", "fhir_ingest")]
            retract_rows = [r for r in recs
                            if not r.get("refused") and r.get("action") == "retract"]
            ingested_chunks = live_chunks
            retracted_chunks = sum(len(r.get("chunk_ids") or []) for r in retract_rows)
            last_ingest_doc_id = ingest_rows[-1].get("doc_id") if ingest_rows else None
            last_ingest_scan = ingest_rows[-1].get("pii_scan") if ingest_rows else None
            last_retract_doc_id = retract_rows[-1].get("doc_id") if retract_rows else None
        else:
            ingested_chunks = int(meta.get("ingested_chunks", 0))
            retracted_chunks = int(meta.get("retracted_chunks", 0))
            last_ingest_doc_id = meta.get("last_ingest_doc_id")
            last_ingest_scan = meta.get("last_ingest_scan")
            last_retract_doc_id = meta.get("last_retract_doc_id")
        auth_mode_label = ("role_keys" if role_keys
                           else ("operator_keys" if operator_keys else "role_header"))
        bound = {}
        for _token, mapped_role in role_keys.items():
            bound[mapped_role] = bound.get(mapped_role, 0) + 1
        ac_common = {"mode": auth_mode_label, "operator_keys": len(operator_keys)}
        if scoped:
            access_control = {
                **ac_common,
                "scope": "role",
                "viewer": principal,
                "bound_roles": [
                    {"role": principal, "keys": bound.get(principal, 0),
                     "scope_size": len(active_scope_for(principal)),
                     "scope_size_total": len(engine.roles[principal])}
                ],
            }
        else:
            access_control = {
                **ac_common,
                "scope": mode,
                "viewer": principal if mode == "operator" else None,
                "bound_roles": [
                    {"role": r, "keys": bound.get(r, 0),
                     "scope_size": len(active_scope_for(r)),
                     "scope_size_total": len(engine.roles[r])}
                    for r in sorted(engine.roles)
                ],
            }
        hold_rows = consents.active()
        expired_rows = consents.expired(consents.max_history)
        if scoped:
            hold_rows = [h for h in hold_rows
                         if h.get("patient_id") in engine.roles[principal]]
            expired_rows = [h for h in expired_rows
                            if h.get("patient_id") in engine.roles[principal]]
        # v2.9.7: in role-scoped mode, do not leak global deployment counts
        # (total chunks, number of roles) or the global index PII scan/redaction
        # metadata; report only the caller's own effective-scope chunk count.
        # Operator/global views keep the global metadata.
        if scoped:
            n_chunks_out = sum(len(engine.index.by_patient.get(p, []))
                               for p in active_scope_for(principal))
            index_pii_scan_out = None
            pii_redaction_counts_out = None
            roles_out = None
        else:
            n_chunks_out = len(engine.index.ids)
            index_pii_scan_out = meta.get("index_pii_scan")
            pii_redaction_counts_out = meta.get("pii_redaction_counts")
            roles_out = len(engine.roles)
        return {
            "version": VERSION,
            "n_chunks": n_chunks_out,
            "collection": getattr(engine.index, "collection_name", None),
            "embed_model": meta.get("embed_model"),
            "index_stats_scope": "role" if scoped else "global",
            "pii_redacted_at_ingest": bool(meta.get("pii_redacted_at_ingest")),
            "index_pii_scan": index_pii_scan_out,
            "pii_redaction_counts": pii_redaction_counts_out,
            "ingested_chunks": ingested_chunks,
            "retracted_chunks": retracted_chunks,
            "last_ingest_doc_id": last_ingest_doc_id,
            "last_ingest_scan": last_ingest_scan,
            "last_retract_doc_id": last_retract_doc_id,
            "roles": roles_out,
            "access_control": access_control,
            "audit": audit_summary,
            "audit_redaction": bool(os.environ.get("MEDVAULT_AUDIT_REDACT_TEXT", "0").strip().lower()
                                    in ("1", "true", "yes", "on")),
            "sessions": {"persistent": bool(getattr(sessions, "path", None))},
            "consults": consults_summary_for(mode, principal),
            "consent_holds": {
                "active": len(hold_rows),
                "scheduled": sum(1 for h in hold_rows if h.get("expires_utc")),
                "expired": len(expired_rows),
                "scope": "role" if scoped else mode,
                "persistent": bool(getattr(consents, "path", "")),
                "n_history": consents.summary().get("n_history", 0) if not scoped else None,
            },
            "operations": ({"scope": "operator-only"} if scoped else metrics_snapshot()),
            "viewer": {
                "mode": mode,
                "role": principal if mode == "role" else None,
                "operator": mode == "operator",
                "label": principal if mode == "operator" else None,
            },
        }

    @app.get("/metrics")
    def get_metrics(authorization: str | None = Header(default=None)):
        mode, _principal = require_operator_key(authorization)
        return {"version": VERSION, "scope": mode, **metrics_snapshot()}

    @app.get("/audit/recent")
    def audit_recent(limit: int = 10, role: str | None = None,
                     refused: bool | None = None,
                     endpoint: str | None = None,
                     action: str | None = None,
                     authorization: str | None = Header(default=None)):
        mode, principal = resolve_viewer(authorization)
        scoped = mode == "role"
        if scoped:
            if role and role != principal:
                raise HTTPException(status_code=403,
                                    detail="operator access key required to view another role's audit records")
            role = principal
        scope_meta = {"scope": mode, "viewer_role": principal if scoped else None,
                      "operator": mode == "operator"}
        if not engine.audit_path or not Path(engine.audit_path).exists():
            return {"n_total": 0, "n_matched": 0, "records": [],
                    "roles": [], "endpoints": [], **scope_meta}
        from .audit import read_records
        try:
            recs = read_records(engine.audit_path, strict=False)
        except Exception:
            recs = []
        if scoped:
            recs = [r for r in recs if (r.get("role") or "?") == principal]
        limit = max(1, min(100, int(limit)))
        ep_norm = None
        if endpoint:
            ep_norm = endpoint.strip()
            if ep_norm and not ep_norm.startswith("/"):
                ep_norm = "/" + ep_norm
        rows = []
        role_facet, endpoint_facet = {}, {}
        for r in recs:
            agent_info = r.get("agent") or {}
            ep = r.get("endpoint") or ("/agent" if r.get("agent") else "/ask")
            endpoint_facet[ep] = endpoint_facet.get(ep, 0) + 1
            role_name = r.get("role") or "?"
            role_facet[role_name] = role_facet.get(role_name, 0) + 1
            if role and role_name != role:
                continue
            if refused is not None and bool(r.get("refused")) != refused:
                continue
            if ep_norm and ep != ep_norm:
                continue
            if action and (r.get("action") or "") != action:
                continue
            raw_question = (r.get("question") or "")[:300]
            consent_meta = r.get("consent")
            if scoped and isinstance(consent_meta, dict):
                # Consent rationale and operator identity are operator-only;
                # care teams see that a hold exists, not the free-text note.
                redacted_fields = ("reason", "release_reason", "actor")
                had_text = any(consent_meta.get(k) for k in redacted_fields)
                consent_meta = {k: v for k, v in consent_meta.items()
                                if k not in redacted_fields}
                consent_meta["reason_redacted"] = had_text
            consult_meta = r.get("consult")
            if scoped and isinstance(consult_meta, dict):
                # Consult purpose is free-text; the care-team audit trail keeps
                # only grant metadata, matching the hidden-question policy.
                consult_meta = dict(consult_meta)
                had_purpose = bool(consult_meta.get("purpose"))
                consult_meta.pop("purpose", None)
                if had_purpose:
                    consult_meta["purpose_redacted"] = True
            rows.append({
                "id": r.get("id"),
                "ts": r.get("ts"),
                "role": r.get("role"),
                "scope_size": r.get("scope_size"),
                "endpoint": ep,
                "tool": agent_info.get("tool"),
                "action": r.get("action"),
                # Free-text questions are operator-only; care-team keys get
                # metadata for their own records, never question text.
                "question": None if scoped else raw_question,
                "question_redacted": bool(scoped and raw_question),
                "doc_id": r.get("doc_id"),
                "patient_id": r.get("patient_id"),
                "refused": bool(r.get("refused")),
                "refusal_reason": r.get("refusal_reason"),
                "n_retrieved": len(r.get("retrieved") or []),
                "n_citations": len(r.get("citations") or []),
                "citations": (r.get("citations") or [])[:12],
                "retrieved_ids": [x.get("chunk_id") for x in (r.get("retrieved") or [])][:12],
                "guard": r.get("guard") or {},
                "latency_ms": r.get("latency_ms") or {},
                "context_patient": r.get("context_patient"),
                "filters": r.get("filters"),
                "n_matched": r.get("n_matched"),
                "n_returned": r.get("n_returned"),
                "consult": consult_meta,
                "consent": consent_meta,
                "fhir": r.get("fhir"),
                "fhir_import": r.get("fhir_import"),
            })
        return {"n_total": len(recs), "n_matched": len(rows),
                "records": rows[-limit:],
                "roles": sorted(role_facet), "endpoints": sorted(endpoint_facet),
                **scope_meta}

    @app.get("/audit/insights")
    def audit_insights(role: str | None = None,
                       authorization: str | None = Header(default=None)):
        """Deterministic access/refusal/consult aggregates for the monitor panel.

        Reads the local hash-chained audit log only; returns counts and
        metadata (never question text or answers) so the UI can surface
        refusal patterns, out-of-scope probes and workflow activity live.
        """
        mode, principal = resolve_viewer(authorization)
        scoped = mode == "role"
        if scoped:
            if role and role != principal:
                raise HTTPException(status_code=403,
                                    detail="operator access key required to view another role's audit insights")
            role = principal
        recs = []
        if engine.audit_path and Path(engine.audit_path).exists():
            try:
                from .audit import read_records
                recs = read_records(engine.audit_path, strict=False)
            except Exception:
                recs = []
        if scoped:
            recs = [r for r in recs if (r.get("role") or "?") == principal]
        elif role:
            recs = [r for r in recs if (r.get("role") or "?") == role]

        role_stats, endpoint_stats, reason_counts = {}, {}, {}
        action_counts, out_scope_by_role = {}, {}
        recent_refusals = []
        n_refused = 0
        consults = {"created": 0, "opened": 0, "revoked": 0, "refused": 0}
        changes = {"ingested": 0, "retracted": 0, "fhir_imported": 0}
        consent_events = {"held": 0, "released": 0}
        n_consent_hold_refusals = 0
        for r in recs:
            role_name = r.get("role") or "?"
            ep = r.get("endpoint") or ("/agent" if r.get("agent") else "/ask")
            action = r.get("action") or "query"
            refused = bool(r.get("refused"))
            reason = r.get("refusal_reason") or ("unspecified" if refused else None)
            action_counts[action] = action_counts.get(action, 0) + 1
            rs = role_stats.setdefault(role_name, {"role": role_name, "n": 0, "refused": 0})
            rs["n"] += 1
            es = endpoint_stats.setdefault(ep, {"endpoint": ep, "n": 0, "refused": 0})
            es["n"] += 1
            if refused:
                n_refused += 1
                rs["refused"] += 1
                es["refused"] += 1
                reason_counts[reason] = reason_counts.get(reason, 0) + 1
                if "scope" in str(reason).lower():
                    out_scope_by_role[role_name] = out_scope_by_role.get(role_name, 0) + 1
                recent_refusals.append({
                    "id": r.get("id"), "ts": r.get("ts"), "role": r.get("role"),
                    "endpoint": ep, "action": action,
                    "refusal_reason": r.get("refusal_reason") or "unspecified",
                })
            if action == "ingest":
                changes["ingested"] += 1
            elif action == "fhir_ingest":
                changes["ingested"] += 1
                changes["fhir_imported"] += 1
            elif action == "retract":
                changes["retracted"] += 1
            elif action == "consent_expire":
                consent_events["expired_events"] = consent_events.get("expired_events", 0) + 1
            elif action == "consent_hold":
                consent_events["held"] += 1
            elif action == "consent_release":
                consent_events["released"] += 1
            elif action == "consult_create":
                consults["created"] += 1
            elif action == "consult_redeem":
                consults["opened"] += 1
            elif action == "consult_revoke":
                consults["revoked"] += 1
            if reason == "consent_hold":
                n_consent_hold_refusals += 1
            if ep.startswith("/consults") and refused:
                consults["refused"] += 1

        n = len(recs)
        by_role = []
        for st in sorted(role_stats.values(), key=lambda x: (-x["n"], x["role"])):
            st["refusal_rate"] = round(st["refused"] / st["n"], 3) if st["n"] else 0.0
            by_role.append(st)
        by_endpoint = sorted(endpoint_stats.values(), key=lambda x: (-x["n"], x["endpoint"]))
        by_action = [{"action": k, "count": v} for k, v in
                     sorted(action_counts.items(), key=lambda kv: (-kv[1], kv[0]))]
        reasons = [{"reason": k, "count": v} for k, v in
                   sorted(reason_counts.items(), key=lambda kv: (-kv[1], kv[0]))]

        flags = []
        for role_name, count in sorted(out_scope_by_role.items()):
            if count >= 3:
                flags.append({
                    "level": "warn",
                    "title": "Repeated out-of-scope probes",
                    "detail": f"{role_name} triggered {count} scope-related refusals; review the audit trail.",
                })
            else:
                flags.append({
                    "level": "info",
                    "title": "Out-of-scope attempt observed",
                    "detail": f"{role_name} triggered {count} scope-related refusal(s); patient scope was enforced before retrieval.",
                })
        for st in by_role:
            if st["n"] >= 2 and st["refusal_rate"] >= 0.25:
                flags.append({
                    "level": "warn",
                    "title": "Elevated refusal rate",
                    "detail": f"{st['role']} has {st['refused']} refused request(s) out of {st['n']} ({int(round(st['refusal_rate'] * 100))}%).",
                })
        if not n:
            flags.append({
                "level": "info",
                "title": "No access activity yet",
                "detail": "Audit log is empty; run a query or action to populate the monitor.",
            })
        elif n_refused == 0:
            flags.append({
                "level": "info",
                "title": "No refused requests",
                "detail": f"All {n} recorded request(s) stayed within the caller's scope.",
            })
        active_holds = consents.active()
        expired_holds = consents.expired(consents.max_history)
        if scoped:
            active_holds = [h for h in active_holds
                            if h.get("patient_id") in engine.roles[principal]]
            expired_holds = [h for h in expired_holds
                             if h.get("patient_id") in engine.roles[principal]]
        elif role:
            active_holds = [h for h in active_holds
                            if h.get("patient_id") in engine.roles.get(role, set())]
            expired_holds = [h for h in expired_holds
                             if h.get("patient_id") in engine.roles.get(role, set())]
        if active_holds:
            flags.append({
                "level": "info",
                "title": "AI-processing consent holds active",
                "detail": f"{len(active_holds)} patient(s) are excluded from all retrieval, chat, chart, export and consult paths by operator hold.",
            })
        if n_consent_hold_refusals:
            flags.append({
                "level": "warn",
                "title": "Consent-hold refusals observed",
                "detail": f"{n_consent_hold_refusals} request(s) targeted a patient under an AI-processing hold; no records were retrieved.",
            })
        ts_values = [r.get("ts") for r in recs if r.get("ts")]
        return {
            "filter_role": role or None,
            "scope": mode,
            "viewer_role": principal if scoped else None,
            "operator": mode == "operator",
            "n_records": n,
            "n_refused": n_refused,
            "refusal_rate": round(n_refused / n, 3) if n else 0.0,
            "n_out_of_scope": sum(out_scope_by_role.values()),
            "out_of_scope_by_role": [
                {"role": k, "count": v}
                for k, v in sorted(out_scope_by_role.items(), key=lambda kv: (-kv[1], kv[0]))
            ],
            "by_role": by_role,
            "by_endpoint": by_endpoint,
            "by_action": by_action,
            "refusal_reasons": reasons,
            "recent_refusals": recent_refusals[-8:],
            "consults": consults,
            "record_changes": changes,
            "consent_events": {**consent_events, "active": len(active_holds),
                               "expired": len(expired_holds)},
            "n_consent_hold_refusals": n_consent_hold_refusals,
            "fhir_exports": action_counts.get("fhir_export", 0),
            "fhir_imports": action_counts.get("fhir_ingest", 0),
            "flags": flags,
            "first_ts": ts_values[0] if ts_values else None,
            "last_ts": ts_values[-1] if ts_values else None,
            "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

    @app.get("/audit/verify")
    def audit_verify(expected_head: str | None = None,
                     min_records: int | None = None,
                     authorization: str | None = Header(default=None)):
        require_operator_key(authorization)
        if not engine.audit_path or not Path(engine.audit_path).exists():
            return {"n": 0, "violations": [], "ok": True, "chain_records": 0,
                    "head_hash": "0" * 64}
        from .audit import verify_log
        res = verify_log(engine.audit_path, engine.roles, engine.registry,
                         expected_head=expected_head, min_records=min_records)
        return {**res, "violations": res["violations"][:20]}

    return app