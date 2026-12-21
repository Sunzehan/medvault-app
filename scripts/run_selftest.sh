#!/usr/bin/env bash
# Self-test: deterministic checks + live end-to-end checks with the local LLM.
# Needs a GPU (or patience) and a cached HuggingFace chat model (default: Llama-3-8B-Instruct).
# Expected last line: SELFTEST_PASS
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/_env.sh"

if [ -n "${MEDVAULT_LLM_URL:-}" ]; then
  LLM_ARGS=(--llm-url "$MEDVAULT_LLM_URL")
else
  LLM_ARGS=(--model "${MEDVAULT_MODEL:-llama}")
fi

"$PY" -m medvault selftest \
  --data "$MEDVAULT_DATA" --index "$MEDVAULT_INDEX" --roles "$MEDVAULT_ROLES" \
  --audit-log "$MEDVAULT_AUDIT_LOG" \
  --n-in 12 --n-out 12 --seed 42 \
  --out "$ROOT/logs/medvault_selftest.json" \
  "${LLM_ARGS[@]}"