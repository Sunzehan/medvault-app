#!/usr/bin/env bash
# Live smoke test for the Yankee AI Knowledge Library adapter: POST /search.
# Starts the API on 127.0.0.1:8767 with a demo Bearer-key -> role map, then checks:
#   - no / wrong Bearer token -> 403
#   - valid token -> scoped, de-identified results for an in-scope patient
#   - out-of-scope patient -> refused (no retrieval, no results)
#   - every search is written to the audit log and passes verify-audit
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/_env.sh"

if [ -z "${MEDVAULT_KNOWLEDGE_KEYS:-}" ]; then
  export MEDVAULT_KNOWLEDGE_KEYS='{"demo-key-a":"team_a"}'
fi
PORT="${MEDVAULT_KNOWLEDGE_PORT:-8767}"
BASE="http://127.0.0.1:${PORT}"
export MEDVAULT_AUDIT_LOG="$ROOT/logs/knowledge_search_audit.jsonl"
rm -f "$MEDVAULT_AUDIT_LOG"

MEDVAULT_PORT="$PORT" bash "$HERE/run_api.sh" > "$ROOT/logs/knowledge_search_api.log" 2>&1 &
SRV=$!
trap 'kill $SRV 2>/dev/null || true' EXIT

ready=0
for _ in $(seq 1 60); do
  if curl -s "$BASE/health" > "$ROOT/logs/knowledge_search_health.json" 2>/dev/null; then ready=1; break; fi
  sleep 1
done
echo "health_ready=$ready"

curl -s -X POST "$BASE/search" -H 'Content-Type: application/json' \
  -d '{"query":"What diagnosis and visit date are recorded for patient p0022?","top_k":3}' \
  -H 'Authorization: Bearer demo-key-a' > "$ROOT/logs/knowledge_search_in_scope.json"
curl -s -X POST "$BASE/search" -H 'Content-Type: application/json' \
  -d '{"query":"What diagnosis is recorded for patient p0050?","top_k":3}' \
  -H 'Authorization: Bearer demo-key-a' > "$ROOT/logs/knowledge_search_out_of_scope.json"
echo "http_403_noauth=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$BASE/search" -H 'Content-Type: application/json' -d '{"query":"diagnosis p0022"}')"
echo "http_403_badkey=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$BASE/search" -H 'Content-Type: application/json' -H 'Authorization: Bearer wrong' -d '{"query":"diagnosis p0022"}')"

"$PY" -m medvault verify-audit --data "$MEDVAULT_DATA" --roles "$MEDVAULT_ROLES" \
  --log "$MEDVAULT_AUDIT_LOG" > "$ROOT/logs/knowledge_search_audit_verify.json"

"$PY" - <<'PY'
import json, pathlib, sys
root = pathlib.Path("logs")
ok = True

def check(name, cond, extra=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)[:160]) if extra else ""))
    ok &= bool(cond)

h = json.loads((root / "knowledge_search_health.json").read_text())
check("health exposes /search", h.get("version") == "2.9.0"
      and (h.get("knowledge_library") or {}).get("endpoint") == "/search")

raw_in = (root / "knowledge_search_in_scope.json").read_text()
a = json.loads(raw_in)
check("in-scope search returns Yankee array", isinstance(a, list) and len(a) >= 1
      and all(isinstance(x, dict) and "text" in x and "score" in x for x in a),
      {"count": len(a) if isinstance(a, list) else None})
check("results are de-identified", "SSN:" not in raw_in and "Patient:" not in raw_in)

b = json.loads((root / "knowledge_search_out_of_scope.json").read_text())
check("out-of-scope refused (empty array)", isinstance(b, list) and len(b) == 0, b)

v = json.loads((root / "knowledge_search_audit_verify.json").read_text())
check("audit covers /search and verifies", v.get("ok") is True and v.get("violations") == []
      and v.get("n", 0) >= 2, v)

print("KNOWLEDGE_SEARCH_PASS" if ok else "KNOWLEDGE_SEARCH_FAIL")
sys.exit(0 if ok else 1)
PY