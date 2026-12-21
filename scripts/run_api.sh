#!/usr/bin/env bash
# Start the MedVault API + built-in local web UI on 127.0.0.1:8765.
# Default backend: in-process local HuggingFace model (MEDVAULT_LLM_URL unset or empty).
# To use an OpenAI-compatible server instead:
#   MEDVAULT_LLM_URL=http://127.0.0.1:8899/v1 scripts/run_api.sh
# Optional role access keys (strongly recommended in the demo):
#   MEDVAULT_ROLE_KEYS='{"key-a":"team_a","key-b":"team_b"}' scripts/run_api.sh
# Open http://127.0.0.1:8765/ in a browser for the zero-dependency local UI.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/_env.sh"

LLM_URL="${MEDVAULT_LLM_URL:-}"
HOST="${MEDVAULT_HOST:-127.0.0.1}"
PORT="${MEDVAULT_PORT:-8765}"

echo "[medvault] API + UI: http://${HOST}:${PORT}/  (llm_url='${LLM_URL:-local-hf}')"
exec "$PY" -m medvault serve \
  --data "$MEDVAULT_DATA" --index "$MEDVAULT_INDEX" --roles "$MEDVAULT_ROLES" \
  --audit-log "$MEDVAULT_AUDIT_LOG" --model "${MEDVAULT_MODEL:-llama}" \
  --llm-url "$LLM_URL" --host "$HOST" --port "$PORT"