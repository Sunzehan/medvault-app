#!/usr/bin/env bash
# Build the ChromaDB collection from data_v2 (1500 notes -> 1800 chunks).
# Expected output: n_chunks=1800, n_docs=1500, n_patients=300.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/_env.sh"

echo "[medvault] building index into $MEDVAULT_INDEX"
"$PY" -m medvault build-index \
  --data "$MEDVAULT_DATA" \
  --index "$MEDVAULT_INDEX" \
  --collection medvault_v2 \
  --embed-model BAAI/bge-small-en-v1.5