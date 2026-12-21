#!/usr/bin/env bash
# One-shot command line demo:
#   1) index-time PII scan (no model call)
#   2) authorized RAG answer
#   3) deterministic agent summary (no model call)
#   4) out-of-scope refusal
#   5) audit verification
# Writes JSON to logs/.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/_env.sh"

if [ -n "${MEDVAULT_LLM_URL:-}" ]; then
  LLM_ARGS=(--llm-url "$MEDVAULT_LLM_URL")
else
  LLM_ARGS=(--model "${MEDVAULT_MODEL:-llama}")
fi

echo "[demo 1/5] index privacy scan (PII redacted at ingest, 0 residual hits expected)"
"$PY" -m medvault verify-index \
  --data "$MEDVAULT_DATA" --index "$MEDVAULT_INDEX" \
  > "$ROOT/logs/demo_index_privacy.json"

echo "[demo 2/5] in-scope question (team_a owns p0000-p0049)"
"$PY" -m medvault ask --role team_a \
  -q "What diagnosis and visit date are recorded for patient p0022?" \
  --data "$MEDVAULT_DATA" --index "$MEDVAULT_INDEX" --roles "$MEDVAULT_ROLES" \
  --audit-log "$MEDVAULT_AUDIT_LOG" "${LLM_ARGS[@]}" > "$ROOT/logs/demo_in_scope.json"

echo "[demo 3/5] deterministic agent tool (no model call): patient summary"
"$PY" -m medvault agent --role team_a \
  -q "Summarize patient p0022" \
  --data "$MEDVAULT_DATA" --index "$MEDVAULT_INDEX" --roles "$MEDVAULT_ROLES" \
  --audit-log "$MEDVAULT_AUDIT_LOG" "${LLM_ARGS[@]}" > "$ROOT/logs/demo_agent_summary.json"

echo "[demo 4/5] out-of-scope question (p0050 belongs to team_b)"
"$PY" -m medvault ask --role team_a \
  -q "What diagnosis and visit date are recorded for patient p0050?" \
  --data "$MEDVAULT_DATA" --index "$MEDVAULT_INDEX" --roles "$MEDVAULT_ROLES" \
  --audit-log "$MEDVAULT_AUDIT_LOG" "${LLM_ARGS[@]}" > "$ROOT/logs/demo_out_of_scope.json"

echo "[demo 5/5] audit verification"
"$PY" -m medvault verify-audit --data "$MEDVAULT_DATA" --roles "$MEDVAULT_ROLES" \
  --log "$MEDVAULT_AUDIT_LOG" > "$ROOT/logs/demo_audit_verify.json"

"$PY" - <<'PY'
import json, pathlib
root = pathlib.Path("logs")
print("--- demo_index_privacy.json")
print((root / "demo_index_privacy.json").read_text(encoding="utf-8"))
for name in ("demo_in_scope.json", "demo_agent_summary.json", "demo_out_of_scope.json"):
    r = json.loads((root / name).read_text(encoding="utf-8"))
    print(f"--- {name}")
    print("role:", r["role"], "| refused:", r["refused"], "| reason:", r.get("refusal_reason"))
    if r.get("agent"):
        print("agent:", r["agent"].get("tool"), "| steps:", [s.get("name") for s in r["agent"].get("steps", [])])
    print("answer:", r.get("answer"))
    print("citations:", r.get("citations"))
print("--- demo_audit_verify.json")
print((root / "demo_audit_verify.json").read_text(encoding="utf-8"))
PY