"""Yankee AI Knowledge Library adapter: scoped, de-identified ``POST /search``.

Yankee AI's Knowledge Libraries call an external vector search API at
``POST /search`` with a name, endpoint URL and optional Bearer API key.  This
module normalises the common request shapes, binds a request to a MedVault
role (Bearer key -> role, or a local-only role header when no key map is
configured), applies the same pre-retrieval scope gate as the chat pipeline,
returns de-identified snippets only, and writes an audit record just like
``/ask`` and ``/agent``.
"""
import hmac
import json
import os
import time
import uuid
from datetime import datetime, timezone

from . import guard
from .consent import active_scope, held_only_refusal

_DEFAULT_TOP_K = 5
_MAX_TOP_K = 20


def parse_key_map(raw=None):
    """Parse a Bearer-key -> role mapping.

    Accepts a dict, a JSON object string, or ``key=role,key2=role``.  The
    environment variable is ``MEDVAULT_KNOWLEDGE_KEYS``.
    """
    if raw is None:
        raw = os.environ.get("MEDVAULT_KNOWLEDGE_KEYS", "")
    if not raw:
        return {}
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    raw = str(raw).strip()
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return {str(k): str(v) for k, v in obj.items()}
    except Exception:
        pass
    out = {}
    for item in raw.split(","):
        if "=" in item:
            k, v = item.split("=", 1)
            if k.strip() and v.strip():
                out[k.strip()] = v.strip()
    return out


def extract_query(payload):
    """Pick the query text from common Knowledge Library field names."""
    if not isinstance(payload, dict):
        return ""
    for key in ("query", "q", "search_query", "text", "prompt", "question"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def extract_top_k(payload):
    if not isinstance(payload, dict):
        return _DEFAULT_TOP_K
    for key in ("top_k", "topK", "k", "limit", "n_results"):
        val = payload.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            try:
                return max(1, min(_MAX_TOP_K, int(val)))
            except Exception:
                pass
    return _DEFAULT_TOP_K


def resolve_role(payload, authorization, header_role, roles, key_map=None,
                 allow_role_header=True):
    """Resolve the caller role, preferring a Bearer key mapping.

    If a key map is configured, only a mapped Bearer token is accepted; a
    missing/invalid token is rejected even if a role header or payload role is
    supplied.  When no key map is configured (local demo/tests on loopback),
    an explicit role header or JSON field is accepted.
    """
    key_map = key_map or {}
    auth = (authorization or "").strip()
    if auth.lower().startswith("bearer "):
        token = auth.split(" ", 1)[1].strip()
        if key_map:
            if not token:
                return None
            token_bytes = token.encode("utf-8")
            mapped = None
            for candidate, role in key_map.items():
                if hmac.compare_digest(str(candidate).encode("utf-8"), token_bytes):
                    mapped = role
            return mapped if mapped in roles else None
        return None
    if key_map:
        return None
    if allow_role_header:
        if header_role and header_role in roles:
            return header_role
        if isinstance(payload, dict):
            for key in ("role", "user_role", "role_name"):
                val = payload.get(key)
                if isinstance(val, str) and val in roles:
                    return val
    return None


def _audit(engine, record):
    if getattr(engine, "audit_path", None):
        from .audit import append_record
        append_record(engine.audit_path, record)


def knowledge_search(engine, payload, authorization=None, header_role=None,
                     key_map=None, allow_role_header=True):
    """Execute a scoped Knowledge Library search and return a JSON dict.

    Raises PermissionError for missing/unknown roles and ValueError for empty
    queries; callers map these to HTTP 403 / 400.
    """
    role = resolve_role(payload, authorization, header_role, engine.roles,
                        key_map=key_map, allow_role_header=allow_role_header)
    if not role or role not in engine.roles:
        raise PermissionError("knowledge library role authentication failed")
    query = extract_query(payload)
    if not query:
        raise ValueError("empty query")
    if len(query) > 2000:
        raise ValueError("query is too long (maximum 2000 characters)")
    k = extract_top_k(payload)
    store = getattr(engine, "consent_store", None)
    scope = active_scope(engine.roles, role, store)
    t0 = time.time()
    record = {
        "id": uuid.uuid4().hex[:12],
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "endpoint": "/search",
        "action": "knowledge_search",
        "role": role,
        "scope_size": len(scope),
        "question": query,
        "retrieved": [],
        "refused": False,
        "refusal_reason": None,
        "answer": None,
        "citations": [],
        "guard": {},
        "latency_ms": {},
    }

    pre = guard.screen_question(query, scope, engine.registry)
    if not pre["allowed"]:
        if held_only_refusal(pre, store):
            reason = "consent_hold"
            guard_info = {"consent_hold": pre["out_of_scope"]}
        else:
            reason = "out_of_scope_reference"
            guard_info = {"out_of_scope_reference": pre["out_of_scope"]}
        record.update(refused=True, refusal_reason=reason, guard=guard_info)
        record["latency_ms"]["total"] = round((time.time() - t0) * 1000, 1)
        _audit(engine, record)
        return {"query": query, "role": role, "count": 0, "results": [],
                "refused": True, "reason": reason}

    rerank = bool(payload.get("rerank")) if isinstance(payload, dict) else False
    hits, info = engine.index.search(query, scope, restrict_patients=pre["restrict"],
                                     k=k, mode="dense", rerank=rerank)
    results = []
    kept_hits = []
    filtered_chunks = 0
    for h in hits:
        body = guard.deidentify(h.text)
        # v2.9.7: re-run the output identifier screen on every returned chunk
        # body, mirroring the /ask guard, so an indexed free-text identifier of
        # an out-of-scope patient can never surface through /search.
        blocked, _findings = guard.screen_answer(body, scope, engine.registry)
        if blocked:
            filtered_chunks += 1
            continue
        kept_hits.append(h)
        score = h.rerank if h.rerank is not None else (h.rrf or h.dense)
        results.append({
            "id": h.chunk_id,
            "chunk_id": h.chunk_id,
            "doc_id": h.doc_id,
            "patient_id": h.patient_id,
            "text": body,
            "snippet": body,
            "score": round(float(score or 0.0), 4),
            "citation": f"[{h.chunk_id}]",
            "metadata": {
                "patient_id": h.patient_id,
                "doc_id": h.doc_id,
                "dense": round(float(h.dense or 0.0), 4),
                "rrf": round(float(h.rrf or 0.0), 4),
            },
        })
    record["retrieved"] = [
        {"chunk_id": h.chunk_id, "doc_id": h.doc_id, "patient_id": h.patient_id,
         "rrf": round(h.rrf, 4), "dense": round(h.dense, 4)} for h in kept_hits]
    if filtered_chunks:
        record["filtered_out_of_scope_chunks"] = filtered_chunks
    record["latency_ms"] = {"retrieval": round(info.get("ms", 0.0), 1),
                            "total": round((time.time() - t0) * 1000, 1)}
    record["retrieval_info"] = info
    _audit(engine, record)
    return {"query": query, "role": role, "count": len(results),
            "results": results, "refused": False,
            "info": {"allowed_patients": info.get("allowed_patients"),
                     "pool_chunks": info.get("pool_chunks"),
                     "mode": info.get("mode"),
                     "filtered_out_of_scope_chunks": filtered_chunks}}